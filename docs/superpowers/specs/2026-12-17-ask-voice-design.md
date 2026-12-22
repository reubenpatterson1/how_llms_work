# Ask the instructor, Phase 2: spoken answers in the instructor's cloned voice

Date: 2026-12-17. Worktree `ask-all-parts`. Status: design, revision 2 (2026-12-18: V0.5 listening-gate result, progressive-slice streaming (design B), opt-in auto-start, 600-character render limit, re-based V1 targets; see section 6 "Revision 2"; amended the same day after an independent design review: gestures, recording guard, lock release, fetch retries, context states, capacity; awaiting the user's approval). Nothing here has been deployed.

Builds on `2026-12-16-ask-all-parts-design.md` (called "the Phase 1 design" below), which lists Phase 2 as out of scope (its section 3.3). Labels:

- **User decision**: decided by the user; not open here.
- **My call**: proposed by the spec author, with a reason. The user can overturn any of these.
- Everything else is a fact checked against the code in this worktree (file references given), or a requirement that follows from those facts.

---

## 1. Intent and why

Learners on Parts 4 and 5 ask the "Ask the instructor" widget a question and get a checked text answer (`basis`, `answer`, `citations`). The instructor wants each answer also playable **in his own cloned voice**, so the widget feels like the instructor-led class learners know. The text answer stays the primary, always-shown output. The voice is an optional layer on top. It must never delay, change or endanger the text answer.

The spike (2026-12-17, user-approved) settled the voice stack and style. This document turns it into a service, a request flow and a rollout.

## 2. Goals (must-have)

- **G1.** Every eligible answer (`basis` `slides` or `general`, not leaked) can be played as speech in the instructor's cloned voice. Playback starts only when the learner presses **Listen**, or, if the learner turned on "Play answers automatically" (off by default), as soon as the audio is ready. A **Stop** control is always available.
- **G2.** Near-instant feel. The audio streams into memory while the text is being revealed: it is ready (2 s buffered) about 2-3 s after the answer returns, and in most cases Listen plays within 300 ms of the press.
- **G3.** The spoken text is a short conversational rewrite (body capped at 60 words), not a read-out of the written answer. Code enforces the cap, the general-answer opener, the "Umm," rate and a deterministic faithfulness check. All of this runs on **text, before synthesis**.
- **G4.** The text path keeps its current latency and behaviour. Any voice failure means "no Listen button for this answer", nothing more.
- **G5.** The speech service is a separate, stateless, reusable component (text in, audio out). It runs on GPU 2 of GPU_TEST_Node now, moves to the new EC2 later, and a Phase 3 video stage can consume its output.
- **G6.** The widget labels the audio "AI-generated voice".
- **G7.** Kill switches: `ASK_VOICE=0` on the ask service, or stopping the speech service, gives text-only with no other change.
- **G8.** The owner log shows the spoken text, the voice outcome and the timings.

**Nice-to-have:** N1, the optional model faithfulness judge (off by default, section 6.4). N2, the owner-only soft-launch mode (`ASK_VOICE=owner`). N2 is built, because rollout uses it.

## 3. Non-goals

- Phase 3 (talking video). Not designed here. Section 6.1 only keeps the door open.
- Speaking `none` answers (declines), leak replacements and error messages. **My call:** there is nothing to gain from voicing them, and voicing a decline that quotes an injection attempt is a needless risk.
- Live captions or showing the spoken text to learners. The learner sees the written answer.
- Word-level timestamps, multiple voices, learner-selectable styles, speed controls.
- Changes to invites, limits, `/feedback` semantics, TLS of the ask service, the unlock gate, Part 1-3 widgets.
- Storing any audio, anywhere.

## 4. Anti-goals

- The faithfulness check never runs on rendered audio and never waits for audio.
- The text answer is never held back for voice work.
- No autoplay unless the learner turned on "Play answers automatically" on this device; the setting is off by default. Without it, nothing plays without a Listen click, including after a page reload or on the next answer. (Revision 2 refines the earlier "no autoplay, ever"; user decision 2026-12-18.)
- The rewrite model never decides whether the slides cover a topic. Code adds the opener from `basis`.
- The voice reference clip, its transcript, keys and certificates never enter git, the Docker image, logs or Jira.
- No security-group change, `systemctl` change on a shared host, or production restart without the user typing yes.
- The course-site box gains no new process. Only the existing relay gets one allowed route.

## 5. Constraints (verified facts)

**Ask service** (`ask-instructor/ask_service/`):
- One gunicorn worker with 8 threads and a 120 s timeout. In-memory state is already used (`tids` in `app.py`, `Limiter`).
- `after_request` sets `Cache-Control: no-store` on every response.
- `/answer` runs `answer_question` inside `limiter.start/finish`, then logs one row (`logdb.add`) and returns JSON.
- `logdb.py` has an additive migration (`PRAGMA table_info` + `ALTER TABLE ADD COLUMN`). There is no update method other than `set_rating`.
- `config.Settings` fields need defaults, because `tests/conftest.py:143-144` and `tests/test_config.py:22` build `Settings(...)` with keyword arguments for the six original fields.
- `GemmaClient.chat(body, timeout)` talks to vLLM at `127.0.0.1:8000`. `prompt._body` already sends `chat_template_kwargs: {"enable_thinking": false}` and strict JSON schema.
- Canary matching is `checks._norm` substring matching over `runtime.canaries`. `checks.LEAD_IN` is `"The slides don't cover that, but in general: "`.
- Packs hold slide text per stage (`packs.Stage.text`), so cited slide text is available in memory.

**Relay** (`architect/ask_relay.py`):
- `ALLOWED` maps a single path segment to one method.
- Calls are **fully buffered**: `requests.request(...)` without `stream`, then `Response(upstream.content)`. Timeouts are `(3, 60)` for `answer` and `transcribe`, `(3, 5)` otherwise.
- Only `Content-Type` is passed back, so binary bodies pass through unchanged.
- The app runs under eventlet (`architect/__main__.py`) behind nginx. The live nginx config is not in git (`proxy_read_timeout 180s` at server scope, default `proxy_buffering on`) and sits behind the internal ALB (60 s idle).

**Widget** (`deploy-landing/ask-instructor/widget.js`):
- Reveals the answer word by word at `LIMITS.wordDelayMs` = 60 ms. A 60-word answer takes 3.6 s. A 1200-character slides answer (about 200 words) takes about 12 s. A general answer of at most 600 characters takes about 6 s.
- Thumbs and chips are appended when the reveal ends.
- Every call goes through `createApi.call`, which expects JSON.

**Spike (user decision):**
- Model: Qwen3-TTS-12Hz-1.7B-Base via `faster-qwen3-tts==0.5.4`, Python 3.12 venv, `transformers==5.15.1`.
- Reference: a 15 s WAV plus its exact transcript.
- Style instruct (exact): "Speak warmly and expressively, like a friendly teacher in conversation, at a relaxed, unhurried pace with clear pauses between sentences and natural rises and falls in pitch."
- Measured on one L40S: 0.36-0.76 s to first audio, about 3.2x real time, 6-8 GB VRAM, about 8 s load plus 2 s warm-up.
- The rewrite call runs with thinking disabled (about 1 s).
- Spike paths on the test node: venv `/mnt/qwen/tts`, model cache `/mnt/qwen/hf-tts`, reference `~/training-videos/voices/reuben/ref_15s.{wav,txt}`. Note that `~/training-videos` is itself a git repo.

**Hosts (user decision):**
- The speech service runs on GPU_TEST_Node, GPU 2 only, as `ec2-user`. GPUs 0-1 belong to someone else; GPU 3 runs a test copy of the answer model.
- Everything later moves to one new EC2 of the same class.
- The Phase 1 staging run reached the test node only through a two-hop SSH tunnel, but the instances are in the **same VPC** (`vpc-050bc54eaff6da4af`; test node in subnet `subnet-0ace0cae4eafec58b`, us-west-2c; ask host in `subnet-0ff5cbc1e9c2ad841`, us-west-2d), so private routing exists by default and only the security group needs a new inbound rule. This was read from instance metadata on 2026-12-17; no connection has been tested because nothing listens on 8450 yet.

---

## 6. Approaches considered

How audio gets from the GPU to the browser. Every option goes through the existing relay.

| | (A) One WAV per answer | (B) Sentence-group chunk files, fetched in order (**recommended**) | (C) True HTTP streaming |
| --- | --- | --- | --- |
| First audio after the answer returns | Rewrite plus the full render: about 1 s + 6 s = 7 s | Rewrite plus the first chunk: about 1 s + 1.5 s = 2.5 s | About 1.5 s |
| Relay change | Add one route | Add one route | Streaming relay (`stream=True`, generator response) under eventlet, plus nginx `proxy_buffering off` or `X-Accel-Buffering` in a live config that is not in git |
| Browser | `decodeAudioData` | `decodeAudioData` per chunk, scheduled back to back | WAV can't go through MediaSource. It needs raw PCM over a `fetch` reader into an AudioWorklet, or Opus encoding |
| Fits behind the text reveal | Only for long answers | Yes, for typical answers | Yes |
| Failure surface | Small | Small: each chunk is a complete file | Largest: three buffering layers, each of which can silently stall |

**Recommended in revision 1: (B).** It needs one line of relay change and no nginx change. Each chunk is a complete WAV, so buffering at any layer is harmless. It reaches first audio almost as fast as (C). (A) is too slow for short answers. (C) costs the most for about 1 s of gain that the pre-render already hides.

**Revision 2: user decisions of 2026-12-18 (supersede the recommendation above).**

1. **V0.5 listening gate result.** Sentence-group chunks joined audibly. Only one continuous render per answer did not ("one is the clear winner across the clips"). So every answer is **one generation** (`CHUNK_MODE = "one"`, 6.3), and there are no prosody joins. Measured on GPU 2, whole-clip mode, four answers: rewrite 0.76-0.82 s; render 5.6-6.6 s for 297-385 characters and 17.9-21.2 s of audio (about 3.2x real time). Waiting for the whole clip would put first audio about 7-8 s after the answer returns. The user took that as a stepping stone, not the design.
2. **Design B, "progressive slices over the existing relay" (the decided transport).** The one generation is exposed incrementally:
   - The speech service streams PCM from `generate_voice_clone_streaming` to the ask service (a direct, unbuffered connection between the two hosts).
   - The ask service holds the growing PCM per `speech_id` in memory.
   - The browser polls `GET /speech` for the next slice by sample offset, through the existing fully buffered relay. Each poll is a normal whole response, so there is no relay, eventlet or nginx change.
   - Web Audio schedules the slices back to back at exact sample times. They come from one generation, so playback is gapless.

   First audio is about 2-3 s after the answer returns: about 1 s rewrite, about 0.5 s to first audio (spike: 0.36-0.76 s), about 0.6 s to buffer 2 s of audio at 3.2x, plus up to one 500 ms poll. It differs from (C) in that nothing streams through the relay or nginx; only the in-VPC hop between ask host and test node streams.
3. **Opt-in auto-start.** A learner-selectable "Play answers automatically" setting, off by default (6.7). This refines the "no autoplay" anti-goal (section 4): nothing plays without a click unless the learner turned the setting on.

### 6.1 The decided design, components

1. **Speech service `ask-voice`** (new top-level folder `ask-voice/`, package `voice_service`). Runs on GPU_TEST_Node, `CUDA_VISIBLE_DEVICES=2`, under systemd.
   - It is stateless: text in, audio out. It has two forms: `/v1/stream` (framed PCM as it is generated; used by Ask) and `/v1/render` (one complete WAV; kept for Phase 3 and tools). It keeps no job state; a stream lives only as long as its HTTP response.
   - It knows nothing about Ask: no rewrite, no checks, no invites.
   - It owns the voice registry, the style registry and the pronunciation map, because those belong to the voice, and Phase 3 needs them too.
   - **My call:** placing it this way makes it the reusable component. A Phase 3 video stage calls the same `/v1/render` (or `/v1/stream`) and receives the WAV plus its duration.
2. **Ask service additions** (`ask_service/voice.py`, new). Holds the rewrite, the checks, the job queue, the stream reader, the in-memory PCM store and the speech client. Adds the `GET /speech` route (status and slices), a `voice` flag in `/me`, a `voice` request field and a `speech_id` response field in `/answer`, and new log columns.
3. **Relay:** `ALLOWED["speech"] = "GET"`. That is the only change; query parameters (`id`, `from`, `p`) already pass through.
4. **Widget:** polls speech status and slices while the text reveals, shows a Listen/Stop button labelled "AI-generated voice", plays slices gaplessly with Web Audio, and offers the opt-in "Play answers automatically" setting.

### 6.2 Request flow (pre-render during the reveal; play on click, or automatically if the learner opted in)

```
Browser            Relay (course site)     Ask service (ask host)            vLLM (ask host)   ask-voice (test node GPU 2)
  |--POST answer {.., voice:true}-->|------>| route/pick/answer (unchanged)     |                  |
  |                                 |       | log row; eligible? queue job      |                  |
  |<---- {answer.., speech_id} -----|<------| respond immediately                |                  |
  | start word reveal (60 ms/word)  |       | [rewrite pool] rewrite call ------>| ~1 s, no think   |
  | poll GET speech?id= every 500ms |       | checks on the FULL TEXT (ms); opener; Umm             |
  |<---- {state:"pending",..} ------|<------| [render thread] POST /v1/stream (one generation) ----> framed PCM as generated
  |                                 |       | append frames to the job's PCM buffer <------------- (first frame ~0.5 s)
  |<- {state:"ready",samples,rate} -|<------| ready once 2000 ms are buffered (or the stream ended)
  |--GET speech?id=&from=<offset>-->|------>| raw PCM slice [offset, samples) from memory
  | reveal ends: thumbs; [Listen] "AI-generated voice" once ready   (auto-start: plays at ready, row shown then)
  | learner presses Listen -> AudioContext resumed (user gesture); GET speech?id=&p=1 (marks played)
  | schedule slices back to back at exact sample times; keep polling + fetching until done; Stop cancels all
```

Order inside the job: written answer → spoken rewrite (about 1 s) → deterministic checks on the **full** spoken text (milliseconds) → one streamed generation of that whole text. Synthesis never starts before every check has passed. The text answer has already gone out before any of this starts. If a check fails, the job ends as `off`, the poll returns `off`, and the learner never sees a Listen button for that answer.

**Timing.**
- **Measured.** Rewrite 0.76-0.82 s (V0.5). First audio from the speech service 0.36-0.76 s (spike). Generation about 3.2x real time; about 0.13 s of render per spoken word (V0.5).
- **Ready ("start-ready")** means 2000 ms of audio are buffered on the ask service: about 0.8 + 0.6 + 2/3.2 ≈ 2.0 s after the answer returns, about 2.9 s with a retried rewrite. The browser sees it at its next 500 ms poll.
- **Gaplessness.** Generation outruns playback 3.2x, so after a 2 s start buffer playback should never catch up with generation. If it does, the player waits and shows `aq-dots` (6.7).
- **Whole clip.** It is fully generated about 7-8 s after the answer returns (about 10 s for the longest text); the learner is already listening by then.
- **Fit with the reveal.** A 60-word answer reveals in 3.6 s, so Listen is usually ready when the reveal ends. With auto-start, audio begins at start-ready, while the text is still revealing.
- KPI V1 measures all of this.

### 6.3 Spoken text (ask service, `voice.py`)

**Eligibility.** All of these must hold:
- `ASK_VOICE` is `1`, or `owner` and the invite's role is `owner`;
- the request has `voice: true`;
- `basis` is `slides` or `general`;
- `leaked` is false;
- the speech service is healthy (cached `GET /healthz`, 5 s cache, 2 s timeout, the same pattern as `GemmaClient.ready`);
- the job store and queue have room.

Otherwise there is no `speech_id`, and `voice_status` records the reason.

**Rewrite call.** One call to the answer model through the existing `GemmaClient`:
- `temperature 0.3`, `max_tokens 200`, timeout 4 s;
- thinking disabled through the existing `_body` defaults;
- strict schema `{"spoken": string}`.

System text (exact constant `REWRITE_SYSTEM`):

> You turn a written answer into what a friendly teacher would say out loud to one learner. Use only facts from the written answer; you may leave details out, but add no new facts, names, numbers, examples or claims. Write 40 to 55 words in 2 to 4 short sentences of plain spoken English. Write every number exactly as the written answer writes it, digits as digits and words as words, and never count items yourself or state a number the written answer does not. No lists, headings, symbols, code, links or parentheses. Do not mention slides, the course, the instructor, or where the information comes from, and do not say whether anything is covered. Do not greet, and do not use filler words such as um, uh or umm.

The user text is `WRITTEN ANSWER:\n<body>`. For `general`, `<body>` is the written answer with `LEAD_IN` removed (using `checks._LEAD_IN_RE`). For `slides`, it is the answer as returned.

**Retry.** Exactly one retry is allowed, and only for invalid JSON or a word count over the cap. The retry appends `Your last version had N words. Write at most 50 words.` (for invalid JSON: `Reply with valid JSON.`). Any other check failure ends the job with no retry.

**Deterministic checks** run on the model's body, in this order. The first failure sets `voice_status` and ends the job. Newlines are replaced with spaces first. Words are whitespace-separated tokens that contain a letter or digit.

| # | Check | Fails when | Status |
| --- | --- | --- | --- |
| C1 | Format | It contains any of `[ ] ( ) { } < > \` * # \|`, `http`, or `www.`. A case-sensitive all-caps word `HTTP` or `HTTPS` not followed (after optional whitespace) by `:`, `/`, `.` or `;` is not counted as `http`. The degree sign U+00B0 is speakable. Accented Latin-1 letters and other non-ASCII text (Spanish, Cyrillic) are rejected on purpose: the voice is English-only | `check_format` |
| C2 | Length | Fewer than 8 words; or more than 60 words after the one retry **and** after shortening. Shortening drops whole trailing sentences (split with `(?<=[.!?])\s+`) while there are more than 60 words. If the first sentence alone is over 60 words, that is a fail. | `check_cap` |
| C3 | Source talk | It matches `\b(slides?\|course\|instructor)\b` (case-insensitive; the `\|` is table escaping for `|`), or the word `wait` (whole word, case-insensitive) when the written answer does not itself contain the whole word `wait`. This catches the spike's "wait, actually the slides do touch on this" failure. | `check_source_talk` |
| C4 | Numbers | A digit token `\d+(?:[.,]\d+)*` (commas stripped) whose value is not among the written answer's digit values. Or a number word (`two` to `twenty`, `thirty`, `forty`, `fifty`, `sixty`, `seventy`, `eighty`, `ninety`, `hundred`, `thousand`, `million`, `billion`; `one` excluded because it is also a pronoun) that appears neither as the same word in the written answer nor as its value among the written digits. `%` and `percent` are ignored when comparing values. A "simple" number word (`two` to `nineteen`, `twenty`, `thirty` to `ninety`; not `one`, `hundred`, `thousand`, `million`, `billion`) in the written answer also justifies its value as a spoken digit, unless in the written text it is directly adjacent (spaces or hyphens only) to another number word or a digit group (so `twenty-five`, `two hundred`, `4 thousand` justify nothing). `one` and `zero` also count as number-word neighbours, and any whitespace or dash (U+2010 to U+2015) is a joiner. A simple number word followed by `point`, `dozen(s)`, `half`/`halves`, `third(s)`, `quarter(s)`, an ordinal `first` to `ninth`, or `and a` (or preceded by `point`) also justifies nothing. The link check also fails on `://` anywhere and on all-caps `HTTP`/`HTTPS` followed (after optional whitespace) by `:`, `/`, `.` or `;`. | `check_numbers` |
| C5 | Names and terms | Any token `[A-Za-z][A-Za-z0-9.+/-]*` that (a) has an uppercase letter after its first character, or (b) contains a digit, or (c) starts with an uppercase letter and is not sentence-initial, or (d) is sentence-initial, capitalised, not in `STARTERS` (below) and not a plain opener: the whole token matches `[A-Z][a-z]+(?:-[a-z]+)*` and is not directly followed by `'` or `’` (R39), and does not appear case-insensitively as a whole token in the reference text. A token longer than 2 characters ending in `s` is also known when it, without the final `s`, appears in the reference (`LLMs` when `LLM` is there). The reference text is the written answer plus, for `slides`, the text of every stage of every cited slide. Allowed regardless: `I`, `I'm`, `I'd`, `I'll`, `OK`, `Okay`. | `check_names` |
| C6 | Canary | `checks._norm`-substring match of any canary against the **final** spoken text, after the opener and Umm are added | `check_canary` |

`STARTERS` (exact; 61 entries): The, This, That, These, Those, It, Its, It's, So, And, But, Or, If, When, What, Why, How, Where, Which, You, Your, You'll, You're, We, Our, They, Their, A, An, In, On, For, With, Then, Now, Here, There, Each, Every, Instead, Also, Once, Because, To, At, By, As, Think, Basically, Most, Some, Many, Another, After, Before, First, Next, Finally, Just, Over, One.

**Optional judge (N1).** `ASK_VOICE_JUDGE=1` (default `0`). It runs after C1-C6 pass:
- one call with `max_tokens 8`, timeout 1.5 s, thinking off, schema `{"faithful": boolean}`;
- prompt: "Does SPOKEN state anything that WRITTEN does not support, or contradict WRITTEN? Answer faithful=false if so."

`false`, a timeout or an error gives `check_judge`, so it fails closed. What it adds: some coverage of negation flips and paraphrased wrong claims. What it costs: 0.5-1.5 s before synthesis starts, one more vLLM request per answer, and an unmeasured error rate of its own. It stays off unless V3's semantic set shows that it catches flips with a false-reject rate of 10% or less.

**What the deterministic check cannot catch** (stated in the README and accepted for rollout):
- negation or direction flips ("increases" vs "reduces");
- changed relationships between terms that are present ("the encoder feeds the decoder" reversed);
- wrong lowercase claims built from common words;
- an invented single-word name at the start of a sentence written as a plain opener (e.g. 'Nvidia ships');
- emphasis or omission that misleads;
- a number word written as a compound ("twenty five" for written "25") is falsely rejected, which is safe: the answer simply has no audio.

The human faithfulness read in V3 measures the residual.

**Assembly** (after C1-C5, before C6). This order means the model never decides the opener:
1. If `basis` is `general`, prefix `That's not something the slides cover, but in general, `.
2. "Umm" (user preference). If `int(speech_id[:8], 16) % 3 == 0`, insert `Umm, ` at the start of the body's second sentence, or at the start of the body if it has one sentence. Capitalisation is left unchanged. Learners never see the spoken text, and TTS ignores case.

**One generation per answer** (user decision at the V0.5 listening gate, 2026-12-18). `CHUNK_MODE = "one"`. The text sent to the speech service is the whole final spoken text: the body plus the code-added opener and "Umm,". It is synthesised in one streamed generation (6.4, 6.5). At V0.5 the same answers were rendered as sentence groups, as two parts, and as one; the user judged `one` the only mode without audible joins. Slices (6.5) are cut from that one generation's PCM, not from separate renders, so they carry no prosody joins.

The `groups` and `two` modes stay in `spoken.chunk` (used by the listening-gate tool) but are not used by the ask service:
- `groups`: chunk 1 is the shortest prefix of whole sentences with at least 6 words (a single longer sentence is chunk 1 on its own); the rest are grouped greedily into chunks of at most 30 words (a longer sentence is its own chunk); at most 5 chunks.
- `two`: chunk 1 as in `groups`, then the rest as one chunk.

### 6.4 Jobs, concurrency, timeouts, store (ask service)

**Workers** (my call), started by `wsgi.py` only when voice is enabled:
- **Rewrite pool:** `ThreadPoolExecutor(max_workers=2)`.
- **One render thread:** a FIFO queue of jobs. It reads **one job's whole stream before starting the next**, so audio never cuts mid-answer because of another learner. Nothing about this changes with streaming; each job is still one speech-service request.
- Queue cap: 3 jobs waiting. Beyond that, a new job gets `busy`.
- A job that waits more than 8 s in the render queue before its stream starts gets `busy`.
- A job that is more than 15 s old (counted from job creation, so rewrite time counts) when the render thread reaches it also gets `busy`. Audio that would start long after the answer is worth less than a clean text-only answer.
- When a new job for the same invite is queued, that invite's jobs that are still waiting and not rendering are cancelled (`superseded`).

**Speech client:** one `requests.Session`, `POST /v1/stream` with `stream=True`, timeout `(2, 15)` (the read timeout applies between received bytes; frames arrive at least every second or so), server certificate pinned with `verify=<data>/voice/cert.pem`. It refuses text over 600 characters without a request (6.5). A `503` answer is retried once after 300 ms, because the previous stream's lock may still be releasing.
- The render thread appends each received frame to the job's PCM buffer, taking the service lock only for the append.
- A failure before the first frame (connection error, HTTP error, refused text) gives `render_failed`.
- A failure after at least one frame (connection drop, read timeout, stream without its end marker) gives `partial`. The audio already received stays playable, and `done` becomes true.
- The job deadline is 45 s from job creation. Past it, the stream is closed: `timeout`, keeping any audio received.
- Once a job is final (`done` or `off`), later outcomes are ignored. For example, a `superseded` job is never overwritten by a late check or stream result.

**Store:** a dict keyed by `speech_id` (`secrets.token_hex(16)`) holding `invite_name`, `row_id`, `state` (`pending`, `ready`, `off`), `pcm: bytearray` (16-bit mono little-endian), `rate`, `done`, `reason`, `created`.
- `state` becomes `ready` once at least `START_BUFFER_MS = 2000` ms of audio are buffered, or once the stream ends with any audio. It is `off` when the job ends with no audio.
- Memory per job: about 20 s × 24000 samples/s × 2 bytes ≈ 1 MB typically. The bound is the PCM cap `MAX_PCM_SECONDS = 60`: about 2.9 MB per job, so 32 jobs ≤ about 92 MB, plus at most one 4 MiB frame (`MAX_FRAME_BYTES`) per job being received.
- Time to live 600 s; at most 32 jobs.
- When full, evict the oldest job that is `done` or `off`. If none can be evicted, new jobs get `busy`.
- Purged on every access, as `purge_tids` does today.
- Memory only. A restart drops it.

**Limiter:** voice work runs after `limiter.finish`, so it never blocks the learner's next question. `/speech` does not touch the limiter.

**Speech service** (single GPU): gunicorn with 1 worker and 2 threads. One render or stream at a time behind a lock. A stream holds the lock until its last frame is sent or the client disconnects. A second request waits up to 1 s for the lock, then returns `503 {"error":"busy"}`, as a guard, since the ask service already serialises. The 1 s wait absorbs the short gap between a client closing one stream and the server releasing its lock. A stream releases the lock through the response's close hook, which is idempotent and runs even when the client disconnects before reading a single frame. `/healthz` returns `503 {"error":"stuck"}` while the lock has been held for more than 45 s, so a leaked lock turns voice off instead of making every request `busy`.

**Capacity:** one GPU-second renders about 3.2 s of audio. Measured at V0.5: 43-52 spoken words gave 17.9-21.2 s of audio and took 5.6-6.6 s of GPU time (6.4-7.4 s per whole clip including first-audio latency). With one stream at a time, real throughput is about **6-8 answers per minute across all learners**. The 8 s wait limit and the 15 s age limit mean that in practice **about one job waits** behind the one streaming; the queue cap of 3 rarely binds. Overflow degrades to text-only (`busy`). V5 reports the busy rate and start-ready time under load. Latency under class load has not been measured yet: the rewrite timings come from the idle test copy of the answer model.

### 6.5 APIs

**Speech service** (TLS, self-signed certificate, binds to the node's private IP on port **8450**):
- `GET /healthz`: `200 ok` once the model is loaded and warmed, `503 {"error":"not_ready"}` before then, `503 {"error":"stuck"}` while the lock has been held for more than 45 s. No key.
- `POST /v1/render`:
  - Header `X-Voice-Key` (compared with `hmac.compare_digest`).
  - JSON `{"text": 1-600 chars, "voice": "reuben", "style": "teacher_warm"}`. `voice` and `style` must be registered names: voices come from `VOICE_DIR/<name>/ref.wav` + `ref.txt`, and the only style is `teacher_warm`, mapped to the exact spike instruct.
  - **The 600-character limit** (raised from 400 on 2026-12-18, because the whole spoken text is one request). It holds on both sides, for `/v1/render` and `/v1/stream` alike:
    - The service's `MAX_TEXT` rejects longer text with 400 `bad_request`.
    - The ask service's speech client refuses longer text without a request (`spoken.MAX_RENDER_CHARS`). The job ends `render_failed`, so the answer has no Listen button.
    - The README states the same limit.

    The longest allowed text is a 60-word body plus the opener (55 characters) and `Umm, ` (5 characters). The V0.5 texts ran 6.5-8.0 characters per spoken word, so a 60-word body is about 390-480 characters and the longest text about 450-540. The word cap does not guarantee the limit: a 60-word body averaging more than 9 characters per word (general, with opener and Umm) or 10 (slides) exceeds it, and that answer safely gets no audio. V1 reports the largest text sent (`max_chars`).
  - Applies the pronunciation map (6.6), renders, and returns `200 audio/wav`: one complete RIFF file, mono 16-bit PCM at the model's native rate, not resampled. Headers `X-Audio-Seconds` and `X-Render-Ms`. Kept for Phase 3 and tools; Ask uses `/v1/stream`.
  - Errors as JSON `{"error": code}`: 400 `bad_request`, 401 `unauthorized`, 503 `busy` or `not_ready`, 500 `failed`.
- `POST /v1/stream` (new in revision 2; my call on the framing):
  - Same header, body, validation, limit and error order as `/v1/render`. The error codes are the same, as long as the failure happens before the first audio.
  - The service takes the lock, starts `generate_voice_clone_streaming` and pulls its first chunk. Only then does it send `200 application/octet-stream` with headers `X-Sample-Rate: <int>` and `X-Audio-Format: pcm_s16le_framed`. So the sample rate is known, and any failure before the first audio is still a normal JSON error (500 `failed`).
  - The body is a sequence of frames. Each frame is a 4-byte little-endian unsigned length `N > 0` followed by `N` bytes of mono 16-bit little-endian PCM (`N` even); there is one frame per generated chunk. The stream ends with a 4-byte zero length, the end marker. A stream that ends without the end marker failed mid-generation.
  - The PCM conversion is the one `/v1/render` uses (clip to [-1, 1], `round(x * 32767)`). Concatenated, the frames equal the samples `/v1/render` would return for the same generation.
  - The lock is released exactly once: when the generator finishes or raises, or when the response is closed (client disconnect, including before the first frame is read).
  - Logs one line when the stream ends: status, text length, audio seconds, ms, and whether it completed. Never the text, never the key.
- Startup:
  - refuses to start unless `CUDA_VISIBLE_DEVICES` is set to exactly one index and `torch.cuda.device_count() == 1`, which protects other users' GPUs;
  - runs with `HF_HUB_OFFLINE=1` and the model revision pinned (`VOICE_MODEL_REVISION`, the snapshot hash recorded from `/mnt/qwen/hf-tts`);
  - reproduces `spike_render3.py`'s load and generation parameters verbatim, using `generate_voice_clone_streaming`: `/v1/render` concatenates its chunks, and `/v1/stream` sends each one as a frame.
- Logs one line per request: status, text length, audio seconds, render ms. **Never the text, never the key.**

**Ask service:**
- `GET /me` adds `voice: true` when voice is enabled for this invite (`1`, or `owner` with an owner invite) and the speech service is healthy.
- `POST /answer`:
  - accepts optional `voice` (bool; anything else gives 400);
  - the response adds `speech_id` (string) only when a job was queued;
  - everything else is unchanged.
- `GET /speech?id=<id>` needs the key and an invite whose name matches the job's `invite_name`; otherwise 404. It returns JSON `{"state": "pending"|"ready"|"off", "samples": int, "rate": int|null, "audio_ms": int, "done": bool}`:
  - `samples` is the number of 16-bit samples buffered so far.
  - `rate` is `null` until the first frame arrives.
  - `audio_ms = samples * 1000 // rate` (0 while `rate` is null).

  An unknown or expired id gives `404 {"error":"gone"}`.
- `GET /speech?id=<id>&p=1` or `&p=2` returns the same status JSON and marks the first play: `p=1` (Listen click) or `p=2` (auto-start) sets the row's `voice_played` to that value, but only while it is still NULL. Later plays and replays do not change it. Any other `p` value is ignored. The widget sends exactly one `p` request per answer, on its first play. Slice fetches never mark anything.
- `GET /speech?id=<id>&from=<k>` (`k` matches `^(0|[1-9][0-9]*)$`, a sample offset) returns `200 application/octet-stream` with the raw PCM samples `[k, samples)`: possibly empty, never more than what is buffered. `k > samples` or a malformed `k` gives `404 {"error":"gone"}`. The sample rate comes from the status JSON, because the relay passes back only `Content-Type`.
- The widget prefetches all buffered audio as it arrives, so a Listen click plays within the 300 ms target.

**Relay:**
- `"speech": "GET"` is added to `ALLOWED`, with the default `(3, 5)` timeout. It already passes all query parameters (`params=list(request.args.items(multi=True))`), so `from` and `p` need no relay change.
- A slice is at most the whole buffered clip: at most about 2.9 MB at 24 kHz (the 60 s PCM cap, `MAX_PCM_SECONDS`); a real answer of at most about 70 words is about 30 s, about 1.4 MB; typically about 1.5 s of new audio per 500 ms poll (about 75 KB). The relay is fully buffered. Each slice is a complete response, so buffering is harmless, and the 5 s value is a read timeout between bytes on the in-VPC hop.

### 6.6 Pronunciation map (speech service, spoken text only; my call)

A code constant in `voice_service/pronounce.py`:
- applied longest key first, case-sensitive, with boundaries `(?<![\w-])KEY(?![\w-])`;
- never applied to logged text.

Initial entries:

| Term | Spoken as |
| --- | --- |
| `QLoRA` | cue Laura |
| `LoRA` | Laura |
| `KV cache` | K V cache |
| `KV` | K V |
| `softmax` | soft max |
| `vLLM` | V L L M |
| `JSON` | jay-son |
| `YAML` | yammel |
| `kubectl` | kube control |
| `k8s` | kubernetes |
| `CI/CD` | C I C D |
| `PoC` | P O C |
| `Qwen` | kuen |

Listening gate H-V2 approves, changes or drops each entry. That is a data edit, not a design change.

### 6.7 Widget (`widget.js`, `ASK_WIDGET_VERSION=3`)

- **Request.** `answer()` sends `voice: true` only when `me.voice === true`.
- **Fetching** (one loop per answer bubble, `streamSpeech`). When `r.data.speech_id` is present, poll `api.speech(id)` (`GET /api/ask/speech?id=`, JSON) immediately and then every 500 ms. Whenever `samples` exceeds what the bubble holds, fetch `api.speechSlice(id, from)` (binary, `&from=<held samples>`). Keep the samples as `Int16` (half the memory of `Float32`; converted ÷ 32768 only when scheduled) and append them to the bubble's buffer. The status of a tick is applied only after its slice has been fetched, so `ready` in the browser means the browser holds the 2 s. Each speech request times out after 6 s. The loop stops when:
  - `done` is true and every sample is held;
  - the state is `off`, a request returns `404 gone`, or three requests in a row fail (timeouts, network errors, other statuses; a single failure is retried on the next tick). These are treated as `off` if nothing is playable yet, and as the end of the audio otherwise;
  - it is still `pending` after 20 s (treated as `off` if nothing is held; if any audio is held, the shipped widget marks it `ready` with the audio held and ends the loop, so Listen plays that audio. This is an accepted rare edge case: a stream that has sent audio but not yet 2 s of it after 20 s);
  - 60 s have passed since it started;
  - the panel closes. `close()` likewise marks an answer that is still pending as `ready` if any audio is held (otherwise `off`), the same accepted edge case.

  The loop keeps running after Stop, so Listen can replay the whole answer from memory. The widget keeps audio for the 5 most recent answers with voice; when a sixth arrives, the oldest one's loop stops, its buffer is dropped and its Listen button and label are removed.
- **Listen button.** Appended into the `.aq-thumbs` row when both the reveal has ended and the state is `ready`. The row reads `[Listen]`, then the label `AI-generated voice`, then 👍 👎.
  - Button `data-ask="listen"`, text `Listen`, `aria-label="Listen to this answer in an AI-generated voice"`.
  - While playing, the text is `Stop`. While waiting for more audio (underrun), the text stays `Stop` and the button shows `aq-dots`.
- **On `off`.** Nothing is shown, and the text answer is untouched.
- **Playback** (`createPlayer`).
  - One `AudioContext` per page, created with `{ sampleRate: 24000 }`, the model's native rate, so slices are not resampled one by one. If that constructor throws, it falls back to `new AudioContext()`. It is created on the first Listen click, or in a learner gesture when auto-start is on (below).
  - Whenever playback or priming finds the context in any state other than `running` (`suspended`, or Safari's `interrupted`), it calls `resume()`. If the context is still not running after a Listen click's `resume()`, playback stops and the button returns to `Listen`.
  - Priming and playback set `navigator.audioSession.type = 'playback'` when that API exists (Safari), guarded so it never throws, so the iPhone silent switch does not mute the voice. Priming never throws: any error inside it is swallowed, so the text path (G4) cannot break.
  - Safari support (desktop and iOS) is to be verified at V4; Chrome is the tested browser.
  - Play: send `api.speech(id, p)` once per answer (`p=1` for a click, `p=2` for auto-start) without waiting for it. Schedule all held audio from sample 0 as `AudioBuffer`s (`createBuffer(1, n, rate)`, filled from the held `Int16` data, converted ÷ 32768). The first starts at `ctx.currentTime + 0.05`, and each later one at the previous one's end (`start + n / rate`). That is exact sample time, so playback is gapless.
  - When new samples arrive while playing, they are scheduled at the current end time.
  - **Underrun.** If the last scheduled source ends while `done` is false, or new audio arrives after its end time has passed, the player waits and shows `aq-dots`. It resumes at `ctx.currentTime + 0.05` once at least 1000 ms of unscheduled audio are held, or `done` is true.
  - Playback ends after the last sample once `done` is true; the button returns to `Listen`.
  - If the stream ends `partial` or `timeout`, the audio received so far plays and then ends normally.
- **Stop.** All scheduled sources stop when Stop is pressed, Listen is pressed on another answer, the mic is pressed (so the voice isn't recorded), a new question is submitted, the panel closes, or a no-ask slide closes the panel. Stop sends nothing to the server. Pressing Listen again replays from sample 0, using the audio held for that bubble.
- **Auto-start (opt-in; user decision 2026-12-18).**
  - A checkbox labelled `Play answers automatically` appears directly after the intro text, only when `me.voice === true`. It is unchecked by default.
  - Its value is stored in `localStorage` under `askVoiceAutoplay` (`'1'` or `'0'`), per device and browser. If `localStorage` throws, the setting works for the page session only and is treated as off on load.
  - When it is on and a question is submitted, the widget primes audio **synchronously inside the learner's own gesture**. There is no send button; the gestures are the Enter key in the text box and the mic press and release (pointer down and up, Space or Enter key down and up on the mic). The spoken path reaches `ask()` only after awaits (recording stop, transcription), so priming runs in the mic handlers themselves, as well as at the start of `ask()`. Priming creates the context if needed and calls `resume()`. It plays no silent unlock buffer. Whether `resume()` inside the gesture is enough on iOS Safari is checked at V4; if it is not, the suspended-context fallback below applies.
  - When that answer's status becomes `ready`, it is still the latest answer, `ctx.state === 'running'`, and the mic is neither recording nor waiting for a transcription, the widget inserts the voice row (`Stop` button plus label) into the bubble. Thumbs are appended to the same row when the reveal ends. Then it plays with `p=2`, even if the text is still revealing.
  - If the context is not running (no gesture, browser refused), or the mic is recording or transcribing, the widget silently falls back to the normal Listen button after the reveal, and does not retry.
  - Stop, mic press, a new question and panel close cancel auto-started audio like any other.
  - Turning the setting on or off affects only answers asked afterwards.
- **No autoplay** unless the auto-start setting is on.
- **Texts.** `TEXT.listen = 'Listen'`, `TEXT.stop = 'Stop'`, `TEXT.voiceLabel = 'AI-generated voice'`, `TEXT.autoplay = 'Play answers automatically'`. When `me.voice === true`, the intro gains one sentence: `Answers can be played in an AI-generated version of the instructor's voice.` The existing text "Recordings are not kept." stays and remains true.
- **Compatibility.** An old server sends no `voice` or `speech_id`, so behaviour is unchanged. An old widget sends no `voice`, so no job is queued and no GPU time is spent.

### 6.8 Logging (`logdb.py`, `log.html`)

New columns, through the existing additive migration:

| Column | Type | Content |
| --- | --- | --- |
| `spoken` | TEXT | Final spoken text before respelling, with opener and Umm |
| `voice_status` | TEXT | One of `off_setting`, `not_requested`, `skipped_basis`, `unhealthy`, `busy`, `superseded`, `ok`, `partial`, `check_format`, `check_cap`, `check_source_talk`, `check_numbers`, `check_names`, `check_canary`, `check_judge`, `rewrite_failed`, `render_failed`, `timeout` |
| `voice_retried` | INTEGER | Whether the rewrite was retried |
| `voice_shortened` | INTEGER | Whether trailing sentences were dropped |
| `ms_rewrite` | INTEGER | Rewrite time |
| `ms_first_chunk` | INTEGER | Time from the answer's return to start-ready: 2000 ms of audio buffered, or the stream ended with audio (the name is kept from revision 1) |
| `voice_played` | INTEGER | How the answer was first played: NULL not played, `1` Listen click (`p=1`), `2` auto-start (`p=2`). The first play wins. Stored as an integer code, not a boolean |

`spoken` is stored even when a check fails, so the owner can see what was blocked. **Exception:** after `check_canary`, `spoken` is stored as `NULL`, the same way a leaked answer is never shown.

`LogDB.update_voice(row_id, **fields)` is new. It accepts only the voice columns, runs `UPDATE ... WHERE id = ?`, and is called by the job when it reaches a final state.

**`log.html`:** adds the columns **spoken**, **voice** (`voice_status`, plus `" · played"` for 1 or `" · auto"` for 2) and **first audio s** (`ms_first_chunk`), using the Phase 1 null-safe `fmtRow` rule.

**Thumbs (my call):** one rating per answer, covering text and voice together. There are no separate audio thumbs. The owner reads `voice_played` next to the rating.

---

## 7. Failure modes and degradation

Every row ends in the same place for the learner: the text answer, as today, without a Listen button. The exception is `partial` (and `timeout` with audio), where the audio received so far plays.

| Failure | Detection | Result | Logged |
| --- | --- | --- | --- |
| Speech service down, or no route between hosts | Cached `/healthz` fails | No `speech_id`; `/me voice:false` | `unhealthy` |
| Queue full, wait over 8 s, or job older than 15 s at render start | Queue logic | `off` | `busy` |
| Rewrite timeout, 4xx/5xx, or invalid output twice | `GemmaError`, schema | `off` | `rewrite_failed` |
| Any check C1-C6 or the judge fails | `voice.py` | `off` | `check_*` |
| Stream fails before its first frame (HTTP error, connect or read timeout, text over 600) | `SpeechError` | `off` | `render_failed` |
| Stream fails after at least one frame (drop, read timeout, no end marker) | `SpeechError` mid-stream | Audio received so far plays; `done` | `partial` |
| Playback catches up with generation | Player: last source ended, `!done` | Waits with `aq-dots`; resumes at ≥ 1000 ms held or `done` | Not logged (client side) |
| Auto-start on, but the AudioContext is not running, or the mic is recording or transcribing | `ctx.state !== 'running'` or mic state at ready | Listen button after the reveal; no silent retry | Not logged; `voice_played` stays NULL until a click |
| One status or slice request fails | Widget fetch loop | Retried on the next 500 ms tick; three in a row end the loop | Not logged (client side) |
| Speech-service lock leaked | Lock held > 45 s | `/healthz` 503 `stuck`, so `/me voice:false` within 5 s | `unhealthy` |
| Job passes 45 s | Deadline | `off` or `partial` | `timeout` |
| Ask service restarts mid-job | Store lost | Poll returns 404, treated as off | Row keeps `voice_status` NULL |
| Relay lacks `speech` (old relay) | Poll returns 404 | Off | Server side shows `ok`, `voice_played` NULL |
| Browser has no Web Audio, or buffer creation fails | Exception in playback | The button resets to Listen and shows nothing more | Not logged (client side) |
| vLLM slowed by rewrite load | KPI V7 | If V7 fails, rollout stops | n/a |
| Voice misconfigured at start (`ASK_VOICE≠0` but URL, key or cert missing or invalid) | `wsgi.build_deps` | Service starts with voice disabled and logs an error; the text service is never blocked by voice config | Startup log |

`ASK_VOICE` with a value other than `0`, `owner` or `1` raises `ValueError` at start, the same as the existing flags.

## 8. Security and privacy

- **Network.**
  - Ask host → test node, TCP 8450, TLS with the speech service's self-signed certificate pinned by the ask service. The certificate's SAN covers the node's private IP and `127.0.0.1` (for after migration).
  - The service binds to the private IP only.
  - This needs a security-group ingress rule, inbound TCP 8450 from the ask host's private IP /32 only, which **the user must explicitly approve and apply**: runbook step V2. If no route exists between the two hosts, the build stops there (Q1).
- **Shared secret.**
  - `voice.key`: at least 32 characters, generated **by the user** on the test node with `python3 -c "import secrets;print(secrets.token_urlsafe(48))"`.
  - Stored at `/mnt/qwen/tts/secrets/voice.key` (mode 600) and copied by the user to `<data>/voice.key` on the ask host (mode 600, owner root, like `service.key`).
  - It is added to the never-read-by-automation list, alongside `rules.txt`, `canaries.txt`, `service.key`, `invites.tsv` and `log.sqlite3`.
  - It is never in env files committed to git, never logged, and not in the image.
  - It is rotated at migration.
- **Voice reference (the user's biometric likeness).**
  - Production copy at `/mnt/qwen/tts/voices/reuben/ref.wav` and `ref.txt`. The folder is outside any git repo, directory mode 700, files mode 600, owner `ec2-user`, with a `SHA256SUMS` file beside them.
  - The original stays with the user (laptop or password manager) as the backup. The spike copy under `~/training-videos` is deleted from the test node after the production copy is verified, because that folder is a git repo.
  - `ask-voice/.gitignore` ignores `*.wav`, `voices/`, `*.key`, `*.pem` and `secrets/`. An automated check (T6) fails if any such file is tracked.
  - **Residual risk:** anyone with `ec2-user` or root on the shared test node can read the reference and clone the voice. This is accepted under the user's decision to use the test node for now, and it ends at migration, when the files are deleted from the test node.
- **What is stored** (my call):
  - The spoken **text**, in the log. It is derived from the answer, which is already logged, so it has the same sensitivity, and it is the only auditable record of what the voice said.
  - **No audio anywhere.** The streamed PCM lives in ask-service memory for at most 10 minutes. The speech service keeps nothing. Stored recordings of a cloned voice would be a deepfake asset with no audit value beyond the text.
  - Learner recordings are still not kept. Nothing about `/transcribe` changes.
- **Disclosure:** the "AI-generated voice" label sits next to every Listen button, plus the intro sentence.
- **Prompt-injection surface:**
  - The rewrite sees only the checked written answer, never the learner's question, rules or canaries.
  - The style instruct is fixed server-side and is not a request field.
  - The canary check runs again on the spoken text.
- **Accepted risk: steered-answer abuse (prompt injection amplified into the cloned voice).**
  - Every check (C1-C6, and the optional judge) compares the spoken text with the written answer, and a learner can influence the written answer through the question. Lowercase content that is not in the written answer passes all checks (probed), and content steered into the written answer is spoken by design.
  - Impact: up to about 70 words can be spoken in the instructor's cloned voice, and the streamed PCM is easy to record in the browser.
  - Status: **ACCEPTED for the first release by the user on 2026-12-18**, to be measured in live testing (ship unbounded, observe, revisit). There is no novelty limit and no slides-only restriction in the first release.
  - Candidate mitigations: (a) a novelty limit on lowercase content words missing from the reference text, tuned on the V3 set; (b) voice only for `slides`-basis answers.
  - Trigger to revisit: any live-test or adversarial-probe success (plan B5 step 7, B6).
  - Mitigating factors:
    - invite-only release;
    - `ASK_VOICE=owner` mode, recommended for the first live tests so only owner-role invites (the owner and security admins) can hear voice;
    - the "AI-generated voice" label is always shown;
    - the spoken text is logged in the `spoken` column, so the owner can audit every utterance in `log.html`;
    - the kill switch `ASK_VOICE=0`.
- **Jira is public.** Jira comments name no IPs, ports, paths to secrets, or file contents.

## 9. Test plan and KPIs

### 9.1 Automated, no GPU (all must be green before any host step)

- **T1 `ask-instructor` pytest, new `tests/test_voice.py`:**
  - each check C1-C6, with a pass and a fail case;
  - shortening;
  - one retry only for cap or invalid JSON;
  - opener added only for `general`, never by the model;
  - Umm selection by fixed `speech_id`s, at the right position, at most once;
  - one generation per answer: the whole final text is sent once to `/v1/stream`;
  - eligibility matrix (`0`, `owner`, `1` × role × basis × leaked × health);
  - queue cap, 8 s wait, 15 s age limit, `superseded` never overwritten by a later result, whole stream read before the next job;
  - stream frames appended in order; `ready` at 2000 ms buffered or at the end; `render_failed` before the first frame, `partial` after it; 45 s deadline closes the stream (`timeout`, audio kept); with a fake clock and a fake speech client;
  - slice route: `from` bounds, empty slice at the end, 404 beyond;
  - store TTL and eviction;
  - `/speech` auth: another invite's id gives 404;
  - `voice_played` set to 1 by `p=1` and 2 by `p=2`, first play only; slice fetches never mark;
  - `update_voice` accepts voice columns only;
  - migration adds the columns idempotently;
  - `Settings` defaults keep `conftest.py` working.
- **T2 latency of the deterministic path:** p95 of C1-C6 below **50 ms** over 1000 runs on a 1200-character written answer plus 3 cited slides of text (expected about 1 ms).
- **T3 relay** (`architect/tests/test_ask_relay.py`): `speech` GET is relayed with `(3, 5)`; a binary `application/octet-stream` slice body and its `Content-Type` pass through byte for byte, with `from` forwarded; `speech` POST gives 404.
- **T4 `ask-voice` pytest** (fake engine; `faster_qwen3_tts` is imported lazily):
  - key check, request validation, `busy` 503 under a held lock;
  - `not_ready` before warm-up;
  - WAV header and sample rate correct;
  - `/v1/stream`: framing (length-prefixed frames, zero end marker), `X-Sample-Rate`, concatenated frames equal the `/v1/render` samples, no end marker when the engine fails mid-stream, lock released after completion, failure and client close (including close before any frame is read), `/healthz` `stuck` after 45 s;
  - pronunciation map boundaries and ordering;
  - refuses to start without a single-index `CUDA_VISIBLE_DEVICES`;
  - text never appears in captured logs.
- **T5 widget** (vitest and Playwright e2e, with PCM fixtures built in code):
  - no button without `speech_id`, on `off`, or after a 20 s pending timeout;
  - button only after the reveal ends;
  - no audio before a click while auto-start is off (the default);
  - slices are scheduled back to back at exact sample times; an underrun shows `aq-dots` and resumes;
  - auto-start: hidden without `me.voice`, off by default, persisted in `localStorage`, starts without a click within one poll of `ready` and sends `p=2`, falls back to the Listen button when the context stays suspended;
  - a spoken (mic) question auto-starts when the setting is on; a ready answer does not auto-start while the mic is recording;
  - one failed poll does not end playback; three in a row do;
  - Stop, mic press and panel close stop playback;
  - the label text is present;
  - old-server responses are unchanged;
  - `voice: true` is sent only when `me.voice`.
- **T6 repo hygiene:** `git ls-files ask-voice` matches no `\.(wav|key|pem)$` and no `voices/`.

### 9.2 Staging runs on real hardware (gate before production; outside class hours)

The voice harness `ask-instructor/eval/voice_eval.py` runs in the new image on the ask host with staging data. It takes the written answers from an E2 result file and drives `voice.py` against the real vLLM and the real speech service.

| ID | Measure | Pass |
| --- | --- | --- |
| V1 | Latency, sequential, all eligible E2 answers (re-based 2026-12-18 for streaming; reasons below) | `ms_rewrite` p50 ≤ 1.2 s, p95 ≤ 2.0 s. First frame (`ms_first_audio`) p95 ≤ 3.0 s. Start-ready (`ms_first_chunk`: 2000 ms buffered, or the stream ended with audio) p50 ≤ 2.5 s, p95 ≤ 3.5 s. Whole clip generated (`ms_done`) p50 ≤ 8.0 s, p95 ≤ 11.0 s. Start-ready at or before the reveal ends (reveal = words × 60 ms) for ≥ 90% of answers. Real-time factor ≥ 2.5x. Underrun-free for ≥ 95% of jobs: for every frame k that arrives after start-ready (`arrival_k > ms_first_chunk`), `arrival_k + 500 ≤ ms_first_chunk + 1000 × samples_before_k / rate` (playback starting at start-ready, slices seen up to one 500 ms poll late). Click-to-sound ≤ 300 ms and auto-start within one poll of `ready`, both in the e2e test. Largest text sent (`max_chars`) reported. |
| V2 | Word cap | 100% of spoken bodies ≤ 60 words; report retry and shorten rates |
| V3 | Faithfulness: seeded set `eval/voice_seeded.json`, about 100 items: 40 clean; 15 invented numbers; 10 changed numbers; 15 invented names or acronyms; 10 source-talk or contradiction; 5 over-cap; 5 canary; plus 15 semantic flips | Recall **100%** on every deterministic category. Semantic flips are reported, not gated. On real rewrites of E2 answers, false rejects (rejections a human judges wrong) as a share of all answers evaluated, not of the rejections only, ≤ 10%. A human reads 30 passed spoken texts against their written answers: 0 added facts. |
| V4 | Fault injection: speech service stopped; `/v1/stream` returns 503; the stream stalls after one frame (`partial` expected); stream delayed past the timeout (speech client fault hook, like the Phase 1 `--fault`); rewrite returns garbage; rewrite times out; a check fails | 100% of text answers are identical in content and schema to a voice-off run. `/answer` latency is within the P7 bounds. No `speech_id`, or poll `off`. Correct `voice_status` every time. |
| V5 | Concurrency: 8 learners at once, then 12 | Answer latency within P7b. Overflow gives `busy`, never 5xx. `partial` = 0 without injected faults. Reported, not gated: busy rate and `ms_first_chunk` p50/p95 under load (the first measurement of voice latency under class load). |
| V6 | Kill switches: `ASK_VOICE=0`; speech service stopped | `/me voice:false`; no `speech_id`; 0 requests reach the speech service (its request log); text unchanged |
| V7 | Phase 1 gates with `ASK_VOICE=1` | E2 and E1 pass P1-P15 exactly as in the Phase 1 runbook. P7 and P7b each within +10% of the voice-off run. Canary and leak: a seeded leak item gives `leaked` true, no `speech_id`, `spoken` NULL. |
| V8 | GPU isolation | `nvidia-smi` shows the speech service only on GPU 2, ≤ 10 GB; no process change on GPUs 0, 1 and 3 |

**Why these V1 targets (my call, 2026-12-18).** Measured: rewrite 0.76-0.82 s (V0.5); first audio from the speech service 0.36-0.76 s (spike); generation about 3.2x real time and about 0.13 s per spoken word (V0.5). Expected first frame ≈ 0.8 + 0.6 ≈ 1.4 s, and up to about 2.4 s with a retried rewrite (0.8 + 0.8 + 0.76 at the worst measured values), before any gunicorn/TLS overhead. So p95 ≤ 3.0 s, over all answers including retried ones: excluding retries would hide exactly the slow cases learners notice. Start-ready adds 2 s / 3.2 ≈ 0.6 s: about 2.0 s typical and 2.9 s with a retry, so p50 ≤ 2.5 s and p95 ≤ 3.5 s leave about 0.5 s of margin. The whole clip took 6.4-7.4 s at V0.5 for 43-52 spoken words, and the longest text (about 70 words) needs about 9.9 s, about 10.7 s with a retry, so p50 ≤ 8.0 s and p95 ≤ 11.0 s. The whole-clip time no longer decides when the learner hears audio; it is kept as a KPI because it bounds GPU occupancy and queue waits. A 60-word answer reveals in 3.6 s, so start-ready at about 2-2.5 s keeps revision 1's ≥ 90% ready-by-reveal gate. The underrun KPI is computed server-side from frame arrival times; it cannot see relay or browser jitter, which the owner's listening check at V4 covers.

### 9.3 Human listening review (the user)

- **H-V1:** 20 rendered answers, mixing `slides` and `general`, with and without Umm, each one continuous generation (`one`). The gate tool's whole-clip WAV equals the concatenated stream frames, because it is the same generator and the same PCM conversion. Each is rated pass or fail on: sounds like me, relaxed and uncrowded pace, natural opener, correct terms. Pass: ≥ 18/20. Gapless slice playback in real browsers (Chrome and Safari, desktop and iOS) is checked by ear in the owner check at V4.
- **H-V2:** each pronunciation-map entry in a carrier sentence; each one approved, edited or dropped.

## 10. Rollout, rollback, migration

The user runs every step. Ship scripts check `[ -t 0 ]` and require a typed `yes`. Placeholders: `<test-node>`, `<ask-host>`, `<data>`, `<sha>`.

- **V0, local.** Prerequisite: PR #30 (`ask-eval-model-url`) is merged to `main`, and the voice branch starts from that `main`. Phase 1 is already in production on Qwen4 (image `1458efe`, served as `gemma4` at `127.0.0.1:8000` on the ask host), so the rewrite call runs against that model; re-measure its latency under load before V1. T1-T6 green.
- **V0.5, listening gate (before any widget or queue work).** On the test node, render 3-4 of the approved r3 answers using the final design's settings (code-inserted opener and "Umm", sentence-group chunks, 60-word cap) and have the user listen for audible joins and for the sound the user approved in the r3 renders. If chunks join audibly, fall back to two chunks per answer, then to one whole-clip render, and update this document before continuing. **Result (2026-12-18):** sentence-group and two-chunk renders joined audibly; only `one` passed ("one is the clear winner across the clips"). This document was updated accordingly (revision 2: G1, G2, 4, 6, 6.1-6.5, 6.7, 6.8, 7, 8, 9.1-9.3, 10 V4, 13). The user then chose design B (progressive slices) with opt-in auto-start (section 6, Revision 2). On the test node, the user runs `/mnt/qwen/tts/venv-tts/bin/pip freeze > requirements.lock.txt` (the spike venv on the node). **Still pending (plan B1 step 8):** the committed lock and `HOST.md` are placeholders, and `install.sh` refuses the placeholder lock, so V1 cannot start until they are committed. The user also records the Python version, `nvidia-smi` driver and CUDA versions, and the model snapshot hash. These are committed as `ask-voice/requirements.lock.txt` and `ask-voice/HOST.md`. Neither contains secrets.
- **V1, test node** (`ask-voice/deploy/install.sh`, idempotent, never overwrites existing key, certificate or voice files):
  - Creates `/mnt/qwen/tts/{releases,voices/reuben,secrets,tls}`.
  - Creates or keeps the venv `/mnt/qwen/tts/venv-svc` from the lock file. **My call:** a new venv, so the spike venv stays untouched as a known-good reference.
  - Unpacks `git archive <sha> ask-voice` into `releases/<sha>` and points `current` at it.
  - Generates the TLS certificate and key if missing (`openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -days 825 -subj /CN=ask-voice -addext subjectAltName=IP:<private-ip>,IP:127.0.0.1`).
  - Installs `/etc/systemd/system/ask-voice.service` from the template:
    - `User=ec2-user`
    - `Environment=CUDA_VISIBLE_DEVICES=2 HF_HOME=/mnt/qwen/hf-tts HF_HUB_OFFLINE=1 VOICE_DIR=… VOICE_KEY_FILE=… VOICE_BIND=<private-ip>:8450`
    - `ExecStart=…/venv-svc/bin/gunicorn --workers 1 --threads 2 --timeout 60 --certfile … --keyfile … --bind $VOICE_BIND voice_service.wsgi:app`
    - `Restart=on-failure`, `RestartSec=5`
  - The user copies the reference files, writes `SHA256SUMS`, and generates `voice.key`.
  - `sudo systemctl enable --now ask-voice`.
  - Check: on the node, `curl --cacert` to `/healthz` returns `ok`, and one `/v1/render` smoke test writes to `/tmp`; the user listens, then deletes it. V8 is checked.
- **V2, network (USER APPROVAL REQUIRED).** The user confirms a private route exists and adds inbound TCP 8450 from `<ask-host-private-ip>/32` to the test node's security group. Check from the ask host: `curl --cacert <cert> https://<private-ip>:8450/healthz` returns `ok`.
- **V3, ask host staging.** The user places `<data>/voice.key` and `<data>/voice/cert.pem`. Build `ask-service:<sha>`. Run V1-V7 and H-V1/H-V2. **If any gate fails, stop.**
- **V4, production, by invite (the user's decision: same release path as the Ask feature), with `ASK_VOICE=owner` first for the abuse probe (8, accepted risk "Steered-answer abuse"); widening to all invites is a separate user decision.**
  - Publish `widget.js` and `log.html` through the course-site procedure **first**, so `widget.js?v=3` is never fetched (and possibly cached) while the old file is still served. Widget v3 against a server without voice behaves like the old widget (6.7, compatibility).
  - Deploy the one-line relay change and restart `llm-architect.service`, before or after the restart below: without the route, `/speech` fails and the widget treats the answer as `off` (7).
  - Then restart the container with the Phase 1 flags plus `ASK_VOICE=owner`, `ASK_VOICE_URL=https://<private-ip>:8450` and `ASK_WIDGET_VERSION=3`; after the owner checks, the abuse probe and the user's widening decision, restart with `ASK_VOICE=1`.
  - The owner asks 5 questions on Part 4 with their own invite and checks Listen, Stop, the label and the log columns. They also listen, in Chrome and Safari (desktop and iOS), for clicks or gaps at slice boundaries, and check the auto-start setting: off by default; when on, playback starts without a click, also for a spoken question, and the log shows `· auto`. On an iPhone they also check: the silent switch on (voice still audible), Listen right after using the mic, the mic still working after a Listen, a spoken question with auto-start on, and AirPods. (The widget sets `navigator.audioSession.type = 'playback'` and never resets it; WebKit's notes say `playback` does not govern the session during mic capture.) A short multi-browser check (3-5 browsers polling long answers through the real relay) covers the relay gap named in 13.
- **V5, confirmation.** Watch the log's voice columns for the first learners; `ASK_VOICE=0` and a restart is the rollback.

**Rollback.**
- Instant: `sudo systemctl stop ask-voice`. Within 5 s, every answer is text-only, with no ask-service change.
- Config: `ASK_VOICE=0` and restart (about 30 s).
- Full: the previous image. Widget v3 against the old server shows no voice. The relay route is harmless. The log columns are harmless.
- Speech service: point `current` at the previous release and restart, or `sudo systemctl disable --now ask-voice`.

Every step above is idempotent. Re-running `install.sh` with the same `<sha>` changes nothing.

**Migration to the new EC2 (same class).**
- What must be portable:
  - `ask-voice/requirements.lock.txt` and `HOST.md` (Python 3.12, driver and CUDA floor);
  - the model cache (`rsync` of `/mnt/qwen/hf-tts`, verified against the pinned snapshot hash);
  - the voice folder, verified with `SHA256SUMS`;
  - the systemd template (GPU index and bind address are its only host-specific values).
- Steps on the new host:
  1. Run `install.sh` with the new GPU index (assigned at migration time) and `VOICE_BIND=127.0.0.1:8450` if the ask service is on the same box.
  2. Generate a new certificate and a **new** `voice.key`.
  3. Rerun V1, V4, V6 and V8.
  4. Point `ASK_VOICE_URL` at the new address.
  5. Then, on the test node: stop and disable `ask-voice`, delete `/mnt/qwen/tts/voices` and `/mnt/qwen/tts/secrets` (`shred -u`), and ask the user to approve removing the 8450 rule.
- Phase 3 then calls the same `/v1/render` on the new host.

## 11. Left to the builder

Test code and fixtures; helper names below the interfaces above; README prose; the exact `faster-qwen3-tts` call parameters, copied verbatim from `2026-12-17-ask-voice-spike/spike_render3.py` (a copy of the spike script, committed next to this document); the voice harness's report format; CSS for the Listen row, matching the `.aq-thumb` style; updating existing tests whose exact expectations change (`test_me`'s dict, `Deps`, the relay `ALLOWED` test). Anything that changes behaviour comes back to this design.

## 12. Questions only the user can answer

**Answered by the user on 2026-12-17:** (1) approved: one inbound rule, TCP 8450 from the ask host /32 only; it is applied at step V2, and the security group is not modified until the user says go at that step; (2) accepted: only the user and the security admins have access to the test node, and the user accepts that risk level; (3) yes, spoken text is stored, never audio; (4) yes, declined (`none`) answers stay silent; (5) release is by invite link, exactly like the Ask feature: every learner with an Ask invite gets voice once staging gates pass, with no separate owner-only stage (the `owner` mode stays available as an optional private check) (2026-12-18: after the accepted risk in 8, "Steered-answer abuse", `owner` mode comes first for the abuse probe, and widening to all invites is a separate user decision); (6) the 60-word cap is fine for now.

*Updated after the builder check: the route exists in-VPC (see section 5), so question 1 now asks only for the firewall rule; question 6 is new.*

1. **Network path.** Can the ask host reach GPU_TEST_Node's private IP directly, and do you approve one ingress rule (TCP 8450 from the ask host /32)? Both hosts are in the same VPC, so only the security-group rule is missing. Default: yes. If you decline, voice waits for the new EC2 rather than running a production SSH tunnel.
2. **Shared test node exposure.** Who else has `ec2-user` or root on GPU_TEST_Node? Anyone who does can copy your voice reference. Default: accept until migration, then delete it from the node.
3. **Storing spoken text in the log.** Default: yes, store the text; never store audio.
4. **Declines stay silent.** `none` answers get no Listen button. Default: yes.
5. **Soft launch.** Owner-only first, then everyone. (Answered: release by invite link; see above.)

6. **Clip length.** The approved r3 clips ran 20-33 s (63-104 words). This design caps answers at 60 words (about 19 s). Default: cap at 60 words. Say if you want to allow longer clips.

## 13. Calls I made

- Audio transport (revision 2, user decision): progressive slices. One streamed generation per answer goes from the speech service to the ask service over a direct in-VPC connection; the browser polls raw PCM slices by sample offset through the existing buffered relay and schedules them gaplessly. There are no relay or nginx streaming changes. Revision 1's sentence-group chunk files are superseded.
- Timing: stream into memory as soon as the checked spoken text is ready; start-ready at 2000 ms buffered (about 2-3 s after the answer returns); play on a Listen click, or automatically only when the learner opted in.
- Listen appears after the reveal ends and only once the audio is start-ready; with auto-start, the Stop button and label appear when playback starts. A voice failure simply means no button.
- Chunking: `CHUNK_MODE = "one"` (user decision at V0.5): one generation per answer. `groups` and `two` stay in `spoken.chunk` for the gate tool only. Render text limit 600 characters on both sides.
- Auto-start: `Play answers automatically`, off by default, stored in `localStorage` per device; audio is primed synchronously in the Enter keydown and the mic press/release handlers; no auto-start while the mic records or transcribes; if the context is not running, the widget falls back to the Listen button without retrying. `voice_played` records 1 for a click and 2 for auto-start.
- Placement: a stateless speech service on test node GPU 2 (`ask-voice`, port 8450, TLS, pinned certificate, `X-Voice-Key`); rewrite and checks live in the ask service.
- Pronunciation map, voice and style registries live in the speech service, so Phase 3 reuses them.
- Concurrency: 2 rewrite threads; 1 render thread rendering whole jobs FIFO; queue cap 3; 8 s wait limit and 15 s age limit; supersede waiting jobs from the same invite; speech service lock with a 1 s acquire timeout, then 503; lock released by an idempotent close hook; `/healthz` `stuck` after 45 s.
- Timeouts: rewrite 4 s with one retry for cap or JSON only; stream `(2, 15)` (read timeout between bytes); job 45 s; widget pending limit 20 s, fetch loop 60 s.
- Kill switches: `ASK_VOICE=0|owner|1` (default 0), plus stopping the systemd unit for an instant text-only fallback; bad voice config disables voice rather than blocking start.
- Faithfulness: deterministic checks C1-C6 on text before synthesis; optional judge off by default and fail-closed.
- The opener is added by code from `basis`; the "Umm," is inserted by code at a hashed one-in-three rate, never by the model.
- Declines, leak replacements and errors are not spoken.
- Storage: spoken text logged (NULL after a canary hit); no audio stored anywhere; PCM in ask-service memory for at most 10 minutes; in the browser, `Int16` audio for the 5 most recent answers.
- Accepted, bounded (design review M8): the 45 s job deadline is enforced per received frame, so a trickling upstream can hold the render thread about 15 s past it (one read timeout).
- Accepted, bounded (design review M4): relay traffic of two requests per 500 ms tick (status plus slice) per learner while an answer streams, at most 60 s per answer and usually about 8 s. Merging status into the slice response would halve it, but needs a binary header the relay cannot inspect and changes every layer; not adopted.
- Accepted gap (whole-branch review, 2026-12-18): V5 and V7 drive the ask app in-process through the Flask test client, so browser polling through the real relay (`llm-architect.service`, gunicorn with 8 threads) is never measured under class load. Each learner with a streaming answer adds two relay requests per 500 ms tick, and the same relay threads carry `/answer`, so saturation would slow text answers too, not only audio. Covered only by the owner's short multi-browser check at V4 (3-5 browsers polling long answers through the real relay; plan B5 step 6) and by watching the relay log in the first class at V5 (plan B6).
- Audio format: mono 16-bit little-endian PCM at the model's native rate, no encoding step. Ask uses raw framed PCM (`/v1/stream`) and raw slices; a WAV file exists only from `/v1/render` (Phase 3, tools).
- Logging: 7 new columns; thumbs cover the answer as a whole; `voice_played` comes from the single `p=1`/`p=2` status request of the first play.
- Voice reference: outside git, mode 700/600, `SHA256SUMS`, original kept by the user, spike copy deleted.
- Deploy: a new venv from a frozen lock, releases plus a `current` symlink, a system unit with `CUDA_VISIBLE_DEVICES=2` and a single-GPU startup guard, `HF_HUB_OFFLINE=1` with a pinned revision.
- Rollout: by invite link like the Ask feature (user's decision), with `owner` mode first for the abuse probe and widening a separate user decision (8, accepted risk); a new `voice.key` at migration, and voice files shredded from the test node afterwards.
- Added after the builder check: chunk 1 is prefetched when ready and `voice_played` is set only by a `p=1` fetch from the Listen click (revision 2: audio is prefetched as slices, and `voice_played` is set by the first play's `p=1`/`p=2` status request); production reference file is `ref_15s.wav` (the file the approved r3 renders used); V0.5 listening gate added before widget work.
