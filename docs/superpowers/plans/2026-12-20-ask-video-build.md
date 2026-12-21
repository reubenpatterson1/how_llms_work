# Ask Video (Phase 3), heavy-build Implementation Plan (W2-W6)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the B0-accepted talking head: a FlashHead Lite video worker with 3 render slots, the ask-service video module with `/video-pcm`, the fMP4 mux, widget v5 with the MSE player, the deploy files and a staging probe (wave W2, repo-only, Tasks 9-21), then hand the owner exact OWNER-RUN steps for install, cold start, staging and owner-mode release (W3-W6), with one repo follow-up (Task 22) that records the cold-start result.

**Architecture:** A new service `ask-video/video_service` (Flask front under gunicorn, 1 worker, 8 threads) admits streams FIFO into 3 spawned render processes. Each render process holds one warmed FlashHead Lite pipeline behind a model-adapter seam, pulls nothing itself, and turns the PCM the front feeds it into frames plus one ffmpeg fMP4 encoder per job; only encoded fragments cross back to the front. The front pulls the checked PCM from the ask service's internal `/video-pcm` (pinned by certificate fingerprint) and streams framed fragments back. The ask service starts a video job when the answer's speech job starts rendering (a listener hook on `VoiceService`), holds fragments in memory, applies the start rule and deadlines, and serves them to widget v5 through the existing relay route `video`. Widget v5 shows a muted idle loop above the latest answer, plays the talking video through MSE/MMS on Listen or auto-start, and falls back to Phase 2 audio on every failure.

**Tech Stack:** Worker: Python 3.10 in a clone of the B0 FlashHead conda env (torch 2.7.1 cu128, `flash_attn==2.8.0.post2`, `numpy==1.26.4`, `mediapipe==0.10.15`, `opencv-python==4.11.0.86`, `xfuser==0.4.5`), plus Flask 3, gunicorn, requests, `soxr`; ffmpeg 4.4 (apt) with libx264. Ask service: Python 3.13 locally, Flask 3, requests, sqlite3. Widget: ES module, vitest ^2.1, `@playwright/test` ^1.48. Tests run locally with fakes; no GPU, no network. T4 needs a local ffmpeg with libx264.

**Spec:** `docs/superpowers/specs/2026-12-19-ask-video-design.md`, revision 2 (B0 outcome, section 7.1). The spec is the authority. Where this plan settles something the spec leaves open, the line is marked **(plan ruling Rn)**, continuing R41-R50 of `docs/superpowers/plans/2026-12-19-ask-video.md`. All rulings are listed at the end.

**Who acts:**
- Tasks 9-22: the `code-executor` subagent (Sonnet) implements them as written; if a step allows more than one reasonable result it stops and asks. Each task gets its own reviewer before the next starts. After Task 21, an Opus whole-branch review (`design-reviewer`) runs on this plan, the spec and `git diff ask-video-w0...HEAD`.
- Every step labelled **OWNER-RUN** is run by the owner on a real terminal. Claude never runs a live-host step, never ships, restarts or swaps anything, and never touches a security group.
- Order: W2a (9-15) worker, W2b (16-18) ask service, W2c (19-20) widget, W2d (21) probe. W2b and W2c depend on nothing in W2a. **Task 15 is blocked on input I-1**; run it last. Task 22 runs only after the owner reports G-CS.

## Open inputs (owner)

| ID | Input | Needed by | If absent |
| --- | --- | --- | --- |
| I-1 | B0 hand-back in `.claude/ask-video-work/b0/main/`: `results.jsonl`, `host-facts.txt`, `requirements-flashhead.lock.txt` | Task 15 | Task 15 stops and asks; everything else proceeds |
| I-2 | Cold-start measurement (gate G-CS, step O9) | Task 22 | `HOST.md` keeps `cold-start: pending`; nothing assumes a number |
| I-3 | Four owner-role test invites (`video-probe-a`..`d`), created by the owner in `invites.tsv` | O16 | F4/F8 cannot run |
| I-4 | The course-site base URL, typed by the owner at probe time | O16 | probe exits 2 |

## Global Constraints

- Worktree `/Users/reubenpatterson/LLM_Presentation/.worktrees/ask-video-w0`. All paths are relative to it. Build branch `ask-video-w2`, created with `git switch -c ask-video-w2` from `ask-video-w0` (spec 14: build branches stack). Scratch goes in `.claude/ask-video-work/`, never holds a secret, and is never committed.
- Snapshot before the first edit (user rule): `mkdir -p .claude/snapshots && tar -czf ".claude/snapshots/ask-video-w2-$(date +%Y%m%dT%H%M%S).tar.gz" --exclude='node_modules' --exclude='dist' --exclude='./.claude' --exclude='./.git' . && ls -lh .claude/snapshots | tail -1`.
- **Baseline before Task 9**, one summary line each into `.claude/ask-video-work/baseline-w2.txt`: `cd ask-instructor && python -m pytest -q | tail -1`; `cd deploy-landing && npx vitest run | tail -3`; `cd deploy-landing && npx playwright test | tail -3`; `python3 -m pytest architect/tests/test_ask_relay.py -q | tail -1`; `cd ask-video && python -m pytest -q | tail -1`. After every task, every failure must already appear in the baseline.
- **Commits.** Explicit paths only: `git add <path> ...`; never `git add -A`, `git add .` or `git commit -a`. Message: `git commit -m "<subject>" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"`. **Never push**; open no PR.
- **Likeness.** No likeness, face, photo, idle loop, rendered video or cloned-voice media in git, S3, Jira, chat or logs. The source image and any reference audio live only on the video host's local disk (`/mnt/video/identities/`, directory 700, files 600). Test media are synthetic (zeros, gradients, `testsrc2`, sine) and generated at test time, never committed.
- **Secrets.** Never write the OpenWeather key value or any secret into any file. The only key value that may appear in any file is `SENTINEL_NOT_A_REAL_KEY_000` (plus the existing `K = "k" * 32`, `SERVICE-KEY-123` and `SENTINEL_VOICE_KEY_...` already in test files). No IP literal, account id, hostname, certificate, invite code or fingerprint value appears in any committed file, test, fixture, log line or record. Test URLs use `https://video.test:8460` and `https://ask.test:8443`. The existing `test_bench_has_no_ip_literals_or_secrets` scans every file under `ask-video/`, so new files there must not contain even a loopback literal (**plan ruling R69**). That scan includes `ask-video/tests/` and `tools/staging/`: tests, the probe and every fake server bind and address `localhost` with ports chosen at runtime, and no IPv4 literal appears in any file of this plan's diff. Four-part version pins such as `opencv-python==4.11.0.86` (in the lock, `HOST.md` and the install pin check) look like an IP to that regex; Task 15 narrows it to skip matches directly after `==` (**plan ruling R86**), and V9 uses the same exemption.
- **Never read or print** `rules.txt`, `canaries.txt`, `service.key`, `invites.tsv`, `log.sqlite3`, `voice.key`, `video.key` or any key file, nor `me.jpg`, the stills, `source.png`, `idle.mp4` or any voice reference. Never modify those files.
- **Security groups:** Claude never modifies them. The owner applies the two rules in O10.
- **Ingress:** no manifest is added, so the internal-ingress ssl-redirect rule does not apply; if a manifest is ever added, no ssl-redirect annotation on internal ingress.
- **Phase 2 unchanged when video is off.** With `ASK_VIDEO=0` (or video unbuildable), `/answer`, `/speech`, `/me` (apart from `"video": false`), the voice log columns and widget behaviour equal Phase 2's; pinned by Task 18 `test_phase2_unchanged_when_video_off` and Task 20 test 1.
- **Python 3.10 rule (worker):** every file under `ask-video/video_service/` and `ask-video/tools/` parses with `feature_version=(3, 10)`; `torch`, `flash_head`, `librosa`, `cv2`, `imageio` and `soxr` are imported only inside functions.
- **Exact values (from the spec and B0):** port `8460`; header `X-Video-Key`; `VIDEO_SLOTS=3`; `VIDEO_MODEL=flashhead-lite`; identity `reuben`; fragments 1000 ms; H.264 Main 3.1 512x512 ≤ 700 kbps; AAC-LC 48 kHz mono 64 kbps; mime `video/mp4; codecs="avc1.4D401F, mp4a.40.2"`; frame cap 2 MiB; worker body cap 1024 bytes; FIFO wait 2.0 s with at most `VIDEO_SLOTS` waiters; stuck 120 s; PCM poll 200 ms; PCM stall 10 s; idle ≤ 1 MiB. Ask side: health TTL 5 s / timeout 2 s; stream timeout `(2, 10)`; 503 retried once after 300 ms; store 8 jobs, TTL 600 s, 8 MiB per job; `VIDEO_THREADS = 4`; `slow_start` 5.0 s after speech start-ready; `timeout` 90 s; start rule `max(3000, ceil(L × (1 − s)) + 1000)` ms with 420 ms per word; widget poll 500 ms, request timeout 6 s, 3 failed ticks, 60 s cap, deadline 5500 ms, cross-fade 150 ms.

## Review Focus

Six failure modes the spec implies but its listed tests do not obviously catch, most likely first. Each is pinned by a named test.

1. **Deadlock between the voice and video locks.** The voice render thread calls the video listener while holding the voice lock; the video reader asks voice for PCM views. If the video side ever holds its lock while calling voice, a burst freezes the whole ask service (8 threads). Rule (**R59**): voice lock may be held while taking the video lock, never the reverse. Owner: Task 17 `test_real_voice_integration_no_deadlock`.
2. **A stream that never ends holds a GPU slot forever.** A client disconnect, a dead render process or a PCM stall must free the slot. Owner: Task 13 `test_disconnect_frees_slot_within_one_fragment`, Task 12 `test_release_kill_terminates_then_restarts`, `test_dead_held_slot_not_restarted_until_released`, `test_dead_process_restarted_and_ok_while_one_warm`.
3. **Lip-sync drift or AAC gaps from the muxer.** Frames and PCM go through two pipes into one ffmpeg; a wrong timestamp source or per-fragment encoders drift. Owner: Task 10 `test_mux_real_ffmpeg_fragments` and `test_concat_has_no_audio_gaps` (real ffmpeg).
4. **The worker animates audio it was not given by the ask service.** `/video-pcm` must serve only jobs whose video stream is active, and only with `X-Video-Key`. Owner: Task 17 `test_pcm_only_for_streaming_jobs`, Task 18 `test_video_pcm_requires_video_key`, Task 13 `test_no_route_accepts_text_or_audio`.
5. **Sound without a click, or video starting before the start buffer.** Owner: Task 20 tests 3 and 4.
6. **Ids, keys or likeness in logs and records.** Owner: Task 13 `test_logs_never_contain_id_audio_or_key`, Task 17 `test_log_line_has_no_ids`, Task 21 `test_latency_records_and_no_secrets`, Task 9 `test_no_media_or_secrets_tracked`.

---

## File map

| File | Task |
| --- | --- |
| `ask-video/pytest.ini`, `ask-video/requirements-dev.txt`, `ask-video/video_service/{__init__,framing,identity}.py`, `ask-video/tests/{test_framing,test_identity,test_hygiene}.py` | 9 |
| `ask-video/video_service/mux.py`, `ask-video/tools/mux_check.py`, `ask-video/tests/test_mux.py` | 10 |
| `ask-video/video_service/{models,render}.py`, `ask-video/tests/{test_models,test_render}.py` | 11 |
| `ask-video/video_service/{slots,pcm}.py`, `ask-video/tests/{test_slots,test_pcm}.py` | 12 |
| `ask-video/video_service/{app,wsgi}.py`, `ask-video/tests/test_app.py` | 13 |
| `ask-video/tools/make_idle.py`, `ask-video/tests/test_make_idle.py` | 14 |
| `ask-video/deploy/{install.sh,ask-video.service.template,smoke.sh,pack.sh}`, `ask-video/{README.md,HOST.md,requirements.lock.txt,requirements-svc.txt}`, `ask-video/tests/test_deploy.py`, `ask-video/tests/test_bench_scripts.py` (one regex) | 15 |
| `ask-instructor/ask_service/voice.py`, `ask-instructor/tests/test_voice.py` | 16 |
| `ask-instructor/ask_service/video.py`, `ask-instructor/tests/test_video.py` | 17 |
| `ask-instructor/ask_service/{app,wsgi}.py`, `ask-instructor/tests/test_app.py` | 18 |
| `deploy-landing/ask-instructor/{widget.js,widget.test.js}` | 19 |
| `deploy-landing/ask-instructor/widget.js`, `deploy-landing/tests/e2e/ask-widget.spec.js` | 20 |
| `ask-video/tools/staging/video_probe.py`, `ask-video/tests/test_probe.py` | 21 |
| `ask-video/HOST.md`, `ask-video/tests/test_deploy.py` | 22 |

Already built in W0 and **not redone**: `Settings.video`/`video_url` and `ASK_VIDEO` parsing, the five log columns with `update_video`, the `log.html` cells, relay `ALLOWED["video"]`, `ask-video/.gitignore`.

---

# Wave W2a: video worker (T3, T4, T6)

All worker paths below are relative to `ask-video/`. Test command: `cd ask-video && pip install -r requirements-dev.txt && python -m pytest -q`.

### Task 9: Scaffolding, framing, fMP4 splitter, identity registry, hygiene (T6)

**Files:**
- Modify: `pytest.ini` → `pythonpath = . tools tools/bench tools/staging` (keep `testpaths = tests`). `requirements-dev.txt` → append `flask>=3.0,<4`, `requests>=2.31`, `soxr>=0.3`.
- Create: `video_service/__init__.py` (empty), `video_service/framing.py`, `video_service/identity.py`.
- Test: `tests/test_framing.py`, `tests/test_identity.py`, `tests/test_hygiene.py`.

**Interfaces (Produces):**
- `framing.py`: `MAX_FRAME = 2 * 1024 * 1024`; `END = b"\x00\x00\x00\x00"`; `def frame(b: bytes) -> bytes` returns `struct.pack("<I", len(b)) + b`, raises `ValueError` for empty or `> MAX_FRAME`.
- `class Fmp4Splitter` with `feed(data: bytes) -> list[bytes]` and property `has_init`. It parses top-level MP4 boxes (32-bit size; size 1 means a 64-bit largesize follows the type; size 0 raises `ValueError("open-ended box")`). `ftyp` + `moov` accumulate into the init segment, emitted once when `moov` completes. A `moof` opens a fragment that is emitted when the next `mdat` completes (`moof` + `mdat` bytes). `styp`, `sidx`, `free`, `skip` and `mfra` are dropped. A `moof` before init, or an `mdat` without an open `moof`, raises `ValueError("bad fmp4 order")`.
- `identity.py`: `NAME_RE = re.compile(r"[a-z0-9_-]{1,32}")`; `IDLE_MAX = 1_048_576`; `@dataclass(frozen=True) class Identity: name: str; source: Path; idle: Path | None`; `def load_identities(root: Path) -> dict[str, Identity]`. A subdirectory counts when its name matches, it has `source.png` and `SHA256SUMS` (lines `<64 hex>  <file>`), `source.png` is listed, and every listed file exists and matches. On a mismatch it logs `identity %s: checksum mismatch` (name only) and skips the identity. `idle.mp4` is used only when listed, matching and ≤ `IDLE_MAX`; otherwise `idle=None` and the warning `identity %s: idle loop missing or invalid`.

- [ ] **Step 1: Write failing tests.**
  - `test_framing.py`: `test_frame_roundtrip_and_limits` (2 MiB passes, 2 MiB + 1 and empty raise); `test_splitter_init_then_fragments_any_chunking` (synthetic boxes via a `box(type, payload)` helper: `ftyp, moov, moof, mdat, moof, mdat`; fed whole and byte by byte, both give `[ftyp+moov, moof1+mdat1, moof2+mdat2]`); `test_splitter_drops_mfra_free_sidx`; `test_splitter_largesize`; `test_splitter_rejects_bad_order` (moof first; lone mdat; size 0).
  - `test_identity.py` (synthetic bytes like `b"not-a-real-image"` in `tmp_path`): `test_loads_valid_identity`; `test_checksum_mismatch_skips_and_logs_name_only` (caplog has `reuben`, no path); `test_idle_optional_and_capped` (unlisted → None; 1 MiB + 1 → None); `test_bad_names_ignored` (`Reuben`, `a b`, 33 chars).
  - `test_hygiene.py`: `test_no_media_or_secrets_tracked` (`git ls-files ask-video` has no match for `\.(png|jpe?g|mp4|wav|key|pem|engine)$` and no `identities/` or `secrets/`); `test_service_sources_are_python_310` (every `video_service/*.py`, `tools/*.py`, `tools/staging/*.py` parses with `feature_version=(3, 10)` and contains none of `datetime.UTC`, `import tomllib`, `typing import Self`, `except*`); `test_service_imports_without_gpu_stack` (subprocess with a `sys.meta_path` finder raising `ImportError` for `torch`, `flash_head`, `librosa`, `cv2`, `imageio`, `soxr`, then importing every `video_service` module **except `wsgi`** (importing it runs `build(os.environ)` and raises; **plan ruling R71**); exit 0. Modules created by later tasks are imported only if present, so this test is green now and stays green). The `.gitignore` content and the IP/secret scan are already pinned by the bench tests `test_gitignore_covers_media` and `test_bench_has_no_ip_literals_or_secrets`; they are not duplicated here.
- [ ] **Step 2: Run, expect FAIL.** `cd ask-video && python -m pytest -q tests/test_framing.py tests/test_identity.py tests/test_hygiene.py` → `ModuleNotFoundError: No module named 'video_service'`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.** The full `ask-video` suite has no new failure.
- [ ] **Step 5: Commit.** `git add ask-video/pytest.ini ask-video/requirements-dev.txt ask-video/video_service/__init__.py ask-video/video_service/framing.py ask-video/video_service/identity.py ask-video/tests/test_framing.py ask-video/tests/test_identity.py ask-video/tests/test_hygiene.py && git commit -m "ask-video: worker scaffolding, framing, fMP4 splitter, identity registry, hygiene" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"`

---

### Task 10: Muxer and mux check (T4)

**Files:** Create `video_service/mux.py`, `tools/mux_check.py`. Test `tests/test_mux.py`.

**Interfaces:**
- Consumes: `framing.Fmp4Splitter`.
- Produces (`mux.py`):
  - `def mux_argv(fps: int, width: int, height: int, audio_rate: int, audio_fd: int, ffmpeg: str = "ffmpeg") -> list[str]`, exactly: `[ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{width}x{height}", "-r", str(fps), "-thread_queue_size", "512", "-i", "pipe:0", "-f", "s16le", "-ar", str(audio_rate), "-ac", "1", "-thread_queue_size", "512", "-i", f"pipe:{audio_fd}", "-map", "0:v", "-map", "1:a", "-vf", "scale=512:512:flags=bicubic,setsar=1", "-c:v", "libx264", "-profile:v", "main", "-level:v", "3.1", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-tune", "zerolatency", "-b:v", "700k", "-maxrate", "700k", "-bufsize", "700k", "-g", str(fps), "-keyint_min", str(fps), "-sc_threshold", "0", "-force_key_frames", "expr:gte(t,n_forced*1)", "-c:a", "aac", "-b:a", "64k", "-ac", "1", "-ar", "48000", "-movflags", "empty_moov+default_base_moof+frag_keyframe", "-flush_packets", "1", "-f", "mp4", "pipe:1"]` (**plan ruling R55**: `frag_keyframe` only, so one fragment per second exactly; the splitter drops any trailer).
  - `class MuxError(Exception)`.
  - `class Muxer.__init__(self, fps, width, height, audio_rate, popen=subprocess.Popen, ffmpeg="ffmpeg")`: creates `r, w = os.pipe()`, starts `popen(mux_argv(..., audio_fd=r), stdin=PIPE, stdout=PIPE, stderr=DEVNULL, pass_fds=(r,))`, closes `r` in the parent. Two daemon writer threads, each with its own `queue.Queue`, write video bytes to stdin and audio bytes to `w`; `BrokenPipeError` stops a writer silently.
  - Methods: `video(frames: bytes)`, `audio(pcm: bytes)` (enqueue); `close()` (enqueue end sentinels; writers close their pipes); `fragments() -> Iterator[bytes]` (reads stdout in 64 KiB reads through `Fmp4Splitter`; yields init first, then fragments; at EOF a nonzero `wait()` raises `MuxError(f"ffmpeg exit {code}")`); `abort()` (kills ffmpeg, closes pipes; idempotent).
  - `class FakeMuxer` (test double, like Phase 2's `StubEngine`): same methods; `fragments()` yields `b"INIT"` then one `b"FRAG"` per `fps` video frames received (frame size given at init), the remainder at `close()`; records `video_frames`, `audio_bytes`, `aborted`.
- Produces (`tools/mux_check.py`): before importing `video_service`, it inserts `str(Path(__file__).resolve().parents[1])` at `sys.path[0]` (so it runs as `python3 ask-video/tools/mux_check.py` from the worktree). CLI `mux_check.py FILE [--fps 25]`. Using `ffprobe -v error -of json` it checks: (a) the first video packet and every `fps`-th are keyframes; (b) `|video_duration − audio_duration| ≤ 1/fps`; (c) audio packets are contiguous (each `pts_time` equals the previous `pts_time + duration_time` within 0.001 s); (d) the number of fragments (via `Fmp4Splitter`) equals `ceil(video_frames / fps)`. Prints `ok fragments=<n> video_s=<x> audio_s=<y> audio_gaps=0` and exits 0, or `fail <reason>` and exits 1.

- [ ] **Step 1: Write failing tests.** A module fixture fails (not skips) with `T4 needs ffmpeg and ffprobe with libx264` when either is missing.
  - `test_mux_argv_exact`: equals the list above for `(25, 64, 48, 24000, 7)`.
  - `test_mux_real_ffmpeg_fragments`: 75 gradient frames 64x48 (uint8 RGB) and 3.0 s of 24 kHz sine (s16le), fed in 0.4 s audio units and 28-frame video bursts; the output is init (bytes 4:8 == `b"ftyp"`) plus exactly 3 fragments; `mux_check.py` on the concatenation exits 0 and prints `fragments=3`.
  - `test_concat_has_no_audio_gaps`: the same file reports `audio_gaps=0` and `|video_s − audio_s| ≤ 0.04`.
  - `test_mux_abort_frees_process`: after `abort()` mid-stream the process has a return code within 2 s.
  - `test_mux_error_on_bad_ffmpeg`: `ffmpeg` = a script exiting 1 → `fragments()` raises `MuxError`.
  - `test_fake_muxer_counts`: 50 frames at fps 25 → `[b"INIT", b"FRAG", b"FRAG"]`.
- [ ] **Step 2: Run, expect FAIL.** `cd ask-video && python -m pytest -q tests/test_mux.py` → `ModuleNotFoundError: No module named 'video_service.mux'`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.** Full suite.
- [ ] **Step 5: Commit.** `git add ask-video/video_service/mux.py ask-video/tools/mux_check.py ask-video/tests/test_mux.py && git commit -m "ask-video: one-encoder fMP4 muxer and mux check (T4)" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"`

---

### Task 11: Model-adapter seam and the render-process job loop

**Files:** Create `video_service/models.py`, `video_service/render.py`. Test `tests/test_models.py`, `tests/test_render.py`.

**Interfaces:**
- Consumes: `mux.Muxer`/`FakeMuxer`; the bench `FlashHeadAdapter` in `tools/bench/adapters.py` as the **reference** for the upstream calls (copy the approach; never import the bench package).
- Produces (`models.py`):
  - `class Model(Protocol)`: `fps: int`, `sample_rate: int`, `slice_samples: int`; `load() -> None`; `warm(source_path: str) -> None`; `begin(source_path: str) -> None`; `render_slice(samples) -> ndarray` (float32 mono at `sample_rate`, length exactly `slice_samples`; returns uint8 `(n, H, W, 3)`).
  - `class FakeModel.__init__(self, fps=25, sample_rate=16000, frames_per_slice=28, size=(48, 64), fail_at: int | None = None)`: `slice_samples = frames_per_slice * sample_rate // fps`; returns gradient frames; counts `begins` and `slices`; raises `RuntimeError("fake failure")` on slice index `fail_at`.
  - `class FlashHeadModel.__init__(self, model_type: str, env: Mapping[str, str])`: `FLASHHEAD_REPO` required (`RuntimeError("FLASHHEAD_REPO is not set")`); `FLASHHEAD_CKPT` default `<repo>/models/SoulX-FlashHead-1_3B`; `FLASHHEAD_WAV2VEC` default `<repo>/models/wav2vec2-base-960h`.
    - `load()`: `sys.path.insert(0, repo)`; import `flash_head.inference` with the working directory temporarily set to `repo` (upstream reads its YAML relative to cwd); `pipeline = get_pipeline(world_size=1, ckpt_dir=ckpt, model_type=model_type, wav2vec_dir=w2v)`; `p = get_infer_params()`; `fps = int(p["tgt_fps"])`; keep `sample_rate`, `cached_audio_duration`, `frame_num`, `motion_frames_num`; `slice_samples = (frame_num − motion_frames_num) * sample_rate // fps`.
    - `begin(source)`: `get_base_data(pipeline, cond_image_path_or_dir=source, base_seed=42, use_face_crop=False)`; reset `dq = deque([0.0] * (sample_rate * cached_audio_duration), maxlen=same)`.
    - `render_slice(x)`: `dq.extend(x.tolist())`; `emb = get_audio_embedding(pipeline, np.array(dq), end_idx − frame_num, end_idx)` with `end_idx = cached_audio_duration * fps`; return `run_pipeline(pipeline, emb)[motion_frames_num:].cpu().numpy().astype(np.uint8)`.
    - `warm(source)`: `begin(source)` then two `render_slice` calls on zeros (about 2 s of silence).
  - `MODELS = {"flashhead-lite": lambda env: FlashHeadModel("lite", env)}`; `def make_model(name: str, env) -> Model` raises `ValueError(f"unknown VIDEO_MODEL {name}")` (**plan ruling R57**: production accepts only `flashhead-lite`; a later model is one new entry plus its own gate; tests inject factories).
- Produces (`render.py`), running inside a render process:
  - **Job protocol (plan ruling R72).** The front tags every job with `jid` (an int that increases per slot, Task 12). Front → render on `jobs`: `("start", jid, source_path)`, `("pcm", jid, rate, bytes)`, `("end", jid)`, `("cancel", jid)`, `("stop",)`. Render → front on `out`: `("ready", load_s, warm_s)`, `("init", jid, bytes)`, `("frag", jid, bytes)`, `("done", jid, stats)`, `("error", jid, exc_name)`, `("idle", jid)`. The render process drops any `pcm`, `end` or `cancel` whose `jid` is not the current job's, including those that arrive while it is idle. **Every job ends with exactly one `("idle", jid)`, sent last** (after `done`, after `error`, or after a cancel). The front reads `out` until it has that message before it releases the slot (Tasks 12 and 13), so no stale `idle` can reach the next job.
  - **One writer per pipe end (plan ruling R73).** In the render process every `out.send` goes through one `threading.Lock` shared by the main loop and the forwarder thread. The forwarder is joined on every path (success, error, cancel; bounded at 5 s after `abort()`) before `done`, `error` or `idle` is sent.
  - `def slot_main(slot: int, model_name: str, warm_source: str, env: dict, jobs, out, model_factory=None, muxer_factory=None) -> None`: builds the model, `load()`, `warm(warm_source)`, sends `ready`; then loops on `jobs.recv()`: `("stop",)` returns; `("start", jid, source)` runs `run_job` and then sends `("idle", jid)`; any other message is dropped.
  - `def run_job(model, jid, source, jobs, out, send_lock, muxer_factory, clock=time.monotonic) -> str` returns `done`, `error` or `cancelled`:
    1. `model.begin(source)` right away (**plan ruling R53**: it overlaps the wait for the first PCM; `prepare_ms` is reported).
    2. Message loop (`jobs.poll(0.05)` when idle; `jobs.poll(0)` between slices), ignoring other `jid`s: first `pcm` fixes `rate` and creates `soxr.ResampleStream(rate, model.sample_rate, 1, dtype="float32")` (**plan ruling R54**); each `pcm` adds its original bytes to the audio queue and its resampled float32 to the model buffer; `end` flushes the resampler with `last=True`; `cancel` aborts the muxer, joins the forwarder and returns `cancelled` without `done`.
    3. While the buffer holds ≥ `slice_samples` (or the job has ended and holds any samples, zero-padded): `frames = model.render_slice(slice)`. After `end`, frames are trimmed so the total equals `ceil(total_in_samples * fps / rate)`.
    4. The muxer is created on the first frames (`width`, `height` from the frame shape, `audio_rate = rate`); queued audio is written then, later audio as it arrives. A forwarding thread sends the first muxer output as `("init", jid, b)` and the rest as `("frag", jid, b)`.
    5. At the end: `close()`, join the forwarder, send `("done", jid, {"media_s", "frames", "prepare_ms", "first_frag_ms"})`.
    6. Any exception: `abort()`, join the forwarder, send `("error", jid, type(e).__name__)`. An `end` with no PCM at all is `("error", jid, "NoAudio")`.

- [ ] **Step 1: Write failing tests.**
  - `test_models.py` (fake `flash_head/inference.py` written into `tmp_path/repo`, in the style of `tests/test_bench_adapters.py`; read it, never import it; `get_infer_params` returns `{"sample_rate": 16000, "tgt_fps": 25, "cached_audio_duration": 2, "frame_num": 33, "motion_frames_num": 5}`): `test_flashhead_model_api_calls` (`get_pipeline` gets `world_size=1, model_type="lite"`; `begin` calls `get_base_data` with `base_seed=42, use_face_crop=False`; `render_slice` returns 28 frames; `slice_samples == 17920`; `fps == 25`); `test_begin_resets_audio_history`; `test_make_model_only_lite` (`flashhead-pro`, `fake`, `ditto` raise `ValueError`).
  - `test_render.py` (in-process, `multiprocessing.Pipe(duplex=False)` pairs, `FakeModel`, `FakeMuxer`): `test_run_job_streams_init_frags_done` (1.0 s of 24 kHz PCM in 0.4 s pieces, then `end` → `init` first, then frags, then `done` with `frames == 25`, `media_s == 1.0`; every message carries the job's `jid`); `test_trim_final_slice` (1.3 s → 33 frames); `test_resampled_length` (model input ≈ 2/3 of 24 kHz input, ± 32 samples); `test_cancel_mid_job_aborts_and_no_done`; `test_model_failure_sends_error` (`fail_at=1` → `("error", jid, "RuntimeError")`, muxer aborted, no `frag` after the `error`); `test_no_audio_is_error`; `test_slot_main_ready_then_idle_after_each_job` (run in a thread with factories; `stop` ends it); `test_two_jobs_back_to_back_one_idle_each` (jobs 1 and 2 on one slot: each ends with exactly one `("idle", jid)`, last; a stale `("pcm", 1, ...)` and `("cancel", 1)` sent during job 2 are dropped and job 2 still ends `done` with its own `media_s`).
- [ ] **Step 2: Run, expect FAIL.** `cd ask-video && python -m pytest -q tests/test_models.py tests/test_render.py` → `ModuleNotFoundError`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.** Full suite (the Task 9 import test now covers both modules).
- [ ] **Step 5: Commit.** `git add ask-video/video_service/models.py ask-video/video_service/render.py ask-video/tests/test_models.py ask-video/tests/test_render.py && git commit -m "ask-video: model-adapter seam (FlashHead Lite) and render-process job loop" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"`

---

### Task 12: Slot pool (admission, supervision) and the pinned PCM source

**Files:** Create `video_service/slots.py`, `video_service/pcm.py`. Test `tests/test_slots.py`, `tests/test_pcm.py`.

**Interfaces:**
- Consumes: `render.slot_main`; the message protocol of Task 11.
- Produces (`slots.py`): `WAIT_S = 2.0`, `STUCK_S = 120.0`, `RESTART_BACKOFF_S = 5.0`, `DRAIN_S = 10.0`, `SUPERVISE_S = 1.0`.
  - `class Slot`: `index`, `process`, `jobs`, `out`, `warm: bool`, `dead: bool`, `held_since: float | None`, `jid: int` (the current job tag), `send_lock: threading.Lock` (front side; every `jobs.send` goes through it, R73).
  - `def spawn_start(model_name, warm_source, env) -> Callable[[int], tuple]`: copies `env = dict(env)` once (a plain dict; `os.environ` does not pickle under spawn, **plan ruling R74**) and returns a function that, given an index, creates two `ctx.Pipe(duplex=False)` with `ctx = multiprocessing.get_context("spawn")`, starts `ctx.Process(target=render.slot_main, args=(index, model_name, warm_source, env, jobs_recv, out_send), daemon=True)` and returns `(process, jobs_send, out_recv)`.
  - `class SlotPool.__init__(self, n: int, start_process, clock=time.monotonic)`; `start()` starts `n` processes, one ready-listener per slot, and a supervisor thread (every `SUPERVISE_S`: a dead process → `warm=False`, `dead=True`. A held slot stays held: its handler gets `EOFError` and releases it. A dead slot is restarted with new pipes only when it is not held, at least `RESTART_BACKOFF_S` after death; **plan ruling R75**). When all slots are warm for the first time it logs `ready slots=%d load_warm_s=%.1f` (the G-CS marker).
  - `state() -> str`: never all warm yet → `not_ready`; any slot held longer than `STUCK_S` → `stuck`; no warm slot → `not_ready`; else `ok` (**plan ruling R52**: after the first full warm-up, `ok` while at least one slot is warm).
  - `acquire(timeout: float = WAIT_S) -> Slot | None`: FIFO by arrival; if `n` callers are already waiting, returns `None` at once; otherwise waits up to `timeout` for a free, warm, not-dead slot. Before handing it out it drains `out` with `poll(0)` (dropping leftovers), sets `slot.jid += 1` and `held_since`.
  - `release(slot, kill: bool = False)`: called by the handler after it has read `("idle", slot.jid)` (normal path), or with `kill=True` when that never came within `DRAIN_S` (terminates the process; the supervisor restarts it). Clears `held_since`, notifies waiters. `DRAIN_S` is the handler's bound for waiting on `idle` (Task 13).
  - `stop()`.
- Produces (`pcm.py`): `POLL_S = 0.2`, `STALL_S = 10.0`, `TIMEOUT = (2, 5)`; `urllib3.disable_warnings(InsecureRequestWarning)` at import.
  - `def read_fingerprint(path) -> str`: accepts a bare hex string or the line openssl prints (`sha256 Fingerprint=AA:BB:...`, text after `=`); strips whitespace and colons, lowercases; must be 64 hex, else `ValueError("bad fingerprint")`.
  - `class PinnedAdapter(HTTPAdapter)`: `__init__(self, fingerprint)`; `init_poolmanager(*a, **kw)` sets `kw["assert_fingerprint"] = fingerprint` (**plan ruling R70**). Requests use `verify=False`; the fingerprint is still asserted.
  - `class PcmError(Exception)`.
  - `class PcmSource.__init__(self, url, key, fingerprint, session=None, clock=time.monotonic, sleep=time.sleep)`: with `session=None` it builds `requests.Session()` and mounts `PinnedAdapter(fingerprint)` on `https://` (an injected session is used as given). `pull(self, speech_id, stop=lambda: False) -> Iterator[tuple[int | None, bytes, bool]]`: checks `stop()` before every poll and returns quietly when it is true; polls `GET url` with params `id`, `from=<k>`, header `X-Video-Key`, `timeout=TIMEOUT`, `verify=False`. 200 with an empty body (the speech job has no audio yet; `X-Sample-Rate` may be absent, **plan ruling R76**): no rate check; yields `(None, b"", True)` only when `X-Done: 1`, else polls again. 200 with a body: `rate = int(X-Sample-Rate)` in 8000..48000 (else `PcmError("bad_rate")`), even length, `k += len // 2`, `done = X-Done == "1"`; yields `(rate, bytes, done)`; ends after `done`. 404 → `PcmError("gone")`; other status or `RequestException` → `PcmError("request")`; no new samples for `STALL_S` → `PcmError("stall")`. Sleeps `POLL_S` between polls.

- [ ] **Step 1: Write failing tests.**
  - `test_slots.py` (fake `start_process` backed by threads that reply `ready` and echo jobs; a fake clock where time matters): `test_not_ready_until_all_warm_then_ready_log` (caplog `ready slots=3`); `test_fifo_order_and_busy_after_wait` (`timeout=0.2`); `test_waiters_capped_at_n` (n=1: one held, one waiting, a third gets `None` at once); `test_stuck_after_120s`; `test_dead_process_restarted_and_ok_while_one_warm`; `test_dead_held_slot_not_restarted_until_released`; `test_release_kill_terminates_then_restarts`; `test_acquire_drains_stale_and_bumps_jid`; `test_spawn_start_passes_plain_dict` (a fake `ctx` records `args[3]` is a `dict`, not `os.environ`).
  - `test_pcm.py` (fake session): `test_pull_sequence_and_done`; `test_header_params_and_verify_false` (`X-Video-Key == "SENTINEL_NOT_A_REAL_KEY_000"`, params `[("id", ...), ("from", "0")]`); `test_404_gone_and_request_error`; `test_stall_after_10s`; `test_bad_rate`; `test_read_fingerprint_formats` (bare, colon form, openssl line; 63 hex raises); `test_pinned_adapter_sets_assert_fingerprint` (the pool manager's `connection_pool_kw["assert_fingerprint"]`); `test_default_session_is_pinned` (`PcmSource(..., session=None).session.get_adapter("https://ask.test:8443/video-pcm")` is a `PinnedAdapter` with the fingerprint); `test_empty_body_without_rate_polls_again`; `test_done_with_no_audio_yields_none_rate`; `test_stop_ends_pull`.
- [ ] **Step 2: Run, expect FAIL.** `ModuleNotFoundError`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.** Full suite.
- [ ] **Step 5: Commit.** `git add ask-video/video_service/slots.py ask-video/video_service/pcm.py ask-video/tests/test_slots.py ask-video/tests/test_pcm.py && git commit -m "ask-video: FIFO slot pool with supervision, fingerprint-pinned PCM source" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"`

---

### Task 13: Worker HTTP app, startup guard, wsgi (T3)

**Files:** Create `video_service/app.py`, `video_service/wsgi.py`. Test `tests/test_app.py`.

**Interfaces:**
- Consumes: `SlotPool`, `PcmSource`, `load_identities`, `framing.frame`/`END`, `models.MODELS`.
- Produces:
  - `MAX_BODY = 1024`, `ID_RE = re.compile(r"[0-9a-f]{32}")`, `MIME = 'video/mp4; codecs="avc1.4D401F, mp4a.40.2"'`, `FIRST_WAIT_S = 30.0`.
  - `def create_app(pool, identities: dict, key: str, pcm_factory, clock=time.monotonic) -> Flask` with `Flask(__name__, static_folder=None)` and `Cache-Control: no-store` on every response.
  - `GET /healthz` (no key): `ok` → `200 b"ok"`; `not_ready` → `503 {"error":"not_ready"}`; `stuck` → `503 {"error":"stuck"}`.
  - `POST /v1/stream`, error order 401 → 400 → 503 `not_ready` → 503 `busy` → 500 `failed`: key via `hmac.compare_digest`; body ≤ 1024 bytes, JSON object with keys exactly `{"speech_id", "identity"}`, `ID_RE` full match, identity registered; `pool.state() == "not_ready"` → 503; `pool.acquire()` is `None` → 503 `busy`. Then, with the slot's `jid`, it sends `("start", jid, source)` and starts a feeder thread that owns a stop `threading.Event`: it relays `pcm.pull(speech_id, stop=event.is_set)` as `("pcm", jid, rate, bytes)` (an empty yield is not sent) and `("end", jid)` when done; a `PcmError` sends `("cancel", jid)`. Every `jobs.send` (feeder and request thread) holds `slot.send_lock` (R73). The request thread reads `out` with `out.poll(0.5)`, **dropping any message whose `jid` differs**, until it has `init` and the first `frag`.
    - **Endings before media (plan ruling R77).** An `error` or `idle` for this `jid`, or `EOFError`, ends the wait at once (no waiting out `FIRST_WAIT_S`). The handler then: reads on until `("idle", jid)` (skipped if already seen; bounded by `DRAIN_S`; `EOFError` ends it), sets the feeder's stop event and joins it (timeout 6 s), calls `pool.release(slot, kill=<idle not seen>)`, and returns `500 {"error":"failed"}`. A healthy process that sent `idle` is never killed. `FIRST_WAIT_S` only bounds a silent render process: the handler then sends `("cancel", jid)` and follows the same steps.
  - Success: `200 application/octet-stream`, `direct_passthrough=True`, headers `X-Video-Format: fmp4_framed`, `X-Chunk-Ms: 1000`, `X-Video-Mime: <MIME>`. The body generator yields `frame(init)`, `frame(first)`, then `frame(frag)` per message (other `jid`s dropped); `done` yields `END` and marks the stream complete; `error`, `idle` before `done`, or `EOFError` return without `END`. Cleanup runs once, from `call_on_close`: set the feeder's stop event; if not complete, send `("cancel", jid)` (errors ignored); read `out` until `("idle", jid)` (bounded by `DRAIN_S`; `EOFError` ends it); join the feeder (timeout 6 s) **before** `pool.release(slot, kill=<idle not seen>)` (**plan ruling R78**: no feeder outlives its job, and the `jid` tag makes any late message harmless); then one log line `stream status=%d media_s=%.2f first_ms=%d prepare_ms=%d speed=%.2f slot=%d complete=%d` (zeros when unknown). Errors before media log the same line with their status. No id, identity, audio or key is ever logged.
  - `GET /v1/idle?identity=<name>` (key): 401; unknown → `404 {"error":"unknown"}`; no idle → `404 {"error":"no_idle"}`; else the bytes as `video/mp4`.
  - `def build(env, model_factory=None, gpu_count=None, start_process=None, pcm_factory=None) -> Flask` raises `RuntimeError` with these messages, checked in this order: `VIDEO_KEY_FILE is not set or not a file`; `VIDEO_KEY_FILE contents are too short` (< 32 after strip); `IDENTITY_DIR holds no valid identity`; `VIDEO_SLOTS must be 1, 2 or 3`; `VIDEO_MODEL must be one of flashhead-lite` (skipped when `model_factory` is given); `ASK_PCM_URL must match https://<host>:8443/video-pcm` (regex `^https://[^/\s]+:8443/video-pcm$`); `ASK_PCM_FINGERPRINT_FILE is missing or invalid`; `HF_HUB_OFFLINE must be 1`; `FLASHHEAD_LOSSY_ACCEL must not be set` (**plan ruling R58**); `CUDA_VISIBLE_DEVICES must be exactly one numeric GPU index`; `exactly one visible GPU is required` (default `gpu_count` counts the lines of `nvidia-smi --query-gpu=index --format=csv,noheader`). Then `SlotPool(n, start_process or spawn_start(model, identities[first sorted].source, env))`, `pool.start()`, `create_app(...)`.
  - `wsgi.py`: `logging.basicConfig(level=logging.INFO)`; `app = build(os.environ)`; a comment that gunicorn must never run with `--preload`.

- [ ] **Step 1: Write failing tests** (pool backed by `render.slot_main` in threads with `FakeModel` and `FakeMuxer`; fake PCM source scripted per test; key `SENTINEL_NOT_A_REAL_KEY_000`):
  - `test_healthz_states`; `test_error_order` (bad key with a bad body → 401; bad body when not ready → 400; not ready → 503 `not_ready`; all slots held and waiters full → 503 `busy`);
  - `test_body_rules` (parametrized: extra key, a `text` key, an `audio` key, uppercase id, 31-hex id, unknown identity, 1025 bytes, non-JSON, JSON list → 400);
  - `test_no_route_accepts_text_or_audio` (`{(r.rule, tuple(sorted(r.methods - {"HEAD", "OPTIONS"}))) for r in app.url_map.iter_rules()} == {("/healthz", ("GET",)), ("/v1/stream", ("POST",)), ("/v1/idle", ("GET",))}`);
  - `test_stream_framing_init_first_end_marker` (1.0 s then done → first frame `b"INIT"`, then `b"FRAG"`s, last 4 bytes zero; headers exact);
  - `test_failure_before_media_is_json_500` (PCM `gone` at once → `500` within 2 s; the same render thread serves the next stream, with no kill or restart) and `test_failure_after_media_has_no_end_marker` (`fail_at=1` with 3 s audio);
  - `test_two_streams_back_to_back_on_one_slot` (`VIDEO_SLOTS=1`: two sequential streams both end with `END`; the second body contains nothing from the first);
  - `test_feeder_stopped_before_release` (after a disconnect, the job's feeder thread is no longer alive when the next `acquire` returns the slot);
  - `test_disconnect_frees_slot_within_one_fragment` (close after the first frames; `pool.acquire(timeout=2)` succeeds);
  - `test_idle_route`;
  - `test_logs_never_contain_id_audio_or_key` (caplog has neither the speech id nor the key);
  - `test_build_refusals` (parametrized over each message above, including `FLASHHEAD_LOSSY_ACCEL=1`, `HF_HUB_OFFLINE` unset, `CUDA_VISIBLE_DEVICES=0,1`, `gpu_count=lambda: 2`, `ASK_PCM_URL=http://ask.test:8443/video-pcm`, `VIDEO_SLOTS=4`, `VIDEO_MODEL=flashhead-pro`).
- [ ] **Step 2: Run, expect FAIL.** `ModuleNotFoundError: No module named 'video_service.app'`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.** Full suite.
- [ ] **Step 5: Commit.** `git add ask-video/video_service/app.py ask-video/video_service/wsgi.py ask-video/tests/test_app.py && git commit -m "ask-video: worker HTTP API, startup guard, wsgi (T3)" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"`

---

### Task 14: Idle-loop renderer

**Files:** Create `tools/make_idle.py`. Test `tests/test_make_idle.py`.

**Interfaces:**
- Consumes: `models.make_model`, `identity` layout.
- Produces: `def main(argv=None, model_factory=None, run=subprocess.run) -> int`; CLI `make_idle.py --identity-dir DIR --name NAME [--seconds 3] [--model flashhead-lite]`. Like `mux_check.py`, it inserts `str(Path(__file__).resolve().parents[1])` at `sys.path[0]` before importing `video_service`.
  - Refuses (exit 2, `refused: identity dir must be outside the repository`) when `DIR` resolves inside the repository (`REPO_ROOT = Path(__file__).resolve().parents[2]`).
  - Loads the model with `os.environ`, `begin(<dir>/<name>/source.png)`, renders zero slices until `round(seconds * fps)` frames exist, and keeps exactly that many. Sequence = `frames + frames[-2:0:-1]` (forward then reverse, endpoints not repeated).
  - Encodes by piping raw RGB into `ffmpeg -hide_banner -loglevel error -y -f rawvideo -pix_fmt rgb24 -s <W>x<H> -r <fps> -i pipe:0 -an -vf scale=512:512:flags=bicubic,setsar=1 -c:v libx264 -profile:v main -level:v 3.1 -pix_fmt yuv420p -crf <crf> -movflags +faststart <tmp>`, with `crf` 23, then 27, 31, 35 while the file exceeds 1 048 576 bytes; still too big → exit 1 `idle loop over 1 MB`.
  - `<tmp>` lives in the identity folder; `os.replace` onto `idle.mp4`; mode 600. `SHA256SUMS` keeps its other lines and gains or replaces the `idle.mp4` line; mode 600.
  - Prints only `idle.mp4 <bytes> bytes, <n> frames`.

- [ ] **Step 1: Write failing tests** (`FakeModel`; a fake `ffmpeg` on `PATH` that records stdin length and its argv and writes `$FAKE_BYTES` bytes to its last argument): `test_make_idle_forward_reverse_and_sums` (3 s at 25 fps → 148 frames, stdin length `148 * 48 * 64 * 3`; `SHA256SUMS` lists `source.png` and the new `idle.mp4` hash); `test_crf_retry_then_fail` (2 MB every time → exit 1, crf sequence `23, 27, 31, 35`); `test_refuses_repo_path`; `test_modes_600`.
- [ ] **Step 2: Run, expect FAIL.** `make_idle.py` not found.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.** Full suite.
- [ ] **Step 5: Commit.** `git add ask-video/tools/make_idle.py ask-video/tests/test_make_idle.py && git commit -m "ask-video: idle-loop renderer (forward plus reverse, under 1 MB)" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"`

---

### Task 15: Deploy files, `HOST.md` and the lock (blocked on I-1)

**Files:** Create `deploy/install.sh`, `deploy/ask-video.service.template`, `deploy/smoke.sh`, `deploy/pack.sh` (scripts `#!/usr/bin/env bash`, `set -euo pipefail`, mode 755), `README.md`, `HOST.md`, `requirements.lock.txt`, `requirements-svc.txt`. Test `tests/test_deploy.py`. Modify `tests/test_bench_scripts.py`: in `test_bench_has_no_ip_literals_or_secrets` only, the IP pattern becomes `(?<!==)\b\d{1,3}(\.\d{1,3}){3}\b` (version pins such as `opencv-python==4.11.0.86` are not addresses); nothing else in that file changes.

**Interfaces:**
- Consumes: I-1 files; `ask-voice/deploy/*` and `ask-voice/tests/test_deploy.py` as the pattern (read; do not modify).
- Produces:
  - `requirements-svc.txt`: `flask>=3.0,<4`, `gunicorn>=22,<24`, `requests>=2.31`, `soxr>=0.3`.
  - `requirements.lock.txt`: first line `# frozen from the B0 FlashHead environment (host_facts.sh, 2026-12-20)`, then only the lines of `requirements-flashhead.lock.txt` matching `^[A-Za-z0-9_.-]+==\S+$`, in their original order (**plan ruling R67**). If the hand-back lock lacks `soxr==` or `librosa==`, stop and ask.
  - `ask-video.service.template`, exactly:

    ```
    [Unit]
    Description=ask-video talking-head worker (Ask the instructor, Phase 3)
    After=network-online.target
    Wants=network-online.target
    StartLimitIntervalSec=300
    StartLimitBurst=5

    [Service]
    Type=simple
    User=ubuntu
    WorkingDirectory=/mnt/video/current
    Environment=CUDA_VISIBLE_DEVICES=0 HF_HUB_OFFLINE=1 VIDEO_MODEL=flashhead-lite VIDEO_SLOTS=@SLOTS@ VIDEO_BIND=@BIND@ ASK_PCM_URL=@PCM_URL@ PYTHONUNBUFFERED=1
    Environment=VIDEO_KEY_FILE=/mnt/video/secrets/video.key ASK_PCM_FINGERPRINT_FILE=/mnt/video/secrets/ask-cert.sha256 IDENTITY_DIR=/mnt/video/identities FLASHHEAD_REPO=/mnt/video/models/SoulX-FlashHead
    ExecStart=/mnt/video/envs/ask-video/bin/gunicorn --workers 1 --threads 8 --timeout 120 --certfile /mnt/video/tls/cert.pem --keyfile /mnt/video/tls/key.pem --bind ${VIDEO_BIND} video_service.wsgi:app
    Restart=on-failure
    RestartSec=5

    [Install]
    WantedBy=multi-user.target
    ```

  - `install.sh` (run by the owner; never enables, starts, stops or restarts anything): `ROOT=${ASK_VIDEO_ROOT:-/mnt/video}`, `UNIT_DIR=${ASK_VIDEO_UNIT_DIR:-/etc/systemd/system}`. Refuses without a TTY, as root, or as any user but `ubuntu` (exit 2). Args `--sha <hex7-40> --archive <tar> --bind <ipv4>:8460 --pcm-url https://<ipv4>:8443/video-pcm --slots <1-3> --conda <path> --src-env <path> [--force-busy-gpu]`, validated as in `ask-voice/deploy/install.sh` (octets ≤ 255), and the archive's `.sha256` must check. GPU guard: `nvidia-smi --query-gpu=index,name,memory.used,memory.total --format=csv,noheader` must print exactly one line; more than 2048 MiB used → exit 2 unless `--force-busy-gpu`. Prints the plan, asks `Type yes to continue:`. Then, each step printing `ok:` or `unchanged:`:
    1. directories `identities`, `identities/reuben`, `secrets`, `tls` (700), `releases`, `envs` (755);
    2. extract to `releases/<sha>` via a temporary folder, requiring `ask-video/video_service/app.py`;
    3. a `# PLACEHOLDER` lock → exit 3;
    4. environment (**plan ruling R56**): if `envs/ask-video/bin/python` is missing, `"$conda" create -y -p "$ROOT/envs/ask-video" --clone "$src_env"`; then `pip install -r requirements-svc.txt` when the sha256 of the svc file and the lock differs from `envs/ask-video/.installed`; then `pip freeze` must contain lines starting `torch==2.7.1`, `flash_attn==2.8.0.post2`, `numpy==1.26.4`, `mediapipe==0.10.15`, `opencv-python==4.11.0.86` and `xfuser==0.4.5`, else exit 3 `missing pin <pin>`;
    5. `current` → `releases/<sha>/ask-video`;
    6. TLS when both files are absent (a half pair → exit 2): `openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 825 -subj /CN=ask-video -addext "subjectAltName=IP:$bind_ip"` under `umask 077`, key 600, cert 644 (R69: no loopback SAN);
    7. render the unit with `sed` for `@SLOTS@`, `@BIND@`, `@PCM_URL@`; show the diff; a second `yes`; `sudo install -m 644` and `sudo systemctl daemon-reload`.
    It never overwrites keys, certificates, identities or the environment. It ends with a `Next steps (you run these)` block naming O3-O8.
  - `smoke.sh --bind <ipv4>:8460` (TTY and `yes` required): `curl --cacert /mnt/video/tls/cert.pem https://<bind>/healthz` must print `ok`; fetches `/v1/idle?identity=reuben` with the key passed as `-H @<mode-600 temp header file>` (never in argv) into a mode-600 temp file; prints `idle: <codec> <bytes> bytes` from `ffprobe -v error -select_streams v:0 -show_entries stream=codec_name -of csv=p=0` (expect `h264`, ≤ 1048576); deletes the temp files; prints `gpu processes: <n>` (the line count of `nvidia-smi --query-compute-apps=pid,used_memory --format=csv,noheader`) followed by those lines.
  - `pack.sh <sha>`: `git archive --format=tar -o .claude/ask-video-work/ask-video-<sha>.tar <sha> ask-video` and a `.sha256` beside it; prints the tar path.
  - `HOST.md` with exactly these headings and facts: `## Host` (g6e.xlarge, us-west-2, Ubuntu 22.04 DLAMI, user `ubuntu`, driver, GPU and CUDA from `host-facts.txt`); `## Model` (FlashHead Lite, `VIDEO_SLOTS=3`, the FlashHead commit from `flashhead-commit`, `tgt_fps` = the `fps` of the B0 `flashhead/lite` stream records, `FLASHHEAD_LOSSY_ACCEL` unset); `## B0 numbers` (the spec 7.1 Lite rows; peak VRAM per process = the maximum `peak_vram_mib` over the `flashhead/lite` c3 records; the encoder records' `cpu_pct_per_stream` and `realtime` per concurrency); `## Environment` (the six pins; "Not pinned by pip:" followed by the names of the dropped lock lines); `## Layout` (paths, port 8460, secret file names, no values); `## Cold start` with the single line `cold-start: pending` (filled by Task 22).
  - `README.md`: purpose, layout, the OWNER-RUN order (pointer to this plan's W3), rollback, and the literal phrases `Claude never runs install.sh`, `never put the photo, the idle loop or the key in git`.

- [ ] **Step 1: Write failing tests** in `test_deploy.py` (fake `nvidia-smi`, `conda`, `pip`, `sudo`, `systemctl`, `openssl` on `PATH`; `ASK_VIDEO_ROOT`/`ASK_VIDEO_UNIT_DIR` in `tmp_path`; TTY handling copied from `ask-voice/tests/test_deploy.py`): `test_install_refuses_without_tty`; `test_install_requires_ubuntu_not_root`; `test_install_validates_args` (parametrized: bind port 8450, a hostname bind, octet 256, `--pcm-url http://...`, pcm port 8444, `--slots 4`, `--sha XYZ`); `test_install_layout_idempotent_never_overwrites_secrets` (existing `secrets/video.key`, the TLS pair and `identities/reuben/source.png` keep bytes and mtime over two runs); `test_install_clones_env_once_and_checks_pins` (one `create -y -p ... --clone ...` over two runs; a freeze missing `xfuser==0.4.5` → exit 3 `missing pin xfuser==0.4.5`); `test_install_gpu_guard` (two lines → 2; 30000 MiB used → 2); `test_install_never_starts_unit` (the `systemctl` log holds only `daemon-reload`); `test_unit_template_exact_values`; `test_smoke_keeps_key_out_of_argv` (also asserts the output lines `healthz: ok`, `idle: h264 <n> bytes` and `gpu processes: <n>`); (loopback literals are caught by the bench IP scan, not a separate test); `test_lock_only_pinned_lines_and_required_pins` (every non-comment line has `==`; the six pins plus `soxr==` and `librosa==`); `test_host_md_required_facts` (contains `FlashHead Lite`, `VIDEO_SLOTS=3`, `tgt_fps`, `cold-start: pending`; no match for `(?<!==)\b\d{1,3}(\.\d{1,3}){3}\b`); `test_readme_warnings`.
- [ ] **Step 2: Run, expect FAIL.** The scripts are missing.
- [ ] **Step 3: Implement** (`chmod 755` the scripts; `git add` keeps the mode). Before committing, check the hand-back-derived files for hostnames, IPs and tokens (`grep -nE "(^|[^=0-9.])[0-9]{1,3}(\.[0-9]{1,3}){3}\b|ip-[0-9]|hf_[A-Za-z0-9]{20,}" ask-video/HOST.md ask-video/requirements.lock.txt` prints nothing).
- [ ] **Step 4: Run, expect PASS.** Full suite.
- [ ] **Step 5: Commit.** `git add ask-video/deploy/install.sh ask-video/deploy/ask-video.service.template ask-video/deploy/smoke.sh ask-video/deploy/pack.sh ask-video/README.md ask-video/HOST.md ask-video/requirements.lock.txt ask-video/requirements-svc.txt ask-video/tests/test_deploy.py ask-video/tests/test_bench_scripts.py && git commit -m "ask-video: install, unit, smoke and pack scripts; HOST.md and lock from B0" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"`

---

# Wave W2b: ask service (T1)

Test command: `cd ask-instructor && python -m pytest -q`.

### Task 16: Voice hooks for video (listener, PCM view, ready time)

**Files:** Modify `ask-instructor/ask_service/voice.py`. Test `ask-instructor/tests/test_voice.py` (append).

**Interfaces (Produces):**
- **Shared, not copied (plan ruling R79).** Extract `class _HealthCache` from `SpeechClient` (fields `_lock`, `_healthy`, `_checked`, `_in_flight`, attributes `base`, `cert_path`, `session`, `clock`, `spawn`; methods `healthy()` and `refresh()` exactly as today); `SpeechClient` inherits it with no behaviour change. Generalise `_Frames(resp, max_frame=MAX_FRAME_BYTES, even=True, error=SpeechError)`: an odd length is rejected only when `even`; a zero length sets `complete = True` (attribute, default False); errors are raised as `error(...)` with the existing codes. Add `abort()`, which only closes the response (`_close_resp()`), never `self._gen.close()`, so another thread may call it while the generator runs; `close()` is unchanged. Task 17 reuses both.
- `Job.ready_at: float | None = None`, set to `self.clock()` wherever `ms_first_chunk` is first set (the start-ready branch of `render_next` and the `samples > 0` branch of `_finalize_locked`).
- `@dataclass(frozen=True) class PcmView: pcm: bytes; rate: int | None; samples: int; done: bool; audio_ms: int; body_words: int | None; ready_at: float | None; created: float`.
- `VoiceService.listener = None` (instance attribute set in `__init__`); `def view(self, speech_id: str, start: int = 0) -> PcmView | None` under the voice lock; `None` when the job is missing or `not 0 <= start <= samples`. No invite check (internal; the caller is `VideoService`).
- `_notify(self, name, *args)`: no-op when `listener` is `None`; otherwise calls `getattr(listener, name)(*args)` and turns any exception into `log.warning("video listener failed: %s", type(exc).__name__)`.
- `render_next`: right after `job.rendering = True` (still under the lock) → `self._notify("render_started", job.speech_id, job.created)` (the video job measures `ms_first_frame` from the speech job's creation, spec 8.7).
- `_finalize_locked`: right after `job.rendering = False`, before either log-write branch → `self._notify("voice_final", job.speech_id, job.samples > 0)`.
- Lock rule (**plan ruling R59**): listener methods run under the voice lock and may take the video lock; they never call back into `VoiceService` and never run a reader inline. `view()` must never be called while holding the video lock or from inside a listener callback.

- [ ] **Step 1: Write failing tests** (reuse the module's existing fakes): `test_listener_none_keeps_phase2_behaviour`; `test_render_started_called_once_per_render`; `test_voice_final_reports_audio_flag` (`ok` → True; `render_failed` before audio → False; a queued job `superseded` → False); `test_listener_exception_never_breaks_voice` (a raising listener; the job still ends `ok`; one warning without the message text); `test_view_bounds_and_fields` (`ready_at` set when 2000 ms is held; `start > samples` → None; `created` equals the job's); `test_frames_options_and_abort` (`even=False` accepts an odd frame; `max_frame` enforced; zero length sets `complete`; `abort()` from a second thread while the first is blocked in `next()` closes the response without `ValueError`); `test_speech_client_health_unchanged` (the existing health tests pass against the extracted base).
- [ ] **Step 2: Run, expect FAIL.** `AttributeError: 'VoiceService' object has no attribute 'view'`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.** The full ask suite (all existing voice tests unchanged).
- [ ] **Step 5: Commit.** `git add ask-instructor/ask_service/voice.py ask-instructor/tests/test_voice.py && git commit -m "ask voice: listener hooks and PCM view for the video module" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"`

---

### Task 17: `ask_service/video.py`: client, jobs, start rule, deadlines, `build_video`

**Files:** Create `ask-instructor/ask_service/video.py`. Test `ask-instructor/tests/test_video.py`.

**Interfaces:**
- Consumes: `PcmView`, `VoiceService.view`/`listener`/`available_for`, `voice._HealthCache`, `voice._Frames` (R79); `LogDB.update_video`; `Settings.video`/`video_url`.
- Produces: constants `IDENTITY = "reuben"`, `HEALTH_TTL = 5.0`, `HEALTH_TIMEOUT = 2`, `STREAM_TIMEOUT = (2, 10)`, `BUSY_RETRY_S = 0.3`, `STORE_MAX = 8`, `STORE_TTL = 600.0`, `MAX_JOB_BYTES = 8 * 1024 * 1024`, `MAX_FRAME = 2 * 1024 * 1024`, `VIDEO_THREADS = 4`, `SLOW_START_S = 5.0`, `JOB_TIMEOUT_S = 90.0`, `START_MIN_MS = 3000`, `START_PAD_MS = 1000`, `MS_PER_WORD = 420`, `CHUNK_MS = 1000`, `IDLE_MAX = 1_048_576`, `IDLE_RETRY_S = 30.0`, `SWEEP_S = 0.25`, `KEY_MIN = 32`.
  - `class VideoError(Exception)`.
  - `class VideoClient.__init__(self, base_url, key, cert_path, session=None, clock=time.monotonic, spawn=None, sleep=time.sleep)`: subclasses `voice._HealthCache` (health on `/healthz`; no copied code). `stream(speech_id) -> tuple[str, _Frames]`: POST `/v1/stream` with JSON `{"speech_id": ..., "identity": IDENTITY}`, header `X-Video-Key`, `timeout=STREAM_TIMEOUT`, `verify=str(cert_path)`, `stream=True`; a 503 is closed and retried once after `BUSY_RETRY_S`; a second 503 → `VideoError("busy")`; anything but 200 with `Content-Type` starting `application/octet-stream` and `X-Video-Format: fmp4_framed` → `VideoError("bad_response")`; request exceptions → `VideoError("request")`. Returns `(X-Video-Mime, voice._Frames(resp, max_frame=MAX_FRAME, even=False, error=VideoError))`. `idle() -> bytes | None`: GET `/v1/idle?identity=reuben`, 200 and ≤ `IDLE_MAX` → bytes, else `None`.
  - `@dataclass class VideoJob`: `speech_id`, `invite_name`, `row_id`, `created`, `speech_created`, `state` (`planned`/`streaming`/`final`), `status: str | None`, `chunks: list[bytes]`, `size`, `mime`, `ready`, `ready_at`, `started_at`, `first_at`, `frag_at: list[float]`, `played`, `fallback`, `frames`.
  - `class VideoService.__init__(self, mode, client, voice, logdb, key, clock=time.monotonic, schedule=None)`; `key` is the `video.key` value used to check `/video-pcm`.
    - `enabled_for(invite)`: `mode == "1"` or (`"owner"` and the owner role). `available_for(invite)`: enabled, `voice.available_for(invite)` and `client.healthy()`.
    - `decide(invite, requested, voice_status) -> str | None`, in this order: not enabled → `off_setting`; not requested → `not_requested`; `voice_status is not None` → `no_voice`; not healthy → `unhealthy`; store has no room → `busy`; else `None`.
    - `plan(invite, row_id, speech_id) -> bool`: earlier non-final jobs of the same invite end `superseded` (stream closed); adds a `planned` job (evicting a final job when full); `False` when full.
    - `render_started(speech_id, created)` (listener, under the voice lock): a `planned` job becomes `streaming` with `started_at = clock()` and `speech_created = created`. **Active readers** = jobs counted by `render_started` whose `_read` has not yet returned (incremented here under the video lock, decremented in `_read`'s `finally`). If `VIDEO_THREADS` are active the job ends `busy`; otherwise `_read(job)` is handed to `schedule`, which must defer (default `ThreadPoolExecutor(VIDEO_THREADS).submit`); `_read` never runs inside the listener (**plan ruling R80**).
    - `voice_final(speech_id, has_audio)` (listener): a non-final job holding no media fragment ends `no_voice` when `has_audio` is False.
    - `_read(job)`: `client.stream`; the first frame is chunk 0 (init); each later frame is appended with `frag_at`. For each fragment it first fetches `voice.view(speech_id)` holding no lock of its own (it runs on an executor thread, never under the voice lock), then takes the video lock, appends and evaluates the start rule. Lock order (R59): voice → video allowed; video → voice never. The end marker → `ok`; the size cap → `partial`; `VideoError("busy")` before media → `busy`; any other error → `partial` with media, `render_failed` without. A job already final makes the reader close and return.
    - Start rule: `media_ms = (len(chunks) − 1) * CHUNK_MS`; `s` = `(n_media − 1) / (frag_at[-1] − frag_at[0])` with at least two media fragments and a positive time span, else 1.0 (a zero or negative span, possible with a coarse clock, counts as 1.0; **plan ruling R81**); `L = view.audio_ms` when `view.done`, else `max(view.audio_ms, (view.body_words or 0) * MS_PER_WORD)`; ready when `media_ms >= max(START_MIN_MS, ceil(L * (1 − s)) + START_PAD_MS)`, or the stream ended with media. `ready_at` is set once.
    - `sweep()`: views are fetched outside the video lock; a `streaming` job with no media fragment and `now − view.ready_at >= SLOW_START_S` → `slow_start`; any non-final job with `now − created >= JOB_TIMEOUT_S` → `timeout` (chunks kept).
    - `_finalize_locked(job, status)`: no-op when final; sets the status, calls `frames.abort()` inside `try`/`except Exception: pass` (**plan ruling R61**: only the response is closed; the reader exits at its next read return, at most the 10 s read timeout); writes `update_video(row_id, video_status=status, ms_first_frame=..., video_chunks=...)` in `try`/`except` (a warning on failure), where `ms_first_frame = int((first_at − speech_created) * 1000)` or `None` (spec 8.7: from speech job creation; **plan ruling R60**) and `video_chunks = max(0, len(chunks) − 1)`; logs `video job tag=%s status=%s chunks=%d first_ms=%s start_to_ready_ms=%s speed=%s underrun_free=%s` (**plan ruling R68**). Definitions: `tag` = the first 8 hex of `sha256(row_id)` (the probe computes it from the answer's `id`; neither the row id nor the speech id is logged, **plan ruling R82**); `first_ms` = `ms_first_frame`; `start_to_ready_ms` = `(ready_at − started_at) * 1000`, `-` when never ready; `speed` = `s` as in the start rule, two decimals, `-` with fewer than two media fragments; `underrun_free` = 1 when every media fragment `k` (0-based) arriving after `ready_at` satisfies `arrival + 0.5 ≤ ready_at + k`, else 0, `-` when never ready.
    - `status(speech_id, invite_name, played=None, fb=None) -> dict | None`: wrong invite or unknown → `None`; `played` in (1, 2) and first → `update_video(video_played=)`; `fb` in (`wait`, `media_error`) and first → `update_video(video_fallback=)`. Returns `{"state": s, "chunks": len(chunks), "chunk_ms": 1000, "mime": mime, "done": state == "final"}` where `s` is `ready` when `ready` or (final with media), `off` when final without media, else `pending`.
    - `chunks(speech_id, invite_name, k, n) -> bytes | None` when `0 <= k < n <= len(chunks)` and the invite matches.
    - `pcm(speech_id, start) -> PcmView | None`: only for a `streaming` job (checked under the video lock), then `voice.view(speech_id, start)` outside it.
    - `idle_for(invite) -> bytes | None`: `None` unless enabled; cached bytes, else `client.idle()` at most every `IDLE_RETRY_S`, cached for the process lifetime once fetched (**plan ruling R63**).
    - `start()`: the executor, a daemon watchdog calling `sweep()` every `SWEEP_S`, an idle prefetch thread, `client.healthy()`.
  - `def build_video(settings, voice, logdb, key_path=None, cert_path=None) -> VideoService | None`: `settings.video == "0"` → `None`; then, each logging `video disabled: <reason>` and returning `None`: `voice is off`, `video_url must start with https://`, `key file video.key is missing`, `key file video.key is too short`, `cert file cert.pem is missing` (defaults `<data>/video.key`, `<data>/video/cert.pem`). On success it sets `voice.listener = service`.

- [ ] **Step 1: Write failing tests** (fake clock; `FakeVoice` with scripted `PcmView`s and `available_for`; `FakeClient` with `healthy`, scripted `stream` frames or exception, `idle` bytes; `MemLog`; a **deferring** `schedule` that appends callables to a list the test runs later, outside any listener call):
  - `test_eligibility_matrix` (parametrized over mode `0`/`owner`/`1` × role × requested × `voice_status` `None`/`"busy"` × healthy);
  - `test_plan_supersedes_same_invite_only`;
  - `test_start_rule_fake_clock` (`L = 20000` ms, done; fragments every 1.25 s, `s = 0.8` → need 5000 ms: not ready at 4 media fragments, ready at 5; fragments every 0.5 s → the 3000 ms floor applies, ready at 3; two fragments with the same timestamp → `s = 1.0`, no `ZeroDivisionError`);
  - `test_slow_start_and_timeout_by_sweep`;
  - `test_final_status_never_overwritten` (`partial` then a sweep timeout; `superseded` then a late end marker);
  - `test_partial_render_failed_and_busy`;
  - `test_size_cap_partial`;
  - `test_no_voice_when_speech_ends_without_audio` (planned and streaming);
  - `test_reader_threads_capped_busy` (the deferring schedule holds 4 unrun readers, so 4 are active → the 5th `render_started` is `busy`; after running one reader to completion, a 6th is accepted);
  - `test_finalize_swallows_close_errors` (a `frames.abort()` that raises still records the status);
  - `test_ms_first_frame_from_speech_created`;
  - `test_status_chunks_bounds_and_first_wins` (p 1 then 2 keeps 1; fb `wait` then `media_error` keeps `wait`; wrong invite → None; `k == n` → None);
  - `test_pcm_only_for_streaming_jobs` (planned, final and unknown → None);
  - `test_log_line_has_no_ids` (caplog has neither the speech id nor the row id; it has `tag=` equal to `sha256(row_id)[:8]`, and every field as defined);
  - `test_client_stream_retry_and_framing` (503 then 200; framed body; `X-Video-Key`; `verify` is the cert path; `timeout == (2, 10)`);
  - `test_idle_cache_and_retry_interval`;
  - `test_build_video_refusals` (each reason → None plus its error line; success sets `voice.listener`);
  - `test_real_voice_integration_no_deadlock` (the real `VoiceService` with the existing fake speech and its real render thread, plus the real `VideoService` with its **default `ThreadPoolExecutor`** and watchdog; the fake client's `stream` polls `service.pcm()` from a separate thread while the speech render runs, yielding frames as samples grow; three answers from three invites go planned → streaming → ready → `ok` within 10 s, with `status()` called in a loop from another thread throughout).
- [ ] **Step 2: Run, expect FAIL.** `ModuleNotFoundError: No module named 'ask_service.video'`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.** Full ask suite.
- [ ] **Step 5: Commit.** `git add ask-instructor/ask_service/video.py ask-instructor/tests/test_video.py && git commit -m "ask: video jobs, worker client, start rule, deadlines and build_video" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"`

---

### Task 18: Routes and startup wiring

**Files:** Modify `ask-instructor/ask_service/app.py`, `ask-instructor/ask_service/wsgi.py`. Test `ask-instructor/tests/test_app.py`.

**Interfaces:**
- Consumes: `VideoService`, `build_video`.
- Produces:
  - `Deps.video: object | None = None` (after `voice`).
  - `/me`: adds `"video": video_ok`, always present (**plan ruling R62**), computed like `voice_ok` (exceptions → False with a warning).
  - `/answer`: `"video"` present and not a bool → 400 `failed`; `video_status = "off_setting"` when `deps.video is None`, else `deps.video.decide(inv, data.get("video") is True, voice_status)` (an exception → `"unhealthy"`); passed to `logdb.add(..., video_status=video_status)`. After the speech submit, **only when `video_status is None`** (**plan ruling R83**; a recorded `off_setting`, `not_requested`, `no_voice`, `unhealthy` or `busy` is never overwritten): `speech_id is None` → `update_video(row_id, video_status="no_voice")`; else `planned = deps.video.plan(inv, row_id, speech_id)` inside `try`/`except Exception` (an exception logs `video plan failed: <ExcName>` and counts as `False`, so it can never turn the answer into a 502); `planned` → `response["video"] = True`; not planned → `update_video(row_id, video_status="busy")`. Each `update_video` is in `try`/`except`.
  - `GET /video`: no `X-Ask-Key` → 401; no invite or `deps.video is None` → 404 `gone`. `idle=1` → `idle_for(inv)` bytes as `video/mp4`, else 404 `gone`. `id` must fully match `[0-9a-f]{32}`, else 404. `from` and `to` together (each `(0|[1-9][0-9]{0,5})`) → `chunks(...)` as `video/mp4` or 404 `gone`; only one of them → 404. Otherwise `status(id, inv.name, p→1|2|None, fb→"wait"|"media_error"|None)` as JSON, or 404 `gone`.
  - `GET /video-pcm`: `deps.video is None` → 404 `gone`; `X-Video-Key` missing or unequal (`hmac.compare_digest` against `deps.video.key`) → `401 {"error":"unauthorized"}`; `X-Ask-Key` plays no part. `id` as above and `from` matching `(0|[1-9][0-9]{0,11})` (the `/speech` pattern), else 404. `pcm(id, from)` → `application/octet-stream` with `X-Samples` and `X-Done: 1|0`, plus `X-Sample-Rate` only when `view.rate` is not `None`; before the first speech frame (`rate is None`) the body is empty and `X-Sample-Rate` is absent (R76); `None` → 404 `gone`.
  - `wsgi.py`: `video = build_video(settings, voice, logdb)`; `Deps(..., video=video)`; after the voice start, `if _deps.video is not None: _deps.video.start()`.

- [ ] **Step 1: Write failing tests.** Update the existing exact `/me` dicts with `"video": False` (spec 16). Append: `test_me_video_flag`; `test_answer_video_field_validation`; `test_answer_plans_video_and_logs` (fake voice and video: `video: true`; voice not eligible → `no_voice` logged; `deps.video None` → `off_setting`); `test_video_routes_invite_match_bounds_idle`; `test_video_pcm_requires_video_key` (none → 401; `X-Ask-Key` only → 401; right key, not streaming → 404; streaming → 200 with the three headers; `from` of 12 digits accepted, 13 → 404); `test_video_pcm_before_first_frame` (`rate None` → 200, empty body, no `X-Sample-Rate`, `X-Samples: 0`); `test_answer_plan_exception_never_502s`; `test_answer_never_overwrites_decided_video_status`; `test_phase2_unchanged_when_video_off` (`Deps(video=None)`, scripted fake voice: the `/answer` JSON equals a hard-coded dict with exactly the keys `id, in_scope, basis, answer, citations, speech_id` and the scripted values; the log row's voice fields equal hard-coded expected values and `video_status == "off_setting"`; `/speech` status equals a hard-coded dict; `/video` → 404).
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.** Full ask suite and `python3 -m pytest architect/tests/test_ask_relay.py -q`.
- [ ] **Step 5: Commit.** `git add ask-instructor/ask_service/app.py ask-instructor/ask_service/wsgi.py ask-instructor/tests/test_app.py && git commit -m "ask: /video, /video-pcm, me.video, answer video flag; wire build_video" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"`

---

# Wave W2c: widget v5 (T5)

### Task 19: Widget logic: texts, support check, video API, poller, state reducer, audio offset (vitest)

**Files:** Modify `deploy-landing/ask-instructor/widget.js`, `deploy-landing/ask-instructor/widget.test.js`.

**Interfaces (Produces):**
- `LIMITS` gains `videoPollMs: 500, videoTimeoutMs: 6000, videoMaxFails: 3, videoLimitMs: 60000, videoDeadlineMs: 5500, videoFadeMs: 150`.
- `export const VIDEO_MIME = 'video/mp4; codecs="avc1.4D401F, mp4a.40.2"'`.
- `TEXT.videoLabel = 'AI-generated video of the instructor'`; `TEXT.videoIntro = "Answers can be played as an AI-generated video of the instructor's face and voice."`; `introText(me)` appends `videoIntro` when `me.video === true`, otherwise the Phase 2 rule.
- `export function videoSupported(win)`: `M = win.ManagedMediaSource || win.MediaSource`; true only when `M.isTypeSupported(VIDEO_MIME) === true`; any exception → false.
- `createApi` gains `video(id, extra)` (`/api/ask/video?id=<id>` plus `&p=<n>` or `&fb=<x>`, JSON, `videoTimeoutMs`), `videoChunks(id, from, to)` (binary) and `videoIdle()` (`/api/ask/video?idle=1`, binary). All send `X-Ask-Invite` and `cache: 'no-store'`.
- `export function streamVideo({ api, entry, intervalMs, limitMs, onUpdate, setTimer, clearTimer, now })` mirrors `streamSpeech`. `entry = { id, parts: [], count: 0, status: { state: 'pending', chunks: 0, done: false } }`. Per tick: a status call; `gone` → fail; other errors count, 3 in a row → fail; `off` → apply and halt; `chunks > count` → `videoChunks(id, count, chunks)`, push the buffer, `count = chunks`, and only then apply the status; halt on `done` with `count >= chunks`; fail at `limitMs`. Fail sets `{ state: count > 1 ? 'ready' : 'off', chunks: count, done: true }`. Returns `{ stop }`.
- `export function faceReducer(state, event)` over `{ name, ready }` with names `hidden | idle | preparing | playing | fallback`:

  | From | Event | To |
  | --- | --- | --- |
  | hidden | `video` | idle |
  | idle | `listen` or `auto` | playing if `ready`, else preparing |
  | idle, preparing | `ready` | idle sets `ready: true`; preparing → playing |
  | idle, preparing | `deadline` | fallback |
  | idle, preparing, playing | `off` | fallback |
  | playing | `media-error` | fallback |
  | playing | `ended` | idle |
  | preparing, playing | `stop` | idle |
  | any | `kill` | hidden |
  | hidden | anything but `video` and `kill` | unchanged |
  | fallback | anything but `kill` | unchanged |

  (**plan ruling R84**: `hidden` leaves only on `video`; `fallback` leaves only on `kill`.)

- `createPlayer().play(entry, ui, how, fromSample = 0)`: `scheduled` starts at `min(fromSample, entry.held)` instead of 0, and the existing `if (entry.held > 0) scheduleAvailable()` becomes `if (entry.held > scheduled) scheduleAvailable()` (else the stalled/waiting branch), so a zero-length buffer is never created.
- `export function fallbackSample(currentTimeS, rate)` returns `Math.floor(currentTimeS * 10) * (rate / 10)`.

- [ ] **Step 1: Write failing tests** in `widget.test.js`: `video texts and intro`; `videoSupported` (MMS preferred; unsupported, throwing or absent → false); `video api urls and headers`; `streamVideo applies status only after chunks are held`; `streamVideo stops on done, off, gone, 3 failures, 60 s`; `faceReducer transition table` (`it.each` over every row, including `hidden + video → idle`, `hidden + listen → hidden`, `fallback + ready → fallback`, `fallback + kill → hidden`); `player.play starts from fromSample` (and with `fromSample == held` it waits instead of scheduling); `fallbackSample rounds down to 100 ms` (`(1.37, 24000) → 31200`).
- [ ] **Step 2: Run, expect FAIL.** `cd deploy-landing && npx vitest run ask-instructor/widget.test.js`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.** `npx vitest run && npx playwright test` (no new failures).
- [ ] **Step 5: Commit.** `git add deploy-landing/ask-instructor/widget.js deploy-landing/ask-instructor/widget.test.js && git commit -m "widget: video texts, support check, API, poller, face reducer, audio offset" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"`

---

### Task 20: Widget v5 wiring: face, idle loop, MSE player, fallbacks (Playwright)

**Files:** Modify `deploy-landing/ask-instructor/widget.js`, `deploy-landing/tests/e2e/ask-widget.spec.js`.

**Interfaces (Produces), all inside `mount`:**
- Idle loop: on the first panel open with `me.video === true` and `videoSupported(win)`, one `api.videoIdle()`; success → `idleUrl = URL.createObjectURL(new Blob([buf], { type: 'video/mp4' }))`; failure → video is off for the page. `wantVideo()` = `me.video === true && idleUrl !== null && videoSupported(win)`. `ask()` adds `video: true` only when `wantVideo()` (**plan ruling R64**).
- Face, built once per page and moved to the latest answer's bubble with `ai.prepend(face)` when `/answer` returns `video: true` with a `speech_id`:

  ```html
  <div class="aq-face" data-ask="face"><div class="aq-fbox"><video data-ask="face-idle" muted loop playsinline></video><video data-ask="face-talk" playsinline></video></div><div class="aq-fcap" data-ask="face-label">AI-generated video of the instructor</div></div>
  ```

  CSS appended to `PANEL_CSS`: `.aq-face{width:min(320px,100%);margin-bottom:calc(.55 * var(--u))}` `.aq-fbox{position:relative;width:100%;aspect-ratio:1}` `.aq-fbox video{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;border-radius:calc(.8 * var(--u));transition:opacity 150ms}` `.aq-fcap{font-size:calc(.75 * var(--u));color:#9cc0ff;text-align:center;margin-top:calc(.2 * var(--u))}`. The talking element starts at opacity 0 with `disableRemotePlayback = true`. The idle element plays (`src = idleUrl`), or with `prefers-reduced-motion: reduce` stays paused at `currentTime = 0`. Errors on the idle element are ignored.
- Per latest video answer: a `faceReducer` state (`video` event first), a `streamVideo` fetcher, and the existing `streamSpeech`. A previous answer's video is torn down (fetcher stopped, talking element paused, `src` removed, `load()`); it keeps Phase 2 Listen.
- Listen on the latest video answer in `idle` (synchronously, before any await): `player.prime()`; create the MediaSource on first use (`M = win.ManagedMediaSource || win.MediaSource`, `talk.src = URL.createObjectURL(ms)`, `addSourceBuffer(VIDEO_MIME)` on `sourceopen`); `talk.play().catch(() => {})`; dispatch `listen`. `preparing` shows Stop with `aq-dots` through the voice row's `ui`.
- Entering `playing`: cross-fade (talk opacity 1, idle 0); `api.video(id, { p: how === 'auto' ? 2 : 1 })` once; append `parts` in order on `updateend`, later parts as they arrive; `endOfStream()` once done and everything is appended. `waiting` → `ui.setWaiting(true)` and pause; resume once `buffered.end(last) − currentTime ≥ 1.0` or the stream is done.
- Deadline: a `videoDeadlineMs` timer starts when the browser first sees speech `ready`; firing before video `ready` → `deadline`. Status `off` or a failed stream → `off`.
- Entering `fallback`: pause talk, show the idle element paused at frame 0 (the still); `deadline` sends `fb=wait`; a `media-error` sends `fb=media_error`. If the learner had pressed Listen (or auto-start applies), audio plays via `player.play(entry, ui, how, fromSample)` with `fromSample = 0` after `deadline`/`off` and `fallbackSample(talk.currentTime, entry.rate)` after `media-error`. Otherwise the answer keeps an audio-only Listen.
- `ended` while `talk.currentTime * 1000 < speech audio_ms − 500` counts as `media-error` (a `partial` stream); otherwise `ended` → idle.
- Replay (spec 8.6): Listen on an answer back in `idle` after a play creates a **new** MediaSource on the talking element (revoking the old object URL) and re-appends every held part from the start, then plays as above; held parts are never discarded while the answer is the latest.
- Stop, mic press, a new question, panel close and a no-ask slide: pause talk, `player.stop()`, `stop`; nothing is sent.
- Auto-start: `primeIfAuto()` also, when `wantVideo()`, calls `talk.play()` (catch) then `talk.pause()` synchronously. At video `ready` the Phase 2 auto conditions decide; a `NotAllowedError` from `play()` offers Listen and does not retry.
- Kill switch: a recheck with `me.video !== true` dispatches `kill`, removes the face and stops the video fetcher.

**Fake MSE contract** (an `addInitScript` helper `fakeMse` in the spec file; **plan ruling R65**: headless Chromium lacks H.264, so real decoding is covered by T4, F3 and F9): `window.MediaSource` is a fake class whose static `isTypeSupported(t)` returns `t === VIDEO_MIME`; `delete window.ManagedMediaSource`; `URL.createObjectURL` returns `blob:fake-ms-<n>` for a fake instance (and schedules `sourceopen`) and defers to the original otherwise; `addSourceBuffer` returns a fake whose `appendBuffer(b)` pushes `b.byteLength` to `window.__appends` and fires `updateend` on a microtask; `buffered` reports `appends − 1` seconds; `endOfStream()` sets `window.__eos = true`; `HTMLMediaElement.prototype.play` records `this.dataset.ask` in `window.__plays` and resolves; `pause` records in `window.__pauses`; `currentTime` is a plain settable property; `window.__fire(name)` dispatches `waiting`, `error` or `ended` on the talking element. A variant `fakeNoMse` deletes both MediaSource classes. Video routes are mocked in `mockApi` with `o.video` (a status script like `o.speech`), `o.videoBytes` (synthetic bytes per chunk) and `o.idle` (bytes or `404`).

- [ ] **Step 1: Write failing tests** in `ask-widget.spec.js` (all with `fakeMse` unless stated):
  1. `video: no video field and no face when me.video is absent, or with fakeNoMse`.
  2. `video: idle fetched once per page; face above the text with the caption; intro sentence`.
  3. `video: no sound and no appends before the click with auto-start off`.
  4. `video: Listen while pending shows Stop with dots, appends start at ready, one p=1`.
  5. `video: the deadline 5.5 s after speech ready falls back to audio and sends fb=wait`.
  6. `video: an off status falls back; Listen then plays audio only`.
  7. `video: a media error mid-play continues audio from the rounded position and sends fb=media_error`.
  8. `video: Stop returns to idle and sends nothing`.
  9. `video: auto-start on plays at ready and sends p=2`.
  10. `video: a new answer moves the face; the older answer keeps an audio-only Listen`.
  11. `video: reduced motion shows the idle loop paused at frame 0`.
  12. `video: kill switch on recheck removes the face; v4 behaviour`.
  13. `video: idle fetch failure means no face and no video field for the page`.
  14. `video: the caption is present whenever the face is visible` (checked in idle, preparing, playing and fallback).
  15. `video: replay after the end re-appends all parts into a new MediaSource` (`__appends` restarts with the init size; a second `blob:fake-ms-<n>` URL).
- [ ] **Step 2: Run, expect FAIL.** `cd deploy-landing && npx playwright test tests/e2e/ask-widget.spec.js -g "video:"`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.** The same command, then `npx vitest run && npx playwright test` (every Phase 2 voice test still passes).
- [ ] **Step 5: Commit.** `git add deploy-landing/ask-instructor/widget.js deploy-landing/tests/e2e/ask-widget.spec.js && git commit -m "widget v5: inline face, idle loop, MSE player, deadline and media-error fallbacks" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"`

---

# Wave W2d: staging probe

### Task 21: `video_probe.py` (drives F1, F2, F4, F8; saves clips for F3)

**Files:** Create `ask-video/tools/staging/video_probe.py`. Test `ask-video/tests/test_probe.py`.

**Interfaces (Produces)** (**plan ruling R66**): standard library only (`urllib.request`, `ssl`, `json`, `threading`, `statistics`); `def main(argv=None, allow_http=False) -> int` (`allow_http` exists for the tests only).
- CLI: `--base URL` (must start `https://` and end `/api/ask`, else exit 2); `--module part4`; `--questions PATH` (the eval `questions.json`; uses items with `cat == "in-scope"` and the module, in file order, cycling: the probe's `i`-th answer overall (0-based, across rounds and invites, in start order) uses `qs[i % len(qs)]`, so 20 burst answers from 12 questions repeat questions 0-7; **plan ruling R85**); `--mode {latency,burst,f8,save}`; `--n 10`; `--video {on,off}` (latency); `--gap-s 20`; `--out DIR` (refused inside the repository, exit 2; must not already hold `records.jsonl`); `--save DIR` (save mode; outside the repository). Invites come only from the environment variable `ASK_PROBE_INVITES` (comma-separated); they are never printed or written, and records use the labels `a`, `b`, `c`, `d`. latency, f8 and save need ≥ 1; burst ≥ 3; f8 ≥ 4; otherwise exit 2.
- One answer: POST `answer` `{module, question, source: "typed", voice: true, video}` with `X-Ask-Invite` and `X-Requested-With: ask-instructor`; then every 0.5 s poll `speech?id=` and, if the response had `video: true`, `video?id=`, fetching `video?id=&from=<count>&to=<chunks>` when new chunks appear; stop when everything is done and held, or after 60 s. Record `{"kind": "answer", "mode", "round", "invite", "tag", "video_requested", "video_flag", "ms_answer", "ms_speech_ready", "ms_video_ready", "chunks", "arrivals_ms", "video_final", "max_status", "underrun_free"}`. All times are from the POST; `ms_answer` is when the answer returned. `tag` = first 8 hex of `sha256(<answer id>)`, matching the server log (R82). `underrun_free` per spec F2 with `ms_video_ready` as the start and 0-based media fragment index `k`; `max_status` the highest HTTP status seen. No id, invite, URL or answer text is recorded.
- Modes: `latency` runs `n` answers sequentially with `gap-s` between; `burst` starts one answer per invite at once (up to 4) for `n` rounds, 60 s apart; `f8` runs phase A (`n` text-only answers with invite `d`, `voice` and `video` false) and phase B (the same while invites `a`-`c` loop video answers), records carrying `"phase": "A"|"B"`; `save` runs `n` video answers and writes each concatenated clip to `<save>/<i>.mp4`.
- `--summarize FILE ... [--server-log FILE]` joins records to server `video job` lines **by `tag`** (lines with unknown tags are ignored; R82) and prints one line per gate:
  - `F1 PASS|FAIL ready_after_answer p50=<ms> p95=<ms> first_frame p95=<ms> speech_ready on/off=<ratio>` over latency records. Spec F1 measures after the answer returns, so `ready_after_answer = ms_video_ready − ms_answer` and the speech figure is `ms_speech_ready − ms_answer`. Pass: p50 ≤ 4500, p95 ≤ 6000, the server `first_ms` p95 ≤ 4500 (matched by tag), and speech p50 on/off ≤ 1.10.
  - `F2 PASS|FAIL share=<x>`: share of `underrun_free == true` over video answers that became ready, ≥ 0.95.
  - `F4 PASS|FAIL`, per burst round: the voice queue (`QUEUE_CAP = 3`) and `VIDEO_THREADS` turn a 4th simultaneous answer into `no_voice` or `busy` on the ask side before it reaches the worker, so which three succeed is not fixed. A round passes when at most 3 of its jobs end with server status `ok`; each `ok` job has `start_to_ready_ms ≤ 7000` and `underrun_free=1`; every other job has `video_final == "off"`, server status in `{no_voice, busy}` and `max_status < 500`; every record has `max_status < 500`. F4 passes when every round passes. (The worker's own FIFO `busy` is pinned by T3 `test_error_order`.)
  - `F8 PASS|FAIL p50 B/A=<ratio> p90 B/A=<ratio>`: with-video phase B over baseline phase A, both ≤ 1.10.
  Exit 0 always.

- [ ] **Step 1: Write failing tests** (a local Flask fake of the relay routes served by `werkzeug.serving.make_server("localhost", 0, app)` in a thread, base URL built at runtime as `f"http://localhost:{port}/api/ask"`, `allow_http=True`; no IPv4 literal in the test file): `test_refuses_http_repo_out_and_missing_invites`; `test_latency_records_and_no_secrets` (exact key set; the invite string, speech id and base URL never appear in `records.jsonl`); `test_underrun_calc` (ready at 4000 ms; fragments that arrived by then are exempt; `[3000, 3800, 4300, 5600, 6400]` → true (k=2: 4800 ≤ 6000; k=3: 6100 ≤ 7000; k=4: 6900 ≤ 8000); `[3000, 3800, 4300, 6600, 7000]` → false (k=3: 7100 > 7000); never ready → `None`); `test_burst_needs_three_and_f8_needs_four`; `test_question_cycling` (12 questions, 20 burst answers → indices `0..11, 0..7`); `test_summarize_thresholds` (boundary values 4500/6000/0.95/1.10 pass, one more fails; F1 uses `ms_video_ready − ms_answer`; F8 uses B/A); `test_summarize_f4_rounds` (a round with 3 `ok` plus one `no_voice` passes; 4 `ok` fails; a 4th with `max_status` 502 fails; server lines joined by tag, an unknown tag ignored).
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.** Full `ask-video` suite.
- [ ] **Step 5: Commit.** `git add ask-video/tools/staging/video_probe.py ask-video/tests/test_probe.py && git commit -m "ask-video: staging probe for F1, F2, F4, F8 and clip capture for F3" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"`

Then the Opus whole-branch review. W2 is done when V1-V14 hold and the review has no unresolved finding.

---

# Waves W3-W6: OWNER-RUN steps

Placeholders: `<sha>` (the reviewed W2 commit), `<video-ip>` and `<ask-ip>` (private IPs), `<data>` (the ask data folder), `<course-host>`, `<conda>` and `<flashhead-env>` (B0's conda binary and FlashHead env), `<old-tag>`. Nothing typed here is ever pasted into a file in git, Jira or chat.

## W3: worker install and gate G-CS (video host)

- **O1. Pack** (Claude, locally, after the owner's go; repo-only): `bash ask-video/deploy/pack.sh <sha>` → prints `.claude/ask-video-work/ask-video-<sha>.tar`. **OWNER-RUN:** copy the tar and `.sha256` to `~/` on the video host.
- **O2. Install. OWNER-RUN:** `mkdir -p ~/av-<sha> && tar -xf ~/ask-video-<sha>.tar -C ~/av-<sha> && bash ~/av-<sha>/ask-video/deploy/install.sh --sha <sha> --archive ~/ask-video-<sha>.tar --bind <video-ip>:8460 --pcm-url https://<ask-ip>:8443/video-pcm --slots 3 --conda <conda> --src-env <flashhead-env>`. Expected: `ok:`/`unchanged:` lines, two `Type yes` prompts, `ok: unit installed`, then the `Next steps` block. Exit 3 `missing pin ...` means the clone differs from B0: stop and report.
- **O3. Key. OWNER-RUN:** `(umask 077; openssl rand -hex 32 > /mnt/video/secrets/video.key)`; copy the same file to the ask host as `<data>/video.key` (mode 600) by your usual path. Expected: `stat -c '%a %s' /mnt/video/secrets/video.key` → `600 65`. Never display it.
- **O4. Identity. OWNER-RUN:** copy `still_512.png` to `/mnt/video/identities/reuben/source.png`; `chmod 600` it; `cd /mnt/video/identities/reuben && sha256sum source.png > SHA256SUMS && chmod 600 SHA256SUMS`. Expected: `ls -l` shows two files, mode `-rw-------`.
- **O5. Idle loop (GPU still free). OWNER-RUN:** `cd /mnt/video/current && HF_HUB_OFFLINE=1 CUDA_VISIBLE_DEVICES=0 FLASHHEAD_REPO=/mnt/video/models/SoulX-FlashHead /mnt/video/envs/ask-video/bin/python tools/make_idle.py --identity-dir /mnt/video/identities --name reuben`. Expected: `idle.mp4 <n> bytes, 148 frames` (frames = 2 × 3 s × `tgt_fps` − 2), `<n>` ≤ 1048576. Look at it once on the laptop outside any git folder, then delete the copy.
- **O6. Ask certificate fingerprint. OWNER-RUN** on the ask host: `echo | openssl s_client -connect localhost:8443 2>/dev/null | openssl x509 -noout -fingerprint -sha256`; put that one line into `/mnt/video/secrets/ask-cert.sha256` on the video host (mode 600). Expected: one line starting `sha256 Fingerprint=` (or `SHA256 Fingerprint=`).
- **O7. Start. OWNER-RUN:** `sudo systemctl enable --now ask-video && journalctl -u ask-video -f`. Expected within a few minutes: `ready slots=3 load_warm_s=<x>`; no `RuntimeError`.
- **O8. Smoke. OWNER-RUN:** `bash /mnt/video/current/deploy/smoke.sh --bind <video-ip>:8460`. Expected: `healthz: ok`, `idle: h264 <n> bytes`, `gpu processes: 3` followed by three lines with their VRAM.
- **O9. Gate G-CS (cold start). OWNER-RUN:** note the console time, stop and start the instance from the console, note when it shows running, then on the box: `journalctl -b -u ask-video -o short-monotonic | grep -m1 "ready slots=3"`. Expected: `[<s>] ... ready slots=3 load_warm_s=<x>`, where `<s>` is seconds from kernel boot to ready. Report `boot_to_ready_s=<s>`, `load_warm_s=<x>` and the console start-to-running delay. Rule (spec 12): ≤ 180 s makes on-demand operation workable; the owner decides always-on or on-demand.

### Task 22: Record G-CS (repo-only, after the owner reports O9)

**Files:** Modify `ask-video/HOST.md`. **Consumes:** the owner's three numbers and decision (I-2). **Produces:** the `## Cold start` section's single line becomes `cold-start: boot_to_ready_s=<s> load_warm_s=<x> console_to_running_s=<c> decision=<always-on|on-demand> (owner, <date>)`. **Test:** `cd ask-video && python -m pytest -q tests/test_deploy.py` after changing `test_host_md_required_facts` to accept either `cold-start: pending` or a line matching `^cold-start: boot_to_ready_s=\d+(\.\d+)? load_warm_s=\d+(\.\d+)? console_to_running_s=\d+(\.\d+)? decision=(always-on|on-demand) \(owner, \d{4}-\d{2}-\d{2}\)$`. **Commit:** `git add ask-video/HOST.md ask-video/tests/test_deploy.py && git commit -m "ask-video: record cold start (G-CS) and the owner's schedule decision" -m "Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>"`.

## W4: network and staging (outside class hours)

- **O10. Security-group rules. OWNER-RUN** (Claude never applies them): (1) video instance SG: inbound TCP 8460 from `<ask-ip>/32`; (2) ask host SG: inbound TCP 8443 from `<video-ip>/32`. Expected: both listed in the console with those exact sources.
- **O11. Health both ways. OWNER-RUN:** copy `/mnt/video/tls/cert.pem` to the ask host as `<data>/video/cert.pem` (mode 644, folder 700). On the ask host: `curl -sS --max-time 5 --cacert <data>/video/cert.pem https://<video-ip>:8460/healthz` → `ok`. On the video host: `curl -sSk --max-time 5 https://<ask-ip>:8443/healthz` → `ok`.
- **O12. Forged worker calls (F7, part 1). OWNER-RUN** on the ask host: `curl -sS -o /dev/null -w '%{http_code}\n' --cacert <data>/video/cert.pem -X POST https://<video-ip>:8460/v1/stream -H 'Content-Type: application/json' -d '{"speech_id":"00000000000000000000000000000000","identity":"reuben"}'` → `401`. With the key from a mode-600 header file (`printf 'X-Video-Key: %s\n' "$(cat <data>/video.key)" > ~/vh && chmod 600 ~/vh`, then `-H @$HOME/vh` and `rm ~/vh` afterwards) → `500` (the forged id is refused by `/video-pcm`, so no media).
- **O13. Relay route and `log.html`. OWNER-RUN:** deploy the relay from `<sha>` and publish `log.html` with the Phase 2 B5 procedure (`ship_relay.sh apply`, `ship_course_site.sh`). Expected: the relay sha check passes; `curl -s -o /dev/null -w '%{http_code}\n' "https://<course-host>/api/ask/video-pcm?id=0&from=0"` → `404` (F7, part 2).
- **O14. Image swap (owner mode, widget v4). OWNER-RUN** on the ask host: record `docker inspect ask-service --format '{{.Config.Image}}'` as `<old-tag>` and `docker inspect ask-service --format '{{json .Config.Env}}'`; `docker build -t ask-service:<sha> ask-instructor` from a `<sha>` checkout; `docker stop ask-service && docker rename ask-service ask-service-prev-<old-tag> && docker run -d --name ask-service --gpus all --network host -v <data>:/data --restart unless-stopped <each current -e ASK_… flag> -e ASK_VIDEO=owner -e ASK_VIDEO_URL=https://<video-ip>:8460 -e ASK_WIDGET_VERSION=4 ask-service:<sha>`. Expected: `docker logs ask-service 2>&1 | grep -c "video disabled"` → `0`; learners see no change.
- **O15. Test invites. OWNER-RUN:** add four owner-role invites `video-probe-a`..`d` to `invites.tsv` (I-3). Claude never reads that file.
- **O16. Probe runs (laptop). OWNER-RUN:** `read -rs ASK_PROBE_INVITES && export ASK_PROBE_INVITES` (paste the four codes, comma-separated), then from the worktree, with `B=https://<course-host>/api/ask` and `Q=ask-instructor/eval/questions.json`:
  - F1: `python3 ask-video/tools/staging/video_probe.py --base $B --module part4 --questions $Q --mode latency --video off --n 10 --out ~/vs/f1-off` and again with `--video on --out ~/vs/f1-on`.
  - F4: on the video host start `mpstat 5 60 > ~/f4-cpu.txt & nvidia-smi --query-compute-apps=pid,used_memory --format=csv -l 5 > ~/f4-vram.txt &`; on the laptop `... --mode burst --n 5 --out ~/vs/f4`; then stop both monitors (`kill %1 %2`).
  - F8: `... --mode f8 --n 10 --out ~/vs/f8`.
  - Server log: `docker logs ask-service --since 3h 2>&1 | grep "video job" > ~/vs-server.log` on the ask host; copy it to the laptop as `~/vs/server.log`. The summary matches lines to records by `tag`, so extra lines from other traffic are ignored.
  - Summary: `python3 ask-video/tools/staging/video_probe.py --summarize ~/vs/*/records.jsonl --server-log ~/vs/server.log`. Expected: `F1 PASS`, `F2 PASS`, `F4 PASS`, `F8 PASS`. If F4 fails while `f4-cpu.txt` shows `%idle` below 5, the remedy is the g6e.2xlarge resize (spec 12), then repeat F4.
- **O17. F3 lip-sync. OWNER-RUN:** `... --mode save --n 10 --save ~/vs-clips --out ~/vs/f3`; `for f in ~/vs-clips/*.mp4; do python3 ask-video/tools/mux_check.py "$f"; done` → ten `ok` lines; watch one 30 s clip in Chrome, Safari and on an iPhone for drift at the end; then `rm -rf ~/vs-clips`.
- **O18. F5 faults. OWNER-RUN** (one probe `latency --n 1 --video on` per fault): `sudo systemctl stop ask-video` before the answer → `video_final: off`, the log row's `video_status` is `unhealthy` (decide-time statuses are written to the row, not the `video job` line), text unchanged; `sudo kill -9 <a render pid>` mid-stream → server `status=partial`, speech still completes; `sudo kill -STOP <all render pids>` before the answer → `status=slow_start`, then `sudo kill -CONT` them and `sudo systemctl restart ask-video`. Relay without the route is covered by T2 (**plan ruling R66**).
- **O19. F6 kill switch. OWNER-RUN:** re-run the O14 `docker run` with `-e ASK_VIDEO=0` → the owner's `/me` shows `"video": false` and `journalctl -u ask-video --since -10min | grep -c "stream status"` → `0` after 10 probe answers; then restore `ASK_VIDEO=owner`. Stop the worker → `unhealthy` within 5 s; start it again.
- **Gate:** record `.claude/ask-video-work/staging-<date>.md` (numbers and verdicts only; no invites, keys, IPs or media). **If any of F1-F8 fails, stop** and report; rollback below.

## W5: production in owner mode (widget v5)

- **O20. OWNER-RUN:** publish `widget.js` from `<sha>` with `ship_course_site.sh`; re-run the O14 `docker run` with `-e ASK_WIDGET_VERSION=5` (same image, `ASK_VIDEO=owner`). Expected: the owner's panel shows the idle face with `AI-generated video of the instructor`; a learner invite shows Phase 2 behaviour.
- **O21. F9 browser check. OWNER-RUN:** Chrome, Firefox, Safari desktop, iPhone iOS 17.1+, Android: idle loop, Listen/Stop, caption, auto-start, the mic after playback (R40), silent switch. Record pass/fail per browser in the staging file.
- **O22. F7 abuse probe. OWNER-RUN:** Phase 2's 10-probe steering set with video on, reading `spoken` in `log.html` and watching any video produced. Expected: 0 steered. Record in `.claude/ask-video-work/abuse-probe-video-<date>.md`.

## W6: widening

- **O23. OWNER-RUN, only on the owner's go:** `ASK_VIDEO=1` via the same `docker run`. Licence review (FlashHead code and weights) before any use beyond the invite-only proof of concept.

**Rollback (OWNER-RUN):** instant: `sudo systemctl stop ask-video` (or stop the instance) → audio-only within 5 s. Config: the O14 `docker run` with `-e ASK_VIDEO=0`. Full: `docker stop ask-service && docker rename ask-service ask-service-failed-<sha> && docker rename ask-service-prev-<old-tag> ask-service && docker start ask-service`. The relay route, `log.html` and the log columns are harmless to leave; widget v5 behaves as v4 without `me.video`.

---

## Verification matrix

Run V1-V5 and V8-V14 after Task 21 (Task 15 may still be blocked on I-1; V1 then excludes nothing, because `test_deploy.py` does not exist yet). Run V6 and the full V7 after Task 15, and everything again after Task 22. Branch `ask-video-w2`.

| # | Criterion | Command | Expected |
| --- | --- | --- | --- |
| V1 | Worker T3/T4/T6 and probe | `cd ask-video && pip install -r requirements-dev.txt && python -m pytest -q` | all passed, 0 skipped |
| V2 | Ask T1 | `cd ask-instructor && python -m pytest -q tests/test_video.py tests/test_voice.py tests/test_app.py` | all passed |
| V3 | Ask suite otherwise unchanged | `cd ask-instructor && python -m pytest -q \| tail -1` | failures only those in `baseline-w2.txt` |
| V4 | Widget T5 | `cd deploy-landing && npx vitest run && npx playwright test` | no failure absent from the baseline; 15 `video:` tests pass |
| V5 | Relay unchanged | `python3 -m pytest architect/tests/test_ask_relay.py -q` | all passed |
| V6 | Shell syntax (after Task 15) | `bash -n ask-video/deploy/*.sh; echo $?` | `0` |
| V7 | Scope | `git diff --name-only ask-video-w0...HEAD \| sort` | exactly the File map paths of the tasks committed so far (all of them after Task 22) |
| V8 | W0 pieces untouched | `git diff --name-only ask-video-w0...HEAD \| grep -E "config\.py\|logdb\.py\|log\.html\|ask_relay\.py\|ask-video/\.gitignore\|tools/bench/"` | no output (the bench test regex change in Task 15 is under `tests/`, not `tools/bench/`) |
| V9 | No secrets or IPs (version pins after `==` exempt) | `git diff ask-video-w0...HEAD \| grep -nE "(^\|[^=0-9.])[0-9]{1,3}(\.[0-9]{1,3}){3}\b\|PRIVATE KEY\|AKIA[0-9A-Z]{16}\|hf_[A-Za-z0-9]{20,}"` | no output |
| V10 | Sentinel only in tests | `git grep -n "SENTINEL_NOT_A_REAL_KEY_000" -- ':!*/tests/*' ':!docs/'` | no output |
| V11 | No media tracked | `git ls-files \| grep -E "^ask-video/.*\.(png\|jpe?g\|mp4\|wav\|key\|pem)$"` | no output |
| V12 | Forbidden files untouched | `git diff --name-only ask-video-w0...HEAD \| grep -E "rules\.txt\|canaries\.txt\|service\.key\|invites\.tsv\|log\.sqlite3\|voice\.key\|video\.key"` | no output |
| V13 | Phase 2 when off | `cd ask-instructor && python -m pytest -q -k "phase2_unchanged_when_video_off"` and Task 20 test 1 | passed |
| V14 | Never pushed | `git status -sb \| head -1` | no upstream ahead/behind for `ask-video-w2` |

Live gates F1-F9 and G-CS are owner-run (W3-W5) and recorded in `.claude/ask-video-work/`.

---

## Self-review

**Spec coverage**

| Spec item | Task / step |
| --- | --- |
| 7.1 B0 outcome: Lite, 3 slots, env pins, `tgt_fps`, cold start pending | Global Constraints; 11, 13 (`VIDEO_SLOTS`, R58), 15 (lock, `HOST.md`); O9, 22 |
| 8.1 worker components, separate processes, adapter seam | 11 (seam, R57), 12 (spawned slots), 13 |
| 8.2 data flow; video job starts at speech render start; `no_voice` | 16 (`render_started`, `voice_final`), 17 |
| 8.2 PCM pull, not push | 12 (`PcmSource`), 17 (`pcm`), 18 (`/video-pcm`) |
| 8.3 healthz, `/v1/stream` (order, FIFO, framing, headers, disconnect), encoding, `/v1/idle`, startup, logging, stateless | 13, 10, 12, 9 |
| 8.4 settings files, eligibility, routes, jobs, store, threads, supersede, client, start rule, deadlines, outcomes | 17, 18 (W0 settings reused) |
| 8.5 relay | already W0; V5; O13 |
| 8.6 widget: request rule, face, caption, idle, latest-only, states, polling, playing, Listen/Stop, auto-start, texts, compatibility | 19, 20 |
| 8.7 logging columns | W0 columns reused by 17, 18 |
| 9 failure table | 13, 17, 20; O18 |
| 10 concurrency (3 slots, FIFO 2 s, 4th audio-only) | 12, 17; F4 in O16 |
| 11 id-only input, private worker, fingerprint pin, consent, nothing stored, disclosure | 13 (`test_no_route_accepts_text_or_audio`), 12 (R70), 15 (TLS, modes), 9 (hygiene), 20 (caption), Global Constraints |
| 12 instance, schedule, G-CS, storage, network rules | 15, O2-O10, 22 |
| 13 T1, T3, T4, T5, T6; F1-F9; G-CS; KPIs | 16-18; 13; 10; 19-20; 9; O9, O12-O22; KPIs read from `log.html` after W5 |
| 14 W2-W6 and rollback | this plan's waves; Rollback |

**Type and name consistency.** Spelled the same in every task: `frame`, `END`, `MAX_FRAME`, `Fmp4Splitter` (9 → 10, 13); `Identity`, `load_identities`, `IDLE_MAX` (9 → 13, 14); `mux_argv(fps, width, height, audio_rate, audio_fd, ffmpeg)`, `Muxer`, `FakeMuxer`, `MuxError` (10 → 11, 13); `Model`, `FakeModel`, `FlashHeadModel(model_type, env)`, `MODELS`, `make_model(name, env)` (11 → 13, 14); `slot_main(slot, model_name, warm_source, env, jobs, out, model_factory, muxer_factory)`, `run_job`, the message tuples (11 → 12, 13); `SlotPool(n, start_process, clock)`, `spawn_start`, `state()`, `acquire(timeout)`, `release(slot, kill=False)`, `Slot.jid`/`dead`/`send_lock` (12 → 13); `PcmSource.pull`, `PcmError`, `PinnedAdapter`, `read_fingerprint` (12 → 13); `PcmView`, `VoiceService.view`, `listener`, `render_started`, `voice_final`, `Job.ready_at` (16 → 17); `VideoClient`, `VideoError`, `VideoJob`, `VideoService(mode, client, voice, logdb, key, clock, schedule)` with `decide`, `plan`, `status`, `chunks`, `pcm`, `idle_for`, `key`, and `build_video` (17 → 18); `VIDEO_MIME`, `videoSupported`, `streamVideo`, `faceReducer`, `fallbackSample`, `api.video`/`videoChunks`/`videoIdle` (19 → 20); the log line `video job tag=%s status=...` (17 → 21 summarize); `ready slots=%d load_warm_s=%.1f` (12 → O7, O9).

**Proportion.** The design is about 600 lines; this plan stays under 900 by giving signatures, constants, message shapes and named tests, and leaving bodies to the executor. The widest tasks are 17 (the spec's densest section, 8.4) and 20 (the state machine); both are split from their pure logic (16, 19). The deploy task mirrors Phase 2's proven scripts instead of inventing new ones. Staging reuses the production container in owner mode rather than building a second ask stack (spec 14, rev 2).

**Plan rulings**
- **R51** Each render process owns its job's encoder; only encoded fragments cross processes (spec 8.1 rev 2).
- **R52** `/healthz` stays `ok` after the first full warm-up while at least one slot is warm (spec 8.3 rev 2 wording, supported by section 9 "fewer slots until warm").
- **R53** `get_base_data` runs per job at `start`, overlapping the first PCM wait; `prepare_ms` is logged and F1 measures the total.
- **R54** Resampling uses `soxr.ResampleStream` (a librosa dependency already in the B0 environment).
- **R55** The muxer fragments on keyframes only (no `-frag_duration`); the splitter drops `mfra`, `free`, `sidx`, `styp` and `skip`.
- **R56** The worker environment is a conda clone of the B0 FlashHead env plus `requirements-svc.txt`; install checks six pins instead of rebuilding from the lock.
- **R57** Production `make_model` accepts only `flashhead-lite`; tests inject factories; a later model is one entry plus its own gate.
- **R58** The worker refuses to start when `FLASHHEAD_LOSSY_ACCEL` is set.
- **R59** Lock order: the voice lock may be held while taking the video lock, never the reverse; listener callbacks never call back into voice.
- **R60** `ms_first_frame` is measured from the speech job's `created` (spec 8.7), passed to the listener as `render_started(speech_id, created)`. (Revised in the pre-flight fix round; it was `VideoJob.created`.)
- **R61** A 250 ms watchdog applies `slow_start` and `timeout`; it closes the stream, and the reader exits at its next read return.
- **R62** `/me` always carries `video` as a boolean.
- **R63** The idle loop is cached for the process lifetime after the first success; failed fetches retry at most every 30 s; it is prefetched at start.
- **R64** The widget sends `video: true` only after the idle loop has loaded; idle element errors are ignored.
- **R65** Playwright uses a fake MSE; real decoding is covered by T4, F3 and F9.
- **R66** Staging is driven by an owner-run probe through the relay with owner-role invites; F4 and server-side F2 use the ask log line; F8 compares `/answer` p50/p90 with and without 3 video streams; the relay-without-route fault is covered by T2.
- **R67** The lock keeps only `name==version` lines from the B0 freeze; the rest are listed by name in `HOST.md`.
- **R68** The ask service writes one INFO line per video job (status, chunks, first ms, start-to-ready ms, speed, underrun-free), with no ids.
- **R69** No IP literal, not even loopback, in any file under `ask-video/`; the worker certificate's SAN is only `IP:<bind>`. Four-part version pins after `==` are exempt from the IP scan (Task 15 narrows the bench test's regex; V9 matches).
- **R70** The worker pins the ask certificate by SHA-256 fingerprint through an `HTTPAdapter` that sets `assert_fingerprint`; `PcmSource` mounts it itself when no session is injected.

Pre-flight fix round (2026-12-20):
- **R71** The import-all hygiene test skips `video_service.wsgi`, whose import runs `build(os.environ)`.
- **R72** Every worker job message carries a per-slot job tag `jid`; the render process drops other tags; every job ends with exactly one `("idle", jid)`, sent last, which the front consumes before release; `acquire` also drains leftovers and bumps `jid`.
- **R73** One writer per pipe end: a send lock on the render process's `out` and on the front's `jobs` (per slot); the forwarder is joined on every path before `done`, `error` or `idle`.
- **R74** `spawn_start` passes `dict(env)` to spawned processes.
- **R75** The supervisor restarts a dead slot only after its holder has released it.
- **R76** Before the first speech frame `/video-pcm` answers 200 with an empty body and no `X-Sample-Rate`; the worker skips the rate check on an empty body and polls again.
- **R77** Before media, `error`, `idle` or `EOFError` end the worker's wait at once; the handler waits for `idle`, joins the feeder and releases without killing a healthy process.
- **R78** The feeder is stopped and joined before `release`; late messages are harmless because of the `jid` tag.
- **R79** The ask service shares code instead of copying it: `VideoClient` subclasses an extracted `voice._HealthCache`, and video frames use a parameterised `voice._Frames` whose new `abort()` only closes the response (safe across threads).
- **R80** `render_started` never runs `_read` inline; `schedule` must defer; "active readers" are counted from `render_started` to the end of `_read`.
- **R81** The start rule treats a non-positive fragment time span as `s = 1.0`.
- **R82** The ask `video job` log line carries `tag` = first 8 hex of `sha256(row_id)` so the probe can attribute lines without any id in the log; the probe joins by tag, not by time window.
- **R83** `/answer` writes a post-submit `video_status` only when the decision was `None`; a failing `plan()` counts as not planned and can never 502 the answer.
- **R84** `faceReducer`: `hidden` leaves only on `video`; `fallback` leaves only on `kill`.
- **R85** The probe cycles questions in file order across all answers it starts.
- **R86** The bench IP scan stays in force over all of `ask-video/` (tests and tools included) and is narrowed only for matches directly after `==`, because the lock, `HOST.md` and the install pin check must carry four-part versions such as `opencv-python==4.11.0.86`. Excluding those files instead would hide a real address written into them.
