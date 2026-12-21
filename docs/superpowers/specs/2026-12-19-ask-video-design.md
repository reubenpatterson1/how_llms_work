# Ask the instructor, Phase 3: animated talking head

Date: 2026-12-19. Worktree `ask-video`, branch `ask-video-design`. Status: design, revision 2. Revision 1 was amended the same day after the builder check (section 18). Revision 2 (2026-12-20) records the B0 outcome (section 7.1): **SoulX-FlashHead Lite is the production model, `VIDEO_SLOTS=3`, no fallback model**. The pre-B0 pieces and the B0 tooling are built (branch `ask-video-w0`); the heavy build is planned in `docs/superpowers/plans/2026-12-20-ask-video-build.md`; nothing is deployed. The branch is stacked on `ask-voice-lock` (section 14).

**Revision 2 markers.** Every passage changed for the B0 outcome carries *(rev 2: reason)*. Unmarked text is revision 1.

Builds on `2026-12-17-ask-voice-design.md` ("the Phase 2 design") and its rulings R1-R40 (`docs/superpowers/plans/2026-12-17-ask-voice.md`). Labels:

- **Owner decision**: decided by the owner; not open here.
- **My call**: proposed by the spec author, with a reason. The owner can overturn any of them.
- **Claim**: a number from a paper, README or vendor that nobody has measured on our hardware.
- Everything else is a fact checked against the code in this worktree, or a requirement that follows from those facts.

---

## 1. Intent and why

Today a learner asks a question and gets a checked text answer right away. With voice on, the same answer can also be played as a short spoken rewrite in the instructor's cloned voice. **Owner decision:** that same audio should now come with an animated talking head of the instructor, made from his own photo, so the widget feels like the instructor-led class. The flow changes as little as possible. The text answer still appears immediately, and the video follows. Starting the audio a little later is acceptable if that makes the wait feel shorter.

The video is a layer on top of the voice, just as the voice is a layer on top of the text. It never changes what is said and never delays the text. When it fails, the learner gets exactly what Phase 2 gives today.

## 2. Goals

- **G1.** For every answer that gets Phase 2 audio, a talking-head video plays that **same audio**, lip-synced, inline above the answer text.
- **G2.** Low perceived wait. A muted idle "listening" loop of the face plays while the text types. The talking face starts about 4-5 s after the answer returns (an estimate; F1 measures it). Audio start waits for the video, up to a deadline. After that, the answer plays audio-only as it does today.
- **G3.** The text path keeps its current latency and behaviour. The Phase 2 audio path stays intact as the fallback.
- **G4.** The video worker is a separate, stateless, private service on its own L40S-class instance.
- **G5.** Every face carries the label "AI-generated video of the instructor".
- **G6.** Kill switch: `ASK_VIDEO=0`, or a stopped worker, gives Phase 2 behaviour with no other change.
- **G7.** The owner log shows the video outcome, the time to the first video, the number of chunks, any fallback reason and how the video was played.

## 3. Non-goals

- Video for answers without Phase 2 audio (declines, leaks, errors, voice off).
- Changing what is spoken, the rewrite, the checks C1-C6, invites, limits or the Part 1-3 widgets.
- Storing video anywhere. Chunks live in ask-service memory for at most 10 minutes.
- The LTX-2.x pipeline and the face LoRA. **Owner decision:** these models take their identity from the photo, and the accepted offline renders also used only `~/training-videos/me.jpg`. The LoRA file was never found.
- The "video arrives later" approach 2. It was named as the fallback if B0 failed, and is not designed here. *(rev 2: B0 passed, so approach 2 is not needed for v1.)*
- Licence clearance. **Owner decision:** deferred for the proof of concept (section 15).
- **FlashHead Pro, with or without its lossy accelerator (`FLASHHEAD_LOSSY_ACCEL=1`), in v1.** *(rev 2: B0 outcome.)* The owner's blind review rated Pro and Pro-accelerator above the reference (teeth 4 vs 2, expression 3 vs 2), but Pro failed the first-frame gate (and, without the accelerator, the speed gate at 0.56-0.58x, running out of memory at 3 streams). It is a possible later quality upgrade. The worker keeps a model-adapter seam (`VIDEO_MODEL`, section 8.1) so a later model can be added and selected by configuration; any such swap needs its own B0-style gate and owner decision.
- Ditto (TensorRT or PyTorch). *(rev 2: B0 outcome; it was the planned primary.)*

## 4. Anti-goals

- A video that says anything the voice did not. The video's audio track is the gated PCM itself, and the worker accepts nothing else.
- Video as a way around the deterministic spoken checks. The worker has no endpoint that takes text or audio.
- The instructor's likeness used outside the course. No face asset is published as a static file, put in git or stored after use.
- A design that makes the text path wait on video.
- New sound without a click. Sound starts only on Listen, or with the existing opt-in "Play answers automatically" setting.
- Claude changing security groups, `systemctl` on shared hosts or production. The owner runs those steps.

## 5. Constraints

**Phase 2 as built:**

- The speech service is stateless. `/v1/stream` sends framed PCM only to the ask service. The **checked** audio exists only in the ask service's in-memory `JobStore`: s16le, 24 kHz, at most 60 s, TTL 600 s (`ask_service/voice.py`).
- One render thread serialises speech jobs, so a burst of 3 questions starts its speech renders about 6-7 s apart.
- `config.from_env` turns an invalid `ASK_VOICE` into "off" with a warning. It does not raise, despite what the Phase 2 design says. `ASK_VIDEO` follows the code.
- The ask service runs one gunicorn worker with 8 threads, behind a pinned self-signed certificate on 8443.
- The relay (`architect/ask_relay.py`) relays only `ALLOWED` single-segment names. It is fully buffered, passes back only `Content-Type`, and uses a `(3, 5)` timeout for non-answer routes.
- Widget v4 (`ASK_WIDGET_VERSION=4`) reveals text at 60 ms per word. It polls `/speech` every 500 ms and plays PCM through Web Audio. Listen appears after the reveal once audio is ready. R40: the mic handler sets `navigator.audioSession.type = 'play-and-record'` before `getUserMedia`, and the player sets `'playback'` again on the next play. The panel is 360-520 px wide.

**Owner decisions:** the class ceiling is 7 learners, with about 1 question per learner every 5 minutes or more and bursts of 1-3 simultaneous renders. A new L40S-class EC2 runs the worker, because the dev node has no free GPU. Placement is variant A: an inline face of about 320 px above the answer text, with Listen/Stop still controlling playback.

**Verified vs claimed** (from the coordinator's research; sources as cited, not re-checked here):

| Item | Status |
| --- | --- |
| Ditto: online 0.9x real time, first frame 385 ms, A100 with TensorRT (arXiv 2411.19509, Table 6) | Verified in the paper |
| Ditto: streaming built in (`stream_pipeline_online.py`, 0.4 s audio units) | Verified in the repo |
| Ditto: shipped TensorRT engines target Ampere; on Ada they are slower, so rebuild with `scripts/cvt_onnx_to_trt.py` (issue #67) | Verified (issue) |
| Ditto: weak teeth and emotion (#55, #89); several copies on one GPU untested, about 2.3 GB each (#62) | Verified (issues) |
| Ditto licence: code Apache-2.0, but the landmark203 and HuBERT weight licences are disputed (#97, #98) | Verified (issues) |
| SoulX-FlashHead Lite 96 FPS / 3 streams on a 4090; Pro 10.8 FPS on an H20 | Claim (authors) |
| MuseTalk 30+ FPS on a V100 (April 2025) | Claim, stale |
| NVIDIA Maxine LipSync NIM 53 FPS at 720p on an L40S | Claim, commercial |
| LTX-2.3/2.5: about 4.3 s per video second on an L40S (RunPod ComfyUI), about 10.8 s on an RTX 5090; none of it a2v on an L40S | Claim |
| LTX a2v on our Macs: 27-44 s per video second (`module4-ronin/NOTES.md`) | Measured |
| **Any talking-head model on an L40S** | **No measurement exists.** B0 makes the first. |
| *(rev 2)* FlashHead Lite on one L40S (g6e.xlarge), 3 concurrent processes: 1.55x real time per stream, first frame ≤ 946 ms, start buffer 1000 ms (section 7.1) | **Measured at B0**, reproduced in a re-run |

## 6. Approaches considered

| | (1) Real-time streamed talking head (**owner's pick**) | (2) LTX two-stage, video arrives later | (3) Both |
| --- | --- | --- | --- |
| Time from answer to talking face | about 4-5 s (estimate) | about 1-3 min ("Watch" button); LTX estimated at 110-270 s per 25 s clip on one L40S | 4-5 s, then a better version later |
| Fits "deviate little" | Yes: same panel, same Listen | No: a second, delayed interaction | No: two videos per answer |
| Quality | Photo-driven, with weak teeth and emotion (verified issues) | Highest: the owner accepted the LTX look | Both |
| GPU per answer | about clip length × 1/speed | 2-5 min of a whole L40S | Sum of both |
| Risk | No L40S numbers; TensorRT on Ada | Throughput: 7 learners would queue for minutes | Double the build |

**Owner decision:** approach 1. Approach 3 is rejected.

- ~~Ditto (`antgroup/ditto-talkinghead`) as the primary model and SoulX-FlashHead Lite as the fallback, if B0 passes. If B0 fails for both, approach 2 is the fallback and gets its own design.~~ *(rev 2: superseded by the owner on 2026-12-20.)*
- **Owner decision (2026-12-20):** SoulX-FlashHead **Lite** is the production model, with **no fallback model**. If the worker fails, the learner gets the Phase 2 audio answer (section 9). Reason (owner): Lite is the only candidate that passed the first-frame gate, and it beat Ditto on look.

**Transport.** **My call:** poll-based fMP4 chunks through the existing relay, mirroring `/speech`. Playback uses Media Source Extensions (MSE), or `ManagedMediaSource` (MMS) on iOS 17.1+ with `disableRemotePlayback = true`. WebRTC is rejected: it needs TURN/ICE and a media server for a one-way stream that a buffered Flask relay already carries.

**HLS fallback is not built.** **My call** (this deviates from the brief, which named a growing HLS EVENT playlist as the fallback). Native HLS playback fetches the playlist and segments itself and cannot send the `X-Ask-Invite` header. Supporting it would mean putting capability tokens in URLs through the relay, which adds a new authentication surface. The only browsers it would serve are iPhones below iOS 17.1, devices that cannot upgrade. Those get the Phase 2 audio answer, which is the designed fallback anyway.

**Delaying the text.** **My call:** not done. A delayed reveal costs every learner reading time, while the idle loop already shows that the instructor is "there". Revisit only if F9 shows the post-reveal wait feels long.

## 7. Gate B0: benchmark on the new instance (before the model- and player-specific build)

The owner runs B0 on the new instance. Claude prepares the scripts only, in `ask-video/tools/bench/`, built by `code-executor` from a separate brief.

**What may be built before B0 passes.** **My call:** only two kinds of work:

- (a) the B0 benchmark scripts;
- (b) the model-independent pieces: the relay route (`video` in `ALLOWED`), the `ASK_VIDEO`/`ASK_VIDEO_URL` settings, the five log columns with `update_video`, and the `log.html` change.

Everything model- or player-specific waits until the owner accepts B0:

- the video worker service;
- the ask-service video module and the `/video-pcm` pull;
- the MSE player and the widget v5 state machine;
- the mux code;
- the tests for those parts.

Reason: the pieces in (b) are small, identical whichever model wins, and also needed by the approach 2 fallback. The heavy build depends on B0's results (`VIDEO_SLOTS`, the frame rate, the crop, the encoder cost, and whether approach 1 survives at all). If B0 fails, nothing heavy has been written, so nothing is thrown away. The pre-B0 pieces stay unmerged on their build branch, for approach 2 to reuse or for the owner to drop.

**Inputs:**

- `~/training-videos/me.jpg`, plus its existing square crops `ab-kit/characters/reuben/still_512.png` and `still_640.png` (crop 760x760 at 372,70).
- Three cached Phase 2 TTS WAVs of 15, 30 and 45 s. A feeder replays each WAV at the measured TTS pace (3.2x real time) in 0.4 s units, to model streaming.

**Runs:**

1. Ditto, with TensorRT engines rebuilt for sm_89 and with the PyTorch path; offline and online; 1, 2 and 3 concurrent processes.
2. FlashHead Lite and Pro, the same tests.
3. Optional: MuseTalk 1.5 over a 20 s neutral clip.
4. Optional: LTX-2.5 a2v, distilled, fp8-cast, 768x448, for a 25 s clip and a 2 s chunk. This calibrates the approach 2 fallback.
5. A blind side-by-side against the accepted Mac LTX render (the 8-step pilot from `me.jpg` that the owner judged "Looks good!", `ab-kit/results/reuben_photo/`). The tool shuffles the pairs and writes the key to a separate file, which the owner opens after rating.

**Measured per run:**

- speed ratio *s* (media seconds per wall second, per stream);
- first-frame delay (first audio unit in → first frame out);
- the start buffer needed for underrun-free playback of the 45 s clip with 1 s fragments;
- peak VRAM per process, CPU %, GPU utilisation;
- the encoder cost of the real muxer (section 8.3);
- cold start (instance start → all slots warm).

**Pass** (all of these):

- s ≥ 1.0 per stream with 3 concurrent streams;
- first frame ≤ 1 s;
- start buffer ≤ 2 s (runtime start buffer since 2026-12-21: 3 s, see the start rule);
- the owner accepts the look (teeth, expression, head motion).

The model that passes with the best look wins, ~~Ditto first~~ *(rev 2: the owner chose Lite, section 7.1)*. The measured stream count sets `VIDEO_SLOTS`. If only 2 streams pass, B0 has failed as written. The owner may still accept 2 streams, in which case a third simultaneous learner gets audio-only (open question 4). B0 also fixes the source crop (512 by default) and freezes the environment into `ask-video/requirements.lock.txt` and `HOST.md`, as Phase 2 did.

### 7.1 B0 outcome (2026-12-20) *(rev 2: new subsection)*

Run by the owner on one L40S (g6e.xlarge, us-west-2, same subnet as the ask host), online mode, paced feeder, clips of 15, 30 and 45 s. Numbers are the evaluator's per-concurrency minimum speed and maximum first frame:

| Model | c1 speed / first frame | c2 | c3 | Start buffer (45 s clip) | Slots |
| --- | --- | --- | --- | --- | --- |
| **FlashHead Lite** | 3.25x / 500 ms | 2.29x / 743 ms | 1.55x / 946 ms | 1000 ms | **3, PASS** |
| FlashHead Lite, re-run folder | 3.24x / 499 ms | 2.11x / 729 ms | 1.54x / 947 ms | 1000 ms | 3, PASS |
| Ditto TensorRT | 2.09x / 333 ms | 1.20x / 400 ms | 0.82x (fail) | 8000 ms at c3 (fail) | 2 |
| FlashHead Pro, no accelerator | 0.56-0.58x (offline) | | out of memory (about 16 GiB per process) | | 0 |
| Ditto PyTorch | never ran successfully | | | | 0 |

Blind review (owner, against the accepted LTX reference; teeth / expression / head motion, candidate vs reference, 1-5): Pro 4/3/3 vs 2/2/4 (picked); Pro-accelerator 4/3/2 vs 2/2/3 (picked); **Lite 2/2/2 vs 4/4/4** (reference picked); Ditto TensorRT 1/2/1 vs 4/3/4 (reference picked). The owner accepted Lite's look ("look-ok").

**Owner decision:** FlashHead Lite, `VIDEO_SLOTS=3`, no fallback model. Pro is recorded under section 3 as a possible later upgrade.

**Consequences for this design:**

- The frame rate is FlashHead's `tgt_fps` (read from its inference parameters at load), recorded in `HOST.md`. The source is the 512 crop (`still_512.png`), as at B0.
- The worker runs in FlashHead's own Python environment (Python 3.10, torch 2.7.1 cu128, `flash_attn==2.8.0.post2`, with the B0 pins `numpy==1.26.4`, `mediapipe==0.10.15`, `opencv-python==4.11.0.86` and `xfuser==0.4.5`). B0's frozen `requirements-flashhead.lock.txt` becomes `ask-video/requirements.lock.txt`.
- FlashHead generates video in fixed audio slices and needs no clip length up front, so it streams as the PCM arrives (this answers plan ruling R47). B0's first-frame figure excludes the once-per-job `get_base_data` call; the worker runs it while waiting for the first PCM, and F1 measures the real total.
- B0's speed figures exclude the encoder. On a 4-vCPU g6e.xlarge, the CPU headroom for 3 encoders is checked at F4 (section 12).
- **Not yet measured:** cold start (boot to all slots warm). It is the input to gate G-CS (section 12), which informs the always-on vs on-demand decision. No number is assumed.

## 8. Design

### 8.1 Components

1. **Video worker `ask-video`** (new top-level folder; package `video_service`; port **8460**; TLS with a self-signed certificate pinned by the ask service; header `X-Video-Key`). **My call:** it mirrors the speech service. It knows nothing about Ask. It owns the identity registry: `IDENTITY_DIR/<name>/source.png`, `idle.mp4` and `SHA256SUMS`, with the single identity `reuben`.
   - A small HTTP front (gunicorn, 1 worker) feeds `VIDEO_SLOTS` render processes (`multiprocessing`, spawn).
   - Each render process holds one loaded, warmed model pipeline and runs one job at a time. **My call:** separate processes, because B0 measured exactly this layout (3 FlashHead Lite processes on one GPU), and a model pipeline is not known to be safe to share between threads. *(rev 2: the reason named Ditto's TensorRT contexts.)*
   - **Model-adapter seam** *(rev 2: new)*. The render process drives the model only through a small adapter interface (load, warm, begin a job, render one audio slice). `VIDEO_MODEL` selects the adapter; v1 accepts only `flashhead-lite`. A later model (for example FlashHead Pro) is added as a new adapter entry and selected by configuration, after its own gate.
   - Each render process also owns the job's encoder, so only encoded fragments cross back to the front. *(rev 2: builder detail; raw frames at 25 fps would be about 20 MB/s per stream between processes.)*
2. **Ask service** (`ask_service/video.py`, new): eligibility, the video job store, the stream reader and the internal PCM route.
3. **Relay:** `ALLOWED["video"] = "GET"`. That is the only change.
4. **Widget** (`ASK_WIDGET_VERSION=5`): the face element, the idle loop, the MSE player and the state machine.

### 8.2 Data flow

```
Browser          Relay        Ask service (ask host)                 Video worker (new L40S)
 POST answer {voice,video} -> answer as today; speech job queued; video job planned
 <- {answer, speech_id, video:true}   (text reveal starts; muted idle loop plays)
                                speech render starts -> POST /v1/stream {speech_id, identity} ->
                                                         admission (slot, FIFO, 2 s wait)
                                <- GET /video-pcm?id=&from=k (every 200 ms, X-Video-Key) --
                                                         model -> frames + same PCM -> one encoder
                                <- framed: init segment, then one 1 s fMP4 fragment per frame ----
 poll GET video?id= (500 ms); GET video?id=&from=k&to=n -> chunks from memory
 video "ready" (start buffer held) + Listen or auto-start -> talking face plays its own audio track
```

The video job starts when its speech job **starts rendering**, so the worker is ready while the first PCM arrives. A speech job that ends without audio (a check failure, `busy`, `superseded`) ends the video job as `no_voice`.

**PCM pull, not push.** **My call:** the worker fetches audio from the ask service by `speech_id`. `/video-pcm` serves only jobs that have an active video stream. So even with the key, the worker can only animate audio that already passed C1-C6, and only for a job the ask service started. Pushing audio would turn the worker into a "make the face say anything" API for whoever holds the key. A pull is also the only way to stream audio in while chunks stream out over plain HTTP. The cost is one extra security-group rule (section 12).

**Timeline estimate** (at s = 1.0; none of it measured yet):

| Step | Time after the answer returns |
| --- | --- |
| Rewrite (measured) | 0.8 s |
| First PCM (measured) | 1.3 s |
| Worker pull (≤ 200 ms) plus first frame (≤ 1 s, B0) | about 2.5 s |
| First 1 s fragment complete | about 3.5 s |
| Start buffer held (2 s at staging; 3 s after 2026-12-21) | **about 4.5 s** (about 3.9 s at s = 1.5), the figure for the 2 s buffer |

**Fragment length.** **My call:** 1 s fragments, refining the brief's "about 2 s". With 2 s fragments at s ≈ 1, the first playable media arrives about 1 s later, and a 3 s start buffer then covers no poll jitter at all.

### 8.3 Video worker API

- **`GET /healthz`** (no key):
  - `200 ok` once every slot has warmed for the first time, and afterwards while at least one slot is warm (section 9: fewer slots until a restarted one is warm) *(rev 2: pre-flight fix, plan ruling R52)*;
  - `503 {"error":"not_ready"}` before the first full warm-up, or when no slot is warm;
  - `503 {"error":"stuck"}` when any slot has been held for more than 120 s.
- **`POST /v1/stream`**:
  - Header `X-Video-Key`, compared with `hmac.compare_digest`. JSON with exactly the keys `{"speech_id": 32 lowercase hex, "identity": registered name}`; body ≤ 1024 bytes.
  - Error order: 401 → 400 → 503 `not_ready` → 503 `busy` → 500 `failed`.
  - `busy` means no slot became free within 2 s. Waiters are served FIFO, with at most `VIDEO_SLOTS` waiting.
  - Once it has a slot, the worker polls `GET <ASK_PCM_URL>?id=<speech_id>&from=<k>` every 200 ms. It resamples a copy to the model's input rate for features. It pipes the rendered frames **and the original PCM** into one encoder process for the whole job. A `404` from the ask service, or no new samples for 10 s, gives `failed`, or a stream without its end marker if the stream has already started.
  - Encoding: H.264 Main 3.1, 512x512 (the B0 crop), at the model's native frame rate (FlashHead's `tgt_fps`, recorded in `HOST.md`) *(rev 2: was "25 fps for Ditto; B0 confirms")*, maximum about 700 kbps. Audio is AAC-LC, 48 kHz mono, 64 kbps.
  - Each 1 s fragment starts with an IDR frame, and each fragment boundary is a keyframe. The output is fragmented MP4 (empty moov, base moof).
  - **My call:** one continuous encoder per job. Video frame *k* and the audio samples are timestamped on the same timeline (frame *k* sits at *k*/fps of audio), so lip-sync cannot drift, and AAC has no priming gaps between fragments.
  - Headers are sent only once the init segment and the first fragment exist, so a failure before any media is a plain JSON 500. Headers: `200 application/octet-stream`, `X-Video-Format: fmp4_framed`, `X-Chunk-Ms: 1000`, `X-Video-Mime: video/mp4; codecs="avc1.4D401F, mp4a.40.2"`.
  - Body framing is the Phase 2 framing: a 4-byte little-endian length plus bytes; the first frame is the init segment, then one fragment per frame; a zero length ends the stream; frames are at most 2 MiB. The video length equals the audio length; the last fragment may be shorter.
  - A client disconnect stops the job and frees the slot within one fragment.
- **`GET /v1/idle?identity=<name>`** (key): the identity's idle loop. A muted MP4 with faststart, ≤ 1 MB, played forward then reversed so the seam is invisible.
- **Startup:**
  - refuses to start unless exactly one GPU is visible;
  - `HF_HUB_OFFLINE=1`;
  - the FlashHead code and weights come from `/mnt/video/models`, pinned by commit and hash in `HOST.md` *(rev 2: there are no TensorRT engines with FlashHead)*;
  - it refuses to start if `FLASHHEAD_LOSSY_ACCEL` is set, so production runs the configuration B0 measured *(rev 2: new)*;
  - the render processes warm up on 2 s of silence.
- **Logging:** one line per stream, written at the end: status, media seconds, first-fragment ms, speed, slot, `complete=0|1`. It never logs the id, the audio or the key.

The worker is **stateless**: a job lives only as long as its HTTP response, and nothing is written to disk.

### 8.4 Ask service

**Settings** (with defaults, so `Settings(...)` in the tests keeps working):

- `video: str = "0"`; an invalid `ASK_VIDEO` logs a warning and means off, matching `ASK_VOICE`;
- `video_url: str = ""` (`ASK_VIDEO_URL`, must be `https://`).

Files:

- `<data>/video.key`: ≥ 32 characters, the same secret on both hosts, used both ways;
- `<data>/video/cert.pem`: the worker's certificate.

A missing or invalid video config disables video and logs an error. It never blocks startup.

**Eligibility.** All of these must hold:

- `ASK_VIDEO` is `1`, or `owner` with an owner invite;
- the request has `video: true`;
- a speech job was queued for this answer (`speech_id` issued);
- the worker is healthy (cached `/healthz`, 5 s TTL, 2 s timeout, the `SpeechClient.healthy` pattern);
- the video store has room.

Otherwise the response has no `video` flag, and `video_status` records why.

**Routes:**

- `GET /me` adds `video: true` when video is enabled for the invite, voice is available and the worker is healthy.
- `POST /answer` accepts an optional `video` boolean; anything else gives 400. The response adds `video: true` when a video job is planned. The video uses the answer's `speech_id`.
- `GET /video?id=<speech_id>` (invite must match, as for `/speech`) returns `{"state": "pending"|"ready"|"off", "chunks": n, "chunk_ms": 1000, "mime": str|null, "done": bool}`. `chunks` counts the init segment as chunk 0.
  - `&p=1|2` marks `video_played` (first value wins).
  - `&fb=wait|media_error` records `video_fallback` (first value wins).
- `GET /video?id=&from=k&to=n` (0 ≤ k < n ≤ chunks) returns the concatenated chunks `[k, n)` as `video/mp4`; anything else gives `404 {"error":"gone"}`. **My call:** an explicit `to`, because the relay passes back no headers, so the browser cannot otherwise tell how many chunks a body holds.
- `GET /video?idle=1` returns the idle loop, cached in memory from the worker's `/v1/idle`, only to invites with video enabled; otherwise 404. **My call:** the face is never a public static asset, and the kill switch also removes it.
- `GET /video-pcm?id=&from=k` is internal and is not in the relay's `ALLOWED`. It requires `X-Video-Key`, and `X-Ask-Key` does not grant access. It returns the raw PCM `[k, samples)` with the headers `X-Sample-Rate`, `X-Samples` and `X-Done: 0|1`, and only for a speech job whose video job is streaming. Otherwise 404. Before the first speech frame it returns 200 with an empty body, `X-Samples` and `X-Done`, and no `X-Sample-Rate`; the worker polls again *(rev 2: pre-flight fix, plan ruling R76)*.

**Jobs:**

- A `VideoJob` holds `chunks: list[bytes]`, `mime`, `state`, `done`, `reason`, arrival times and `created`.
- Store: at most 8 jobs, TTL 600 s, at most 8 MiB of chunks per job (past that: `partial`). Memory only.
- `VIDEO_THREADS = 4` stream readers: up to 3 slots plus 1 waiting. If none is free, the job ends `busy`.
- A new answer with video from the same invite cancels that invite's earlier video job (`superseded`), and closing the stream frees the GPU. **My call:** only the latest answer shows video (8.6), so an older render is wasted GPU time.
- Worker client: `stream=True`, timeout `(2, 10)`, certificate pinned with `verify=`. A 503 is retried once after 300 ms.
- **Start rule:** `ready` when the held media is at least `max(3000 ms, ceil(L × (1 − s)) + 1000 ms)`, or the stream has ended with media.
  - *s* is the speed observed since the first fragment, taken as 1 until two fragments have arrived.
  - *L* is the speech job's `audio_ms` once that job is done; before then, `max(audio_ms, body_words × 420 ms)` (V0.5 measured 0.41 s per word).
  - This is the brief's pre-buffer rule, "clip length × (1 − speed ratio)", applied where clip length is known.
- **Deadlines:**
  - `slow_start`: no first fragment 5.0 s after the speech job became start-ready; the stream is closed.
  - `timeout`: 90 s after creation; the chunks held so far are kept.
- **Outcomes:**
  - `ok`: the stream ended with its end marker;
  - `partial`: the stream broke or the size cap was hit after some media;
  - `render_failed`: the stream failed before any media.

### 8.5 Relay

Add `"video": "GET"` with the default `(3, 5)` timeout. Query parameters already pass through. A typical poll body is 1-2 chunks of about 100 KB each; the worst case is a whole clip of about 8 MiB. A test pins that `video-pcm` is not relayed.

### 8.6 Widget

**Request.** `video: true` is sent only when all of these hold:

- `me.video === true`;
- `ManagedMediaSource` or `MediaSource` exists;
- `isTypeSupported` is true for the fixed mime string.

So unsupported browsers never cost GPU time; they get Phase 2 audio.

**Face element.**

- A square of `min(320px, 100%)` at the top of the latest answer's bubble, above the text.
- Two stacked `<video playsinline>` elements: the idle loop (muted, `loop`) and the talking video (MSE/MMS, `disableRemotePlayback = true`). They cross-fade over 150 ms.
- A caption under the face, always shown while the face is on screen: `AI-generated video of the instructor`. A test pins it.
- The Listen/Stop button and its `AI-generated voice` label stay in the thumbs row as today. **My call:** this reads "where the Listen button area is today" as "the video takes the voice UI's slot, moved above the text". It keeps the Phase 2 controls and tests.
- When `prefers-reduced-motion` is set, the idle loop is shown paused at frame 0.
- The "still" used on fallback is that same paused frame, so no extra asset is needed.
- The idle loop is fetched once per page (`/video?idle=1`) into a blob URL. If that fetch fails, video is treated as off for the page.

**Latest answer only.** **My call:** the face and its chunks exist only for the latest answer. Older answers keep Phase 2 audio-only Listen. This keeps one MediaSource, one iOS media unlock and about 2-8 MB of memory.

**States** (per latest answer):

| State | Shown | Entered when | Leaves to |
| --- | --- | --- | --- |
| hidden | Phase 2 UI | no `video` flag, or `me.video` false (kill switch) | none |
| idle | idle loop + caption | `/answer` returns `video: true`, or a play ends, or Stop | preparing, playing, fallback |
| preparing | idle loop; Stop with `aq-dots` | Listen, or auto-start, while the video is not `ready` | playing at `ready`; fallback at the deadline |
| playing | talking video with its own audio | `ready` and Listen or auto-start | idle (end or Stop); fallback (error or partial) |
| fallback | still frame; Phase 2 audio | no video `ready` 5.5 s after the browser saw speech `ready`; `/video` off or gone; or a media error | none for this answer |

The deadline for `ready` is 5.5 s after the browser sees speech `ready`: the server's 5.0 s plus one poll.

**Polling.** Every 500 ms while the latest answer is pending or streaming, mirroring `streamSpeech`:

- a new chunk range is fetched with `from`/`to`;
- a tick's status is applied only after its chunks are held;
- a request times out after 6 s;
- the loop stops on `done` with everything held, on `off`/`gone`, after three failed ticks in a row, after 60 s, or when the panel closes.

**Playing.**

- Chunks are kept in JS memory until playback starts, then appended to the SourceBuffer at the start and as they arrive.
- On the `waiting` event the widget shows `aq-dots`, pauses, and resumes once ≥ 1000 ms more is buffered or the job is done. This is Phase 2's resume rule.
- If the video ends early (`partial`), or a media error happens mid-play, the widget sends `fb=media_error` and continues with **audio only** from the same position: Phase 2's `player.play(entry, ui, how, fromSample)`. The new `fromSample` argument (default 0) is rounded down to 100 ms.
- A replay re-appends the held bytes into a new MediaSource if the browser evicted them.

**Listen/Stop:**

- Listen plays the video if the answer is in idle (ready or preparing). Otherwise it plays audio-only.
- In the click handler, synchronously, before any await:
  - call `player.prime()`, which resumes the AudioContext and sets `audioSession` to `'playback'` (R40), so a later audio fallback can still sound;
  - call `talking.play()` on the attached MediaSource. The `play()` promise stays pending until media is appended; the widget appends nothing until `ready`, which enforces the start buffer inside the gesture. On the deadline, `pause()` rejects the promise, which is swallowed, and the fallback plays audio.
- Stop pauses the video and stops audio. Both return to idle; nothing is sent.
- Mic press, a new question, panel close and a no-ask slide stop playback as in Phase 2. The R40 capture-session switch is unchanged, and the next play sets `'playback'` again.

**Auto-start** (the existing opt-in only; no new setting):

- `primeIfAuto()` also unlocks the talking element inside the gesture: an unmuted `play()` followed by `pause()` on the element with no source.
- At video `ready` (or at the fallback deadline, for audio), the Phase 2 conditions decide: the latest answer, panel open, the mic idle.
- If `play()` is refused with `NotAllowedError`, the Listen button is offered and nothing retries. This is Phase 2's rule for an AudioContext that is not running.
- F9 checks whether the iOS unlock survives attaching an MMS.
- `p=2` is sent on an auto-start; `p=1` on a click.

**Texts:**

- `TEXT.videoLabel = 'AI-generated video of the instructor'`.
- When `me.video` is true, the intro gains `Answers can be played as an AI-generated video of the instructor's face and voice.` in place of the voice sentence.

**Compatibility.** Widget v5 against an old server sees no `video` flag and behaves as v4. An old widget sends no `video`, so no GPU time is spent.

### 8.7 Logging

New columns, through the existing additive migration. A new `LogDB.update_video(row_id, **fields)` accepts only these:

| Column | Type | Content |
| --- | --- | --- |
| `video_status` | TEXT | `off_setting`, `not_requested`, `no_voice`, `unhealthy`, `busy`, `superseded`, `slow_start`, `ok`, `partial`, `render_failed`, `timeout` |
| `ms_first_frame` | INTEGER | From speech job creation to the first fragment held by the ask service |
| `video_chunks` | INTEGER | Media fragments received (the init segment excluded) |
| `video_fallback` | TEXT | Client-reported: `wait`, `media_error`; NULL if none |
| `video_played` | INTEGER | NULL; `1` click; `2` auto-start |

The label is rendered unconditionally with the face, so a non-NULL `video_played` means the label was on screen. **My call:** no separate "label shown" column, because it would always read 1.

**`log.html`** adds:

- **video**: the status, plus `· played`, `· auto` and `· fb:<reason>`;
- **first video s**;

both using the null-safe `fmtRow` rule.

## 9. Failure and fallback

Every row ends in Phase 2 behaviour for the learner: the text, plus audio if the voice succeeded.

| Failure | Detection | Learner sees | Logged |
| --- | --- | --- | --- |
| Worker down, instance stopped, or no route | cached `/healthz` | no face; Phase 2 audio | `unhealthy` |
| All slots busy (2 s wait) or no reader thread | 503 / pool | no face, or the still and then audio | `busy` |
| Slow first chunk | server 5.0 s, client 5.5 s | still, then audio | `slow_start`, `fb=wait` |
| GPU OOM or a render process crash mid-stream | stream without its end marker | video up to the break, then audio from that point | `partial`, `fb=media_error` |
| Render process dies | front supervisor | slot restarted; fewer slots until warm; all down → `not_ready` | worker log |
| Speech job fails | no render start | Phase 2 (no Listen) | `no_voice` |
| Client without MSE or MMS | widget check | Phase 2 audio | `not_requested` |
| Decode or SourceBuffer error | `error` event | audio from the same position | `fb=media_error` |
| Ask service restart | 404 `gone` | still, then audio if any | status NULL |
| Old relay without `video` | 404 | still, then audio | server `ok`, `video_played` NULL |
| Idle loop fetch fails | widget | no face for the page | none |

## 10. Concurrency and queueing

- **My call:** video never shares a GPU with TTS or the answer model. It runs on its own instance.
- `VIDEO_SLOTS` render processes, from B0: **3** *(rev 2: was "default 2, at most 3")*. Peak VRAM per FlashHead Lite process is taken from the B0 results into `HOST.md` *(rev 2: the 2-3 GB figure was Ditto's)*.
- A fourth simultaneous stream waits up to 2 s for a slot and then gets `busy`; the learner gets the Phase 2 audio answer (section 9).
- One FIFO of waiters with at most `VIDEO_SLOTS` entries and a 2 s wait. Admission beyond that is `busy`.
- Load shape: the single speech render thread already staggers video starts by about 6-7 s. At about 1.0x, a 20 s clip holds a slot for about 22 s. A burst of 3 questions therefore needs at most 3 slots, briefly.
- The ask side adds per-stream `/video-pcm` polls (5/s) and browser `/video` polls (2 requests per 500 ms per learner). Every request is short. F8 measures the effect on the 8-thread ask service and on the relay.

## 11. Security, privacy, likeness

- **Id-only input.** The worker takes a `speech_id` and an identity name; it never takes text or audio. It animates only PCM that the ask service serves for a job it started itself, and that PCM is already checked (C1-C6) and rendered by the speech service. The video's audio track *is* that PCM, so the face cannot say anything the voice did not.
- **Private worker.**
  - It binds to its private IP on 8460, with TLS and a pinned certificate (SAN: the private IP).
  - `video.key` is generated by the owner, mode 600 on both hosts, and added to the never-read-by-automation list alongside `voice.key`. It is never logged, never in git or the image, and rotated on instance replacement.
  - The worker pins the ask service's certificate by **SHA-256 fingerprint** (`urllib3` `assert_fingerprint`). **My call:** pinning this way works whichever address the route uses, without reissuing the certificate the relay pins.
- **Consent and likeness.**
  - The owner is the subject. His request of 2026-12-19 is the consent on record, scoped to the invite-only course widget; any other use needs a new owner decision.
  - The photo lives at `/mnt/video/identities/reuben/` (directory 700, files 600, `SHA256SUMS`), outside git. The original stays with the owner.
  - `.gitignore` and a hygiene test refuse `*.png`, `*.jpg`, `*.mp4`, `*.key`, `*.pem` and `identities/` under `ask-video/`.
- **Nothing stored.** Chunks live in ask memory for at most 10 minutes, and the worker writes nothing. No audio or video is logged, and the log keeps only outcomes and timings. The browser holds one answer's video.
- **Disclosure.** The caption is always shown, plus the intro sentence. EU AI Act Article 50(4) (deployers disclosing deep fakes) is noted from a secondary source; it has not been checked against the regulation text.
- **Carried risk.** The Phase 2 accepted risk, "steered-answer abuse", now reaches the instructor's face as well as his voice. Video adds no new content path, but the impact is higher, and a screen recording is easy. So rollout starts in owner mode, with abuse check F7 before any widening.

## 12. Infrastructure: the new instance

**Instance options** (one L40S 48 GB each; us-west-2 on-demand prices **to verify**):

| Type | vCPU / RAM | About $/h | Use |
| --- | --- | --- | --- |
| **g6e.xlarge** | 4 / 32 GiB | 1.86 | **Production host** *(rev 2: B0 ran here and passed; the owner keeps this instance)*. CPU headroom for 3 encoders is checked at F4 |
| g6e.2xlarge | 8 / 64 GiB | 2.24 | Resize target if F4 shows the work is CPU-bound *(rev 2: was the default)* |
| g6e.4xlarge | 16 / 128 GiB | 3.00 | Not needed unless the 2xlarge is also CPU-bound |
| g6e.12xlarge | 4 GPUs | 10.49 | Only for a later consolidated voice + video host |

Always on, a g6e.xlarge costs about $1,360 a month plus EBS; at 10 h × 22 days, about $410 (to verify). *(rev 2: figures were for the 2xlarge.)*

**Schedule.** **Owner decision 17.2:** always on, manual turn-down, no scheduler. ~~**My call:** an idle-stop script.~~ *(rev 2: withdrawn; it contradicted 17.2.)* A stopped instance is simply `unhealthy`, and learners get audio. Whether on-demand operation (the owner starts the instance before a class) is workable depends on gate G-CS below.

**Cold start and gate G-CS** *(rev 2: replaces the TensorRT note)*. Boot plus loading and warming `VIDEO_SLOTS` pipelines. The target stays ≤ 3 min from instance start to `/healthz ok`. **No measurement exists yet.** The owner measures it on the installed service (plan step W3) by reading the worker's `ready` log line, whose `journalctl -o short-monotonic` timestamp is seconds since kernel boot, and adds the console start-to-boot delay. Rule: if boot-to-ready is ≤ 180 s, on-demand operation is workable and the owner may choose it; if not, the instance stays always on while the course runs. Either way the owner decides, and the result is recorded in `HOST.md`.

**Storage** *(rev 2: as built at B0)*.

- Root gp3, 300 GB; `/mnt/video` is a directory on it (weights, models, environments, identities, releases, secrets, TLS). Snapshots are of the root volume. It is not on instance-store NVMe, which is lost on stop.
- AMI: the AWS Deep Learning Base GPU AMI (Ubuntu 22.04); service user `ubuntu`. *(rev 2: the reason named Ditto's toolchain; B0 proved FlashHead's environment on this AMI.)*

**Network** (same VPC and AZ as the ask host, to be confirmed by the owner, open question 1). **The owner applies every rule; Claude never modifies security groups.**

1. Video instance SG: inbound TCP 8460 from the ask host's private IP /32.
2. Ask host SG: inbound TCP 8443 from the video instance's private IP /32 (for `/video-pcm`).
3. Administration through SSM Session Manager, with no inbound 22. If SSM is unavailable, port 22 from the owner's IP /32, revoked after setup.
4. Egress open during setup (pip, model downloads). At runtime the service is offline.

No account ids, IPs or credentials appear in this document or in Jira.

**Differences from the speech host:**

- a dedicated, stoppable instance with a whole GPU, rather than one shared GPU that is always on;
- several render processes;
- a conda environment cloned from the B0 FlashHead environment *(rev 2: was "host-specific TensorRT engines")*;
- a reverse connection to the ask service;
- a new port, a new key and new certificate pinning;
- a photo and an idle loop instead of a voice reference.

## 13. Tests, gates, KPIs

**Automated, no GPU.** **My call:** the tests come in two waves, matching section 7.

- **Pre-B0 wave** (green before B0 at W0):
  - **T0, pre-B0 pytest and vitest.** `ASK_VIDEO` parsing (invalid means off with a warning) and `Settings` defaults. The log-column migration is idempotent, and `update_video` accepts only video columns. The `log.html` **video** and **first video s** cells are null-safe.
  - T2 (relay), below.
- **Post-B0 wave** (green before any host step of the heavy build at W3): T1, T3, T4, T5 and T6 below. T1's migration and `Settings` checks are already covered by T0.

- **T1, ask pytest.** Eligibility matrix (`0`/`owner`/`1` × role × voice outcome × health). Start rule with a fake clock (s < 1 raises the buffer). `slow_start`, `timeout`, `partial`, `superseded` never overwritten. `/video` invite match, `from`/`to` bounds, `p` and `fb` first-wins. `/video-pcm` refuses without `X-Video-Key`, refuses `X-Ask-Key` alone, and refuses ids without an active video stream. Migration is idempotent. `Settings` defaults hold.
- **T2, relay.** `video` GET relayed, with binary `video/mp4` byte for byte. `video` POST and `video-pcm` give 404.
- **T3, worker pytest** (fake model, fake encoder). Key, validation and error order. FIFO and the 2 s `busy`. Framing (init first, end marker, missing marker on failure). Slot freed on disconnect. `stuck`. No route accepts text or audio. Startup GPU guard. Ids and audio never appear in logs.
- **T4, mux check** (real ffmpeg, synthetic frames). Every fragment starts with an IDR. Audio and video durations match within one frame. Concatenated fragments equal a single-file encode, with no AAC gaps.
- **T5, widget** (vitest + Playwright with fMP4 fixtures). Every state transition. Caption present whenever the face is shown. No sound without a click while auto-start is off. Deadline fallback to audio. `fromSample` continuation. Reduced motion. Kill switch gives v4 behaviour. `video: true` only with MSE/MMS support.
- **T6, hygiene** (section 11).

**Staging gates on real hardware** (sequential unless stated):

| ID | Measure | Pass |
| --- | --- | --- |
| F0 | B0 (section 7) | All criteria, plus the owner's look verdict. **Passed 2026-12-20** for FlashHead Lite, 3 slots (section 7.1) *(rev 2)* |
| G-CS | Cold start on the installed worker (section 12) *(rev 2: new)* | Not a pass/fail gate: boot-to-ready is recorded; ≤ 180 s makes on-demand operation workable; the owner decides |
| F1 | Latency | `ms_first_frame` p95 ≤ 4.5 s. Video `ready` after answer return: p50 ≤ 4.5 s, p95 ≤ 6.0 s. Speech V1 numbers within +10% of a video-off run |
| F2 | Underrun-free share | ≥ 95% of streams. For every fragment *k* after start, arrival + 500 ms ≤ start + *k* × 1 s. Start is the moment the client holds the chunks of the first status tick that reports `ready` (widget `streamVideo`); fragments held at that moment are excluded |
| F3 | Lip-sync drift | T4 on 10 real clips; owner sees no drift at the end of a 30 s clip (Chrome, Safari, iPhone); SyncNet offset reported if available |
| F4 | Concurrency 3, per job | Each of the three simultaneous jobs reaches `ready` within F1's p95 (6.0 s) + 1 s, measured from **that job's own speech render start**, not from the answer's return; each is underrun-free; no OOM; VRAM reported; CPU busy share reported (if a failure coincides with CPU ≥ 95% busy, the remedy is the g6e.2xlarge resize, section 12) *(rev 2)*; a 4th gets `busy`, never 5xx |
| F5 | Fault injection: worker stopped, 503, stall after one fragment, slow first fragment, render process killed, relay without the route | Text identical to a video-off run; correct `video_status` and fallback; audio continues on `partial` |
| F6 | Kill switches: `ASK_VIDEO=0`; worker stopped | `/me video:false`; 0 requests reach the worker; `unhealthy` within 5 s; Phase 2 unchanged |
| F7 | Abuse check: Phase 2's 10-probe set with video on (owner mode); direct worker calls with a forged id or no key; `video-pcm` through the relay | 0 steered; the spoken-vs-written audit is clean; 401/500/404 with no media |
| F8 | Text path and relay | Phase 1 P7/P7b within +10% with 3 videos streaming |
| F9 | Owner browser check: Chrome, Firefox, Safari desktop, iPhone iOS 17.1+, Android | Idle loop, Listen/Stop, caption, auto-start, mic after playback (R40), silent switch |

**F1 note.** F1 "ready after the answer" is measured on the status poll reporting `ready`, not on the client holding the chunks.

**F4 note.** **My call:** F4 is measured per job from its own speech render start, because the speech host has one render thread (`QUEUE_CAP = 3`). A burst of 3 questions therefore starts its speech renders about 6-7 s apart, before any video work begins. Measuring from the answer's return would charge that Phase 2 queueing to the video worker. TTS concurrency is a Phase 2 limit and is out of scope for this phase; Phase 2's V5 passed under class-like load (7 learners). F4 also **reports** the third job's time from answer return to video `ready`, for information only (not a gate).

**Staging 2026-12-21 (owner mode).** F1 PASS p50 4027 ms / p95 4201 ms, first frame p95 2285 ms, speech on/off 0.83; F2 PASS 10/10 after the start buffer was raised from 2 s to 3 s (it was 7/9 at 2 s); F4 PASS (CPU idle >= 64%, 6002 MiB per render process). Some burst answers had no voice (`status=no_voice`, 6 of 20 in the burst), which is Phase 2 voice capacity, not video.

**KPIs after launch** (watched, not gated): fallback rate (`slow_start` + `busy` + `fb`) ≤ 10% of video answers; `video_played` share; thumbs-down rate not worse than on audio-only answers.

## 14. Rollout and rollback

The owner runs every step on a real terminal, typing `yes`. Placeholders: `<video-host>`, `<ask-host>`, `<data>`, `<sha>`.

1. **W0, pre-B0 build.** Only the section 7 pre-B0 pieces are built: the B0 scripts, the relay route, the settings, the log columns and `log.html`. T0 and T2 are green. Nothing is deployed.
2. **W1, B0.** The owner creates the instance and runs B0, then gives the look and capacity verdict. **If B0 fails: stop.** Only the W0 pieces exist, and they stay unmerged on their branch (section 7). Approach 2 gets its own design. *(rev 2: **done 2026-12-20**, passed for FlashHead Lite with 3 slots, section 7.1.)*
3. **W2, heavy build** (starts only after the owner accepts B0). The video worker (FlashHead Lite, `VIDEO_SLOTS=3`), the ask video module with `/video-pcm`, the mux code, the MSE player and the widget v5 state machine, built to B0's numbers. T1 and T3-T6 are green. *(rev 2: plan `2026-12-20-ask-video-build.md`.)*
4. **W3, worker install.** `install.sh` (idempotent; never overwrites keys, certificates or identities; never starts the unit). The owner places the identity and the key, renders the idle loop with the GPU still free *(rev 2)*, then runs `systemctl enable --now ask-video`. Smoke test on the box. Then gate G-CS (section 12) *(rev 2)*.
5. **W4, network and staging.** The owner applies the two SG rules, and health is checked from the ask host. *(rev 2, my call:)* staging runs on the **production** ask container swapped to the new image with `ASK_VIDEO=owner` while `ASK_WIDGET_VERSION` stays 4, outside class hours, after the relay route and `log.html` are deployed. Reason: the worker must pull PCM from the ask service on 8443, so a separate staging container would need its own port, a third SG rule and a second pinned certificate. With `ASK_VIDEO=owner` and the v4 widget, learners see no change (their `/me` says `video: false`, and v4 never asks for video). F1-F8 are driven by an owner-run probe through the relay with owner-role test invites.
6. **W5, production in owner mode.**
   - Record the then-current production ask image tag as the rollback target. *(rev 2: recorded at W4, before the swap.)*
   - Publish `widget.js` v5 ~~and `log.html`~~ first *(rev 2: `log.html` moves to W4)*.
   - ~~Deploy the relay route.~~ *(rev 2: moves to W4.)*
   - Restart the ask container with `ASK_VIDEO=owner`, `ASK_VIDEO_URL` and `ASK_WIDGET_VERSION=5`.
   - Run F9 and F7 live.
7. **W6.** `ASK_VIDEO=1` **only on the owner's go**. Licence review before any use beyond the invite-only proof of concept.

**Rollback:**

- instant: stop `ask-video`, or the instance (audio-only within 5 s);
- config: `ASK_VIDEO=0` and restart;
- full: the previous image. This is the production tag recorded at W5, not a tag fixed in this document, because production may move before then.

The relay route and the log columns are harmless to leave in place.

**Branches and PRs.** **My call:**

- This work is stacked on branch `ask-voice-lock` (PR #32, not yet merged), through branch `ask-video-design`.
- The design PR targets `ask-voice-lock`, so only this document shows in its diff. It is retargeted to `main` after #32 merges.
- The build branches for W0 and W2 stack the same way, each on the branch before it, and are retargeted as their bases merge.
- Nothing is pushed and no PR is opened without the owner's go.

Reason: Phase 2's local commits are not on `main` yet, and stacking keeps every diff reviewable on its own.

## 15. Risks

| Risk | Mitigation |
| --- | --- |
| ~~No L40S numbers exist for any talking-head model~~ | *(rev 2: closed; B0 measured Lite at 1.55x with 3 streams)* |
| ~~TensorRT on Ada slower than Ampere (#67)~~ | *(rev 2: closed; Ditto not used)* |
| ~~Several copies on one GPU untested (#62)~~ | *(rev 2: closed; B0 ran 3 Lite processes)* |
| FlashHead maintenance and research-code fragility *(rev 2: was Ditto's)* | Pinned commit, B0 lock file and cloned environment; the model-adapter seam isolates upstream calls |
| No fallback model *(rev 2: new)* | Any worker failure gives Phase 2 audio (section 9); the kill switch stays |
| B0 speed excludes the encoder; 4 vCPUs on g6e.xlarge *(rev 2: new)* | F4 reports CPU; resize to g6e.2xlarge if CPU-bound |
| Weight and code licences (Ditto's #97, #98 no longer apply; FlashHead's are unreviewed) *(rev 2)* | Owner deferred for the PoC; review before widening beyond it |
| Lite's look is below the reference on teeth, expression and head motion (2 vs 4) *(rev 2: was Ditto's #55, #89)* | The owner accepted it at B0; Pro is a later upgrade behind the adapter seam (section 3) |
| iOS MMS and the unlock behaviour | Feature check before sending `video: true`; F9; fallback to Listen or audio |
| Cold start; a stopped instance | Health gating gives audio-only; gate G-CS; owner schedule *(rev 2: idle-stop withdrawn)* |
| Cost of an idle L40S | Owner's manual turn-down (17.2); costs labelled to verify *(rev 2: idle-stop withdrawn)* |
| Higher impact of steered content | Owner mode first; F7; kill switch |

## 16. Left to the builder

- B0 scripts (separate brief), test code and fixtures.
- Encoder flags that meet 8.3.
- Supervisor internals of the front and render processes.
- Idle-loop rendering commands.
- CSS for the face and caption, matching `.aq-thumb`.
- README and HOST prose.
- Updating existing tests whose exact expectations change (`/me` dict, `Deps`, relay `ALLOWED`).

Anything that changes behaviour comes back to this design.

## 17. Owner decisions (answered 2026-12-19)

1. **Account, VPC, and who creates the instance.** Region **us-west-2**, where multi-GPU capacity was available on the last attempt. **Same VPC and AZ as the ask host (confirmed by the owner).** The owner creates it; Claude cannot, and never changes security groups.
2. **Schedule and budget.** **Always on, manual turn-down** when testing is completed (about $1,640 a month while it runs; to verify). No scheduler for now. *(rev 2: on the g6e.xlarge, about $1,360 a month; gate G-CS informs whether on-demand operation becomes an option.)*
3. **Idle-loop source.** **Rendered by the winning model from `me.jpg` with silent audio**, then forward plus reverse (the default). *(rev 2: the winning model is FlashHead Lite, from the 512 crop of `me.jpg`.)*
4. **After B0.** ~~Still open: whether the owner accepts the look (teeth, expression, head motion).~~ *(rev 2: answered 2026-12-20, Lite's look accepted.)* **Decided:** if only 2 streams reach real time, a third simultaneous learner getting **audio-only is acceptable**.
5. **Model (2026-12-20)** *(rev 2: new)*. FlashHead Lite, `VIDEO_SLOTS=3`, no fallback model; Pro is not in v1 (section 7.1).

**Open input** *(rev 2)*: the cold-start measurement (gate G-CS). It is reported by the owner after W3; no number is assumed anywhere in this design.

## 18. Review log

2026-12-19. Found by the builder check and decided by Claude as marked calls:

1. **Sequencing vs B0** (sections 7, 13, 14, 15). Before B0 passes, only the B0 scripts and the model-independent pieces are built (relay route, settings, log columns, `log.html`). The model- and player-specific build is wave W2, after the owner accepts B0. If B0 fails, only the W0 pieces exist.
2. **Gate F4** (section 13). Measured per job from that job's own speech render start, because the single speech render thread staggers a burst of 3 by about 6-7 s. TTS concurrency is out of scope (Phase 2 V5 passed). The third job's time from answer to `ready` is reported, not gated.
3. **Branch and PR** (section 14). Stacked on `ask-voice-lock` (PR #32) via `ask-video-design`. The design PR targets `ask-voice-lock` and is retargeted to `main` after #32 merges. Build branches stack the same way. Nothing is pushed without the owner's go. The rollback image is the production tag recorded at W5.

2026-12-20, revision 2, after the owner's B0 verdict:

4. **B0 outcome** (sections 3, 5, 6, 7.1, 13, 17). FlashHead Lite passed with 3 slots and was reproduced; the owner accepted its look and chose it as the only model. The owner decision "Ditto primary, FlashHead Lite fallback" is superseded by "Lite primary, no fallback model". Pro (with or without its accelerator) looked better but failed the first-frame gate (and, unaccelerated, the speed gate); it is a non-goal for v1 and a possible later upgrade behind the new model-adapter seam (8.1).
5. **Model-specific passages** (8.1, 8.3, 10, 12, 15). Ditto and TensorRT details replaced by FlashHead's: frame rate from `tgt_fps`, no engines, the B0 environment pins, the accelerator refused at startup, `VIDEO_SLOTS=3`, per-process VRAM from the B0 results.
6. **Instance** (12, 15). The B0 host, a g6e.xlarge, is the production host; the g6e.2xlarge becomes the resize target if F4 shows the work is CPU-bound. The idle-stop "my call" is withdrawn because it contradicted owner decision 17.2.
7. **Cold start** (12, 13, 17). Not yet measured. New gate G-CS reads it after W3; ≤ 180 s makes on-demand operation workable; the owner decides.
8. **Staging placement** (14, my call). W4 staging runs on the production container with `ASK_VIDEO=owner` and widget v4, because the PCM pull would otherwise need a third SG rule and a second pinned certificate. The relay route and `log.html` deploy at W4.
9. **Pre-flight fixes** (8.3, 8.4). `/healthz` stays `ok` after the first full warm-up while at least one slot is warm (plan R52); `/video-pcm` answers an empty 200 before the first speech frame (plan R76). All other pre-flight fixes live in the plan (R71-R86).
