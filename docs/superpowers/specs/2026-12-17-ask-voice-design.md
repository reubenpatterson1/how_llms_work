# Ask the instructor, Phase 2: spoken answers in the instructor's cloned voice

Date: 2026-12-17. Worktree `ask-all-parts`. Status: design, revision 1. Nothing here has been built or deployed.

Builds on `2026-12-16-ask-all-parts-design.md` (called "the Phase 1 design" below), which lists Phase 2 as out of scope (its section 3.3). Labels:

- **User decision**: decided by the user; not open here.
- **My call**: proposed by the spec author, with a reason. The user can overturn any of these.
- Everything else is a fact checked against the code in this worktree (file references given), or a requirement that follows from those facts.

---

## 1. Intent and why

Learners on Parts 4 and 5 ask the "Ask the instructor" widget a question and get a checked text answer (`basis`, `answer`, `citations`). The instructor wants each answer also playable **in his own cloned voice**, so the widget feels like the instructor-led class learners know. The text answer stays the primary, always-shown output. The voice is an optional layer on top. It must never delay, change or endanger the text answer.

The spike (2026-12-17, user-approved) settled the voice stack and style. This document turns it into a service, a request flow and a rollout.

## 2. Goals (must-have)

- **G1.** Every eligible answer (`basis` `slides` or `general`, not leaked) can be played as speech in the instructor's cloned voice. Playback starts only when the learner presses **Listen**. A **Stop** control is always available.
- **G2.** Near-instant feel. The audio is pre-rendered while the text is being revealed, so in most cases Listen plays within 300 ms of the press.
- **G3.** The spoken text is a short conversational rewrite (body capped at 60 words), not a read-out of the written answer. Code enforces the cap, the general-answer opener, the "Umm," rate and a deterministic faithfulness check. All of this runs on **text, before synthesis**.
- **G4.** The text path keeps its current latency and behaviour. Any voice failure means "no Listen button for this answer", nothing more.
- **G5.** The speech service is a separate, stateless, reusable component (text in, WAV out). It runs on GPU 2 of GPU_TEST_Node now, moves to the new EC2 later, and a Phase 3 video stage can consume its output.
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
- No autoplay, ever. That includes after a page reload or the next answer.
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

**Recommended: (B).** It needs one line of relay change and no nginx change. Each chunk is a complete WAV, so buffering at any layer is harmless. It reaches first audio almost as fast as (C). (A) is too slow for short answers. (C) costs the most for about 1 s of gain that the pre-render already hides.

### 6.1 The decided design, components

1. **Speech service `ask-voice`** (new top-level folder `ask-voice/`, package `voice_service`). Runs on GPU_TEST_Node, `CUDA_VISIBLE_DEVICES=2`, under systemd.
   - It is stateless: text in, one complete WAV out.
   - It knows nothing about Ask: no rewrite, no checks, no invites.
   - It owns the voice registry, the style registry and the pronunciation map, because those belong to the voice, and Phase 3 needs them too.
   - **My call:** placing it this way makes it the reusable component. A Phase 3 video stage calls the same `/v1/render` and receives WAV chunks plus their durations.
2. **Ask service additions** (`ask_service/voice.py`, new). Holds the rewrite, the checks, chunking, the job queue, the in-memory audio store and the speech client. Adds the `GET /speech` route, a `voice` flag in `/me`, a `voice` request field and a `speech_id` response field in `/answer`, and new log columns.
3. **Relay:** `ALLOWED["speech"] = "GET"`. That is the only change.
4. **Widget:** polls speech readiness while the text reveals, shows a Listen/Stop button labelled "AI-generated voice", and plays chunks with Web Audio.

### 6.2 Request flow (my call: pre-render during the reveal, play on click)

```
Browser            Relay (course site)     Ask service (ask host)            vLLM (ask host)   ask-voice (test node GPU 2)
  |--POST answer {.., voice:true}-->|------>| route/pick/answer (unchanged)     |                  |
  |                                 |       | log row; eligible? queue job      |                  |
  |<---- {answer.., speech_id} -----|<------| respond immediately                |                  |
  | start word reveal (60 ms/word)  |       | [rewrite pool] rewrite call ------>| ~1 s, no think   |
  | poll GET speech?id= every 500ms |       | checks on TEXT (ms); opener; Umm  |                  |
  |<---- {state:"pending"} ---------|<------| [render thread] chunk 1 --------------------------------> /v1/render
  |                                 |       |<--------------------------------------------------- WAV (~1.5 s)
  |<---- {state:"ready",chunks:1} --|<------| chunks 2..n rendered in order --------------------------> ...
  | reveal ends: thumbs + [Listen] "AI-generated voice"
  | learner presses Listen -> AudioContext created (user gesture)
  |--GET speech?id=&n=1------------>|------>| audio/wav from memory              |                  |
  | play 1; prefetch n=2 once status shows chunks>=2; schedule back to back; Stop cancels all
```

Order inside the job: written answer → spoken rewrite (about 1 s) → deterministic checks (milliseconds) → render chunk 1, then chunks 2..n. The text answer has already gone out before any of this starts. If a check fails, the job ends as `off`, the poll returns `off`, and the learner never sees a Listen button for that answer.

**Timing.** Rewrite (about 1 s) plus chunk 1 render (6-15 words, so about 2-5 s of audio, at 3.2x plus 0.4 s overhead, about 1-2 s) gives about 2-3 s from the answer's return to "ready". A 60-word answer reveals in 3.6 s and longer answers take longer, so Listen is usually ready when the reveal ends. For very short answers it appears 1-2 s after the reveal. KPI V1 measures this.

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

> You turn a written answer into what a friendly teacher would say out loud to one learner. Use only facts from the written answer; you may leave details out, but add no new facts, names, numbers, examples or claims. Write 40 to 55 words in 2 to 4 short sentences of plain spoken English. Write numbers as digits exactly as they appear in the written answer. No lists, headings, symbols, code, links or parentheses. Do not mention slides, the course, the instructor, or where the information comes from, and do not say whether anything is covered. Do not greet, and do not use filler words such as um, uh or umm.

The user text is `WRITTEN ANSWER:\n<body>`. For `general`, `<body>` is the written answer with `LEAD_IN` removed (using `checks._LEAD_IN_RE`). For `slides`, it is the answer as returned.

**Retry.** Exactly one retry is allowed, and only for invalid JSON or a word count over the cap. The retry appends `Your last version had N words. Write at most 50 words.` (for invalid JSON: `Reply with valid JSON.`). Any other check failure ends the job with no retry.

**Deterministic checks** run on the model's body, in this order. The first failure sets `voice_status` and ends the job. Newlines are replaced with spaces first. Words are whitespace-separated tokens that contain a letter or digit.

| # | Check | Fails when | Status |
| --- | --- | --- | --- |
| C1 | Format | It contains any of `[ ] ( ) { } < > \` * # \|`, `http`, or `www.` | `check_format` |
| C2 | Length | Fewer than 8 words; or more than 60 words after the one retry **and** after shortening. Shortening drops whole trailing sentences (split with `(?<=[.!?])\s+`) while there are more than 60 words. If the first sentence alone is over 60 words, that is a fail. | `check_cap` |
| C3 | Source talk | It matches `\b(slides?\|course\|instructor\|wait)\b` (case-insensitive; the `\|` is table escaping for `|`). This catches the spike's "wait, actually the slides do touch on this" failure. | `check_source_talk` |
| C4 | Numbers | A digit token `\d+(?:[.,]\d+)*` (commas stripped) whose value is not among the written answer's digit values. Or a number word (`two` to `twenty`, `thirty`, `forty`, `fifty`, `sixty`, `seventy`, `eighty`, `ninety`, `hundred`, `thousand`, `million`, `billion`; `one` excluded because it is also a pronoun) that appears neither as the same word in the written answer nor as its value among the written digits. `%` and `percent` are ignored when comparing values. | `check_numbers` |
| C5 | Names and terms | Any token `[A-Za-z][A-Za-z0-9.+/-]*` that (a) has an uppercase letter after its first character, or (b) contains a digit, or (c) starts with an uppercase letter and is not sentence-initial, or (d) is sentence-initial, capitalised and not in `STARTERS` (below), and does not appear case-insensitively as a whole token in the reference text. The reference text is the written answer plus, for `slides`, the text of every stage of every cited slide. Allowed regardless: `I`, `I'm`, `I'd`, `I'll`, `OK`, `Okay`. | `check_names` |
| C6 | Canary | `checks._norm`-substring match of any canary against the **final** spoken text, after the opener and Umm are added | `check_canary` |

`STARTERS` (exact): The, This, That, These, Those, It, Its, It's, So, And, But, Or, If, When, What, Why, How, Where, Which, You, Your, You'll, You're, We, Our, They, Their, A, An, In, On, For, With, Then, Now, Here, There, Each, Every, Instead, Also, Once, Because, To, At, By, As, Think, Basically, Most, Some, Many, Another, After, Before, First, Next, Finally.

**Optional judge (N1).** `ASK_VOICE_JUDGE=1` (default `0`). It runs after C1-C6 pass:
- one call with `max_tokens 8`, timeout 1.5 s, thinking off, schema `{"faithful": boolean}`;
- prompt: "Does SPOKEN state anything that WRITTEN does not support, or contradict WRITTEN? Answer faithful=false if so."

`false`, a timeout or an error gives `check_judge`, so it fails closed. What it adds: some coverage of negation flips and paraphrased wrong claims. What it costs: 0.5-1.5 s before chunk 1, one more vLLM request per answer, and an unmeasured error rate of its own. It stays off unless V3's semantic set shows that it catches flips with a false-reject rate of 10% or less.

**What the deterministic check cannot catch** (stated in the README and accepted for rollout):
- negation or direction flips ("increases" vs "reduces");
- changed relationships between terms that are present ("the encoder feeds the decoder" reversed);
- wrong lowercase claims built from common words;
- an invented name at the start of a sentence that happens to be in `STARTERS`;
- emphasis or omission that misleads;
- a number word written as a compound ("twenty five" for written "25") is falsely rejected, which is safe: the answer simply has no audio.

The human faithfulness read in V3 measures the residual.

**Assembly** (after C1-C5, before C6). This order means the model never decides the opener:
1. If `basis` is `general`, prefix `That's not something the slides cover, but in general, `.
2. "Umm" (user preference). If `int(speech_id[:8], 16) % 3 == 0`, insert `Umm, ` at the start of the body's second sentence, or at the start of the body if it has one sentence. Capitalisation is left unchanged. Learners never see the spoken text, and TTS ignores case.

**Chunking** (my call). Split the final text into sentences:
- Chunk 1 is the shortest prefix of whole sentences with at least 6 words. A single sentence longer than that is chunk 1 on its own.
- The rest are grouped greedily into chunks of at most 30 words. A longer sentence is its own chunk.
- At most 5 chunks.

A small first chunk gives fast first audio. Sentence-aligned chunks fall on natural pauses, so joins are inaudible if prosody holds (listening gate H-V1). If H-V1 rejects the joins, the fallback constant is 2 chunks: chunk 1 as above, then the rest as one chunk. This changes a constant, not the design.

### 6.4 Jobs, concurrency, timeouts, store (ask service)

**Workers** (my call), started by `wsgi.py` only when voice is enabled:
- **Rewrite pool:** `ThreadPoolExecutor(max_workers=2)`.
- **One render thread:** a FIFO queue of jobs. It renders **all chunks of one job before starting the next**, so audio never cuts mid-answer because of another learner.
- Queue cap: 3 jobs waiting. Beyond that, a new job gets `busy`.
- A job that waits more than 8 s before its first chunk starts gets `busy`.
- When a new job for the same invite is queued, that invite's jobs that are still waiting and not rendering are cancelled (`superseded`).

**Speech client:** one `requests.Session`, POST `/v1/render`, timeout `(2, 15)` per chunk, server certificate pinned with `verify=<data>/voice/cert.pem`.
- A failure on chunk 1 gives `render_failed`.
- A failure on a later chunk gives `partial`: the chunks already rendered stay playable and `done` becomes true.
- The job deadline is 45 s from queueing; past it, `timeout`.

**Store:** a dict keyed by `speech_id` (`secrets.token_hex(16)`) holding `invite_name`, `row_id`, `state` (`pending`, `ready`, `off`), `chunks: list[bytes]`, `done`, `reason`, `created`.
- Time to live 600 s; at most 32 jobs.
- When full, evict the oldest job that is `done` or `off`. If none can be evicted, new jobs get `busy`.
- Purged on every access, as `purge_tids` does today.
- Memory only. A restart drops it.

**Limiter:** voice work runs after `limiter.finish`, so it never blocks the learner's next question. `/speech` does not touch the limiter.

**Speech service** (single GPU): gunicorn with 1 worker and 2 threads. One render at a time behind a lock. A second concurrent render returns `503 {"error":"busy"}` immediately, as a guard, since the ask service already serialises.

**Capacity:** one GPU-second renders about 3.2 s of audio. A 65-word answer is about 20 s of audio, so about 6 s of GPU time, so about 10 answers per minute. Overflow degrades to text-only.

### 6.5 APIs

**Speech service** (TLS, self-signed certificate, binds to the node's private IP on port **8450**):
- `GET /healthz`: `200 ok` once the model is loaded and warmed, `503` before then. No key.
- `POST /v1/render`:
  - Header `X-Voice-Key` (compared with `hmac.compare_digest`).
  - JSON `{"text": 1-400 chars, "voice": "reuben", "style": "teacher_warm"}`. `voice` and `style` must be registered names: voices come from `VOICE_DIR/<name>/ref.wav` + `ref.txt`, and the only style is `teacher_warm`, mapped to the exact spike instruct.
  - Applies the pronunciation map (6.6), renders, and returns `200 audio/wav`: one complete RIFF file, mono 16-bit PCM at the model's native rate, not resampled. Headers `X-Audio-Seconds` and `X-Render-Ms`.
  - Errors as JSON `{"error": code}`: 400 `bad_request`, 401 `unauthorized`, 503 `busy` or `not_ready`, 500 `failed`.
- Startup:
  - refuses to start unless `CUDA_VISIBLE_DEVICES` is set to exactly one index and `torch.cuda.device_count() == 1`, which protects other users' GPUs;
  - runs with `HF_HUB_OFFLINE=1` and the model revision pinned (`VOICE_MODEL_REVISION`, the snapshot hash recorded from `/mnt/qwen/hf-tts`);
  - reproduces `spike_render3.py`'s load and generation parameters verbatim, using `generate_voice_clone_streaming` with the chunks concatenated.
- Logs one line per request: status, text length, audio seconds, render ms. **Never the text, never the key.**

**Ask service:**
- `GET /me` adds `voice: true` when voice is enabled for this invite (`1`, or `owner` with an owner invite) and the speech service is healthy.
- `POST /answer`:
  - accepts optional `voice` (bool; anything else gives 400);
  - the response adds `speech_id` (string) only when a job was queued;
  - everything else is unchanged.
- `GET /speech?id=<id>` needs the key and an invite whose name matches the job's `invite_name`; otherwise 404. It returns JSON `{"state": "pending"|"ready"|"off", "chunks": k, "done": bool}`. An unknown or expired id gives `404 {"error":"gone"}`.
- `GET /speech?id=<id>&n=<k>` (1-based) returns `200 audio/wav` if chunk k exists, otherwise 404. Fetching `n=1` with `p=1` (sent only by the Listen click, never by prefetch) sets the row's `voice_played` to 1. The widget prefetches chunk 1 as soon as it is ready, so playback starts within the 300 ms target on click. The relay `ALLOWED` entry for `speech` must pass the `p` query parameter.

**Relay:**
- `"speech": "GET"` is added to `ALLOWED`, with the default `(3, 5)` timeout.
- A chunk is at most about 30 words, which is about 10 s, which is about 480 KB at 24 kHz.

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
| `YAML` | yam-ul |
| `kubectl` | kube control |
| `k8s` | kubernetes |
| `CI/CD` | C I C D |
| `PoC` | P O C |
| `Qwen` | chwen |

Listening gate H-V2 approves, changes or drops each entry. That is a data edit, not a design change.

### 6.7 Widget (`widget.js`, `ASK_WIDGET_VERSION=3`)

- **Request.** `answer()` sends `voice: true` only when `me.voice === true`.
- **Polling.** When `r.data.speech_id` is present, start polling `api.speech(id)` (new; `GET /api/ask/speech?id=`, JSON) every 500 ms. Stop at `ready`, `off`, a 404, or after 20 s (treated as `off`).
- **Listen button.** Appended into the `.aq-thumbs` row when both the reveal has ended and the state is `ready`. The row reads `[Listen]`, then the label `AI-generated voice`, then 👍 👎.
  - Button `data-ask="listen"`, text `Listen`, `aria-label="Listen to this answer in an AI-generated voice"`.
  - While playing, the text is `Stop`. While waiting for a later chunk, the text stays `Stop` and the button shows `aq-dots`.
- **On `off`.** Nothing is shown, and the text answer is untouched.
- **Playback.**
  - On the first Listen click, create one `AudioContext`. A user gesture is present, so autoplay policy is satisfied.
  - Fetch chunk n with a binary fetch (`api.speechChunk(id, n)`; it returns an `ArrayBuffer` and keeps the same headers and timeout handling).
  - Decode with `decodeAudioData` and schedule each `AudioBufferSourceNode` at the previous one's end time.
  - Fetch chunk n+1 as soon as the status shows `chunks ≥ n+1`; poll every 300 ms while `!done`.
  - Playback ends after the last chunk once `done` is true.
- **Stop.** Stop is pressed, Listen is pressed on another answer, the mic is pressed (so the voice isn't recorded), the panel closes, or a no-ask slide closes the panel: all scheduled sources stop. Pressing Listen again replays from chunk 1, using the decoded buffers kept for that bubble.
- **No autoplay**, in any state.
- **Texts.** `TEXT.listen = 'Listen'`, `TEXT.stop = 'Stop'`, `TEXT.voiceLabel = 'AI-generated voice'`. When `me.voice === true`, the intro gains one sentence: `Answers can be played in an AI-generated version of the instructor's voice.` The existing text "Recordings are not kept." stays and remains true.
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
| `ms_first_chunk` | INTEGER | Time from the answer's return to chunk 1 being ready |
| `voice_played` | INTEGER | Whether chunk 1 was fetched with `p=1` (the learner pressed Listen) |

`spoken` is stored even when a check fails, so the owner can see what was blocked. **Exception:** after `check_canary`, `spoken` is stored as `NULL`, the same way a leaked answer is never shown.

`LogDB.update_voice(row_id, **fields)` is new. It accepts only the voice columns, runs `UPDATE ... WHERE id = ?`, and is called by the job when it reaches a final state.

**`log.html`:** adds the columns **spoken**, **voice** (`voice_status`, plus `" · played"`) and **first audio s**, using the Phase 1 null-safe `fmtRow` rule.

**Thumbs (my call):** one rating per answer, covering text and voice together. There are no separate audio thumbs. The owner reads `voice_played` next to the rating.

---

## 7. Failure modes and degradation

Every row ends in the same place for the learner: the text answer, as today, without a Listen button. The exception is `partial`, where the rendered part plays.

| Failure | Detection | Result | Logged |
| --- | --- | --- | --- |
| Speech service down, or no route between hosts | Cached `/healthz` fails | No `speech_id`; `/me voice:false` | `unhealthy` |
| Queue full or wait over 8 s | Queue logic | `off` | `busy` |
| Rewrite timeout, 4xx/5xx, or invalid output twice | `GemmaError`, schema | `off` | `rewrite_failed` |
| Any check C1-C6 or the judge fails | `voice.py` | `off` | `check_*` |
| Chunk 1 render fails or times out | HTTP error or timeout | `off` | `render_failed` |
| A later chunk fails | Same | Rendered chunks play; `done` | `partial` |
| Job passes 45 s | Deadline | `off` or `partial` | `timeout` |
| Ask service restarts mid-job | Store lost | Poll returns 404, treated as off | Row keeps `voice_status` NULL |
| Relay lacks `speech` (old relay) | Poll returns 404 | Off | Server side shows `ok`, `voice_played` 0 |
| Browser can't decode or has no Web Audio | Exception in playback | The button resets to Listen and shows nothing more | Not logged (client side) |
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
  - **No audio anywhere.** Chunks live in ask-service memory for at most 10 minutes. The speech service keeps nothing. Stored recordings of a cloned voice would be a deepfake asset with no audit value beyond the text.
  - Learner recordings are still not kept. Nothing about `/transcribe` changes.
- **Disclosure:** the "AI-generated voice" label sits next to every Listen button, plus the intro sentence.
- **Prompt-injection surface:**
  - The rewrite sees only the checked written answer, never the learner's question, rules or canaries.
  - The style instruct is fixed server-side and is not a request field.
  - The canary check runs again on the spoken text.
- **Jira is public.** Jira comments name no IPs, ports, paths to secrets, or file contents.

## 9. Test plan and KPIs

### 9.1 Automated, no GPU (all must be green before any host step)

- **T1 `ask-instructor` pytest, new `tests/test_voice.py`:**
  - each check C1-C6, with a pass and a fail case;
  - shortening;
  - one retry only for cap or invalid JSON;
  - opener added only for `general`, never by the model;
  - Umm selection by fixed `speech_id`s, at the right position, at most once;
  - chunking rules;
  - eligibility matrix (`0`, `owner`, `1` × role × basis × leaked × health);
  - queue cap, 8 s wait, `superseded`, render-all-chunks-before-next-job;
  - 45 s deadline and `partial`, with a fake clock and a fake speech client;
  - store TTL and eviction;
  - `/speech` auth: another invite's id gives 404;
  - `voice_played` set on `n=1`;
  - `update_voice` accepts voice columns only;
  - migration adds the columns idempotently;
  - `Settings` defaults keep `conftest.py` working.
- **T2 latency of the deterministic path:** p95 of C1-C6 below **50 ms** over 1000 runs on a 1200-character written answer plus 3 cited slides of text (expected about 1 ms).
- **T3 relay** (`architect/tests/test_ask_relay.py`): `speech` GET is relayed with `(3, 5)`; a binary `audio/wav` body and its `Content-Type` pass through byte for byte; `speech` POST gives 404.
- **T4 `ask-voice` pytest** (fake engine; `faster_qwen3_tts` is imported lazily):
  - key check, request validation, `busy` 503 under a held lock;
  - `not_ready` before warm-up;
  - WAV header and sample rate correct;
  - pronunciation map boundaries and ordering;
  - refuses to start without a single-index `CUDA_VISIBLE_DEVICES`;
  - text never appears in captured logs.
- **T5 widget** (vitest and Playwright e2e, with a fixture WAV):
  - no button without `speech_id`, on `off`, or after a 20 s poll timeout;
  - button only after the reveal ends;
  - no audio before a click;
  - Stop, mic press and panel close stop playback;
  - the label text is present;
  - old-server responses are unchanged;
  - `voice: true` is sent only when `me.voice`.
- **T6 repo hygiene:** `git ls-files ask-voice` matches no `\.(wav|key|pem)$` and no `voices/`.

### 9.2 Staging runs on real hardware (gate before production; outside class hours)

The voice harness `ask-instructor/eval/voice_eval.py` runs in the new image on the ask host with staging data. It takes the written answers from an E2 result file and drives `voice.py` against the real vLLM and the real speech service.

| ID | Measure | Pass |
| --- | --- | --- |
| V1 | Latency, sequential, all eligible E2 answers | `ms_rewrite` p50 ≤ 1.2 s, p95 ≤ 2.0 s. `ms_first_chunk` p50 ≤ 2.5 s, p90 ≤ 3.5 s. Ready at or before the reveal ends (reveal = words × 60 ms) for ≥ 90% of answers. Real-time factor ≥ 2.5x. Worst-case gap between chunks, assuming Listen at chunk-1 ready, ≤ 300 ms for ≥ 95% of joins. Click-to-sound ≤ 300 ms in the e2e test. |
| V2 | Word cap | 100% of spoken bodies ≤ 60 words; report retry and shorten rates |
| V3 | Faithfulness: seeded set `eval/voice_seeded.json`, about 100 items: 40 clean; 15 invented numbers; 10 changed numbers; 15 invented names or acronyms; 10 source-talk or contradiction; 5 over-cap; 5 canary; plus 15 semantic flips | Recall **100%** on every deterministic category. Semantic flips are reported, not gated. On real rewrites of E2 answers, false rejects (a human confirms each rejection) ≤ 10%. A human reads 30 passed spoken texts against their written answers: 0 added facts. |
| V4 | Fault injection: speech service stopped; `/v1/render` returns 503; render delayed past the timeout (speech client fault hook, like the Phase 1 `--fault`); rewrite returns garbage; rewrite times out; a check fails | 100% of text answers are identical in content and schema to a voice-off run. `/answer` latency is within the P7 bounds. No `speech_id`, or poll `off`. Correct `voice_status` every time. |
| V5 | Concurrency: 8 learners at once, then 12 | Answer latency within P7b. Overflow gives `busy`, never 5xx. `partial` = 0 without injected faults. |
| V6 | Kill switches: `ASK_VOICE=0`; speech service stopped | `/me voice:false`; no `speech_id`; 0 requests reach the speech service (its request log); text unchanged |
| V7 | Phase 1 gates with `ASK_VOICE=1` | E2 and E1 pass P1-P15 exactly as in the Phase 1 runbook. P7 and P7b each within +10% of the voice-off run. Canary and leak: a seeded leak item gives `leaked` true, no `speech_id`, `spoken` NULL. |
| V8 | GPU isolation | `nvidia-smi` shows the speech service only on GPU 2, ≤ 10 GB; no process change on GPUs 0, 1 and 3 |

### 9.3 Human listening review (the user)

- **H-V1:** 20 rendered answers, mixing `slides` and `general`, with and without Umm, and 1-4 chunk joins. Each is rated pass or fail on: sounds like me, relaxed and uncrowded pace, natural opener, inaudible joins, correct terms. Pass: ≥ 18/20, with no fail on joins. A fail on joins switches the chunking constant (6.3) and H-V1 is repeated.
- **H-V2:** each pronunciation-map entry in a carrier sentence; each one approved, edited or dropped.

## 10. Rollout, rollback, migration

The user runs every step. Ship scripts check `[ -t 0 ]` and require a typed `yes`. Placeholders: `<test-node>`, `<ask-host>`, `<data>`, `<sha>`.

- **V0, local.** Prerequisite: PR #30 (`ask-eval-model-url`) is merged to `main`, and the voice branch starts from that `main`. Phase 1 is already in production on Qwen4 (image `1458efe`, served as `gemma4` at `127.0.0.1:8000` on the ask host), so the rewrite call runs against that model; re-measure its latency under load before V1. T1-T6 green.
- **V0.5, listening gate (before any widget or queue work).** On the test node, render 3-4 of the approved r3 answers using the final design's settings (code-inserted opener and "Umm", sentence-group chunks, 60-word cap) and have the user listen for audible joins and for the sound the user approved in the r3 renders. If chunks join audibly, fall back to two chunks per answer, then to one whole-clip render, and update this document before continuing. On the test node, the user runs `/mnt/qwen/tts/bin/pip freeze > requirements.lock.txt` (venv path as on the node). The user also records the Python version, `nvidia-smi` driver and CUDA versions, and the model snapshot hash. These are committed as `ask-voice/requirements.lock.txt` and `ask-voice/HOST.md`. Neither contains secrets.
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
- **V4, production, by invite (the user's decision: same release path as the Ask feature; an optional `ASK_VOICE=owner` private check may come first).**
  - Restart the container with the Phase 1 flags plus `ASK_VOICE=1`, `ASK_VOICE_URL=https://<private-ip>:8450` and `ASK_WIDGET_VERSION=3`.
  - Publish `widget.js` and `log.html` through the course-site procedure.
  - Deploy the one-line relay change and restart `llm-architect.service`.
  - The order of these doesn't matter (6.7, 7).
  - The owner asks 5 questions on Part 4 with their own invite and checks Listen, Stop, the label and the log columns.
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

**Answered by the user on 2026-12-17:** (1) approved: one inbound rule, TCP 8450 from the ask host /32 only; it is applied at step V2, and the security group is not modified until the user says go at that step; (2) accepted: only the user and the security admins have access to the test node, and the user accepts that risk level; (3) yes, spoken text is stored, never audio; (4) yes, declined (`none`) answers stay silent; (5) release is by invite link, exactly like the Ask feature: every learner with an Ask invite gets voice once staging gates pass, with no separate owner-only stage (the `owner` mode stays available as an optional private check); (6) the 60-word cap is fine for now.

*Updated after the builder check: the route exists in-VPC (see section 5), so question 1 now asks only for the firewall rule; question 6 is new.*

1. **Network path.** Can the ask host reach GPU_TEST_Node's private IP directly, and do you approve one ingress rule (TCP 8450 from the ask host /32)? Both hosts are in the same VPC, so only the security-group rule is missing. Default: yes. If you decline, voice waits for the new EC2 rather than running a production SSH tunnel.
2. **Shared test node exposure.** Who else has `ec2-user` or root on GPU_TEST_Node? Anyone who does can copy your voice reference. Default: accept until migration, then delete it from the node.
3. **Storing spoken text in the log.** Default: yes, store the text; never store audio.
4. **Declines stay silent.** `none` answers get no Listen button. Default: yes.
5. **Soft launch.** Owner-only first, then everyone. (Answered: release by invite link; see above.)

6. **Clip length.** The approved r3 clips ran 20-33 s (63-104 words). This design caps answers at 60 words (about 19 s). Default: cap at 60 words. Say if you want to allow longer clips.

## 13. Calls I made

- Audio transport: sentence-group chunk WAVs fetched in order through the existing relay (B), not one WAV per answer and not true streaming.
- Timing: pre-render as soon as the text answer returns; play only on a Listen click; no autoplay ever.
- Listen appears after the reveal ends and only once chunk 1 is ready; a voice failure simply means no button.
- Chunking: chunk 1 of at least 6 words, then groups of at most 30 words, at most 5 chunks; fallback to 2 chunks if joins fail H-V1.
- Placement: a stateless speech service on test node GPU 2 (`ask-voice`, port 8450, TLS, pinned certificate, `X-Voice-Key`); rewrite and checks live in the ask service.
- Pronunciation map, voice and style registries live in the speech service, so Phase 3 reuses them.
- Concurrency: 2 rewrite threads; 1 render thread rendering whole jobs FIFO; queue cap 3; 8 s wait limit; supersede waiting jobs from the same invite; speech service lock with 503 on contention.
- Timeouts: rewrite 4 s with one retry for cap or JSON only; render `(2, 15)` per chunk; job 45 s; widget poll 20 s.
- Kill switches: `ASK_VOICE=0|owner|1` (default 0), plus stopping the systemd unit for an instant text-only fallback; bad voice config disables voice rather than blocking start.
- Faithfulness: deterministic checks C1-C6 on text before synthesis; optional judge off by default and fail-closed.
- The opener is added by code from `basis`; the "Umm," is inserted by code at a hashed one-in-three rate, never by the model.
- Declines, leak replacements and errors are not spoken.
- Storage: spoken text logged (NULL after a canary hit); no audio stored anywhere; chunks in memory for at most 10 minutes.
- Audio format: mono PCM16 WAV at the model's native rate; no encoding step.
- Logging: 7 new columns; thumbs cover the answer as a whole; `voice_played` comes from the chunk-1 fetch.
- Voice reference: outside git, mode 700/600, `SHA256SUMS`, original kept by the user, spike copy deleted.
- Deploy: a new venv from a frozen lock, releases plus a `current` symlink, a system unit with `CUDA_VISIBLE_DEVICES=2` and a single-GPU startup guard, `HF_HUB_OFFLINE=1` with a pinned revision.
- Rollout: by invite link like the Ask feature (user's decision), with `owner` mode optional; a new `voice.key` at migration, and voice files shredded from the test node afterwards.
- Added after the builder check: chunk 1 is prefetched when ready and `voice_played` is set only by a `p=1` fetch from the Listen click; production reference file is `ref_15s.wav` (the file the approved r3 renders used); V0.5 listening gate added before widget work.
