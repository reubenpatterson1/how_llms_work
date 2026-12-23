# Ask service

## What this is

A small Flask service that runs next to a local Gemma server on a GPU machine. It answers a learner's question about one course part from that part's slides (a "knowledge pack"). It takes typed or spoken questions (speech-to-text with faster-whisper on the same GPU), checks each answer, and logs it. It is meant to be reached only through the course site's relay, which holds the shared key; the port should also be closed to everything else at the network level. Only browsers holding an invite are served.

## Data folder

The service reads and writes everything under `/data` (set by `ASK_DATA_DIR`):

- `packs/<module>/` - one knowledge pack per course part, built by `tools/build_pack.py`. Holds `pack.json`, `img/` and an optional hand-curated `terms.txt`. The folder name must equal the pack's `module`, otherwise loading fails. `pack.json` may also carry an optional `title` (string) and `aliases` (list of strings).
- `packless.json` - optional, read at start. Hosts the widget for a module that has no pack of its own (see below).
- `rules.txt` - required. The model's instructions. It must contain `{answer_policy}` exactly once; the service refuses to start otherwise. `{label}` is always replaced by the word `course`, so every `{label}` must read correctly as "course". See `rules-edit.draft.md` for the edit to apply.
- `canaries.txt` - one phrase per line that must never appear in an answer. Without it (or if it is empty) the leak check is off and a warning is logged at start.
- `invites.tsv` - tab-separated code, name, role.
- `service.key` - required. The shared key, at least 32 characters.
- `tls/cert.pem` and `tls/key.pem` - required. The certificate and key gunicorn serves with; the server does not start without them.
- `voice.key` - the shared key for the speech service, at least 32 characters; needed only when `ASK_VOICE` is not `0`.
- `voice/cert.pem` - the speech service's certificate, pinned by the client; needed only when `ASK_VOICE` is not `0`.
- `video/intro/1.mp4`, `2.mp4`, ... - optional, read at start. Short spoken intros the widget plays before a video answer; numbered from 1 without gaps, at most 1 MiB each. Private media: never commit them.
- `log.sqlite3` - created on first start. Questions and answers, never audio.
- `models/` - download cache for the speech model.

### packless.json

A module without a pack (for example `part5`) is listed here. Example:

```json
{"part5": {"label": "Part 5", "title": "Testing & CI/CD with LLMs", "fallback": "part4", "no_ask": ["quiz"]}}
```

Validation, at start: `label` (string) and `fallback` (the name of a loaded pack) are required; `title` (string, default empty) and `no_ask` (list of strings, default empty) are optional. Unknown keys, a `fallback` that is not a loaded pack, or wrong types stop the service with an error. An entry whose module also has a pack is ignored with a warning: the pack wins.

For such a module, `/answer` on a slide listed in `no_ask` returns `not_here`, routing treats the `fallback` part as home, and `/transcribe` uses the fallback pack's terms.

## Settings

Environment variables, read in `ask_service/config.py`:

| Name | Default | Meaning |
| --- | --- | --- |
| `ASK_DATA_DIR` | `/data` | The data folder above. |
| `ASK_GEMMA_URL` | `http://127.0.0.1:8000/v1` | Base URL of the Gemma server. |
| `ASK_GEMMA_MODEL` | `gemma4` | Model name sent to the Gemma server. |
| `ASK_WIDGET_VERSION` | `1` | Version string put in the widget URL that `/me` returns. |
| `ASK_SECOND_IMAGE` | `1` | When on, the model may choose one extra slide picture to look at before answering; `0` turns that off. |
| `ASK_STT` | `whisper` | Speech-to-text backend. `off` turns speech-to-text off and the speech model is never loaded. |
| `ASK_ROUTER` | `1` | `0`: every answer uses only the current part (or the packless fallback). Must be `0` or `1`. |
| `ASK_ROUTER_TIMEOUT` | `3.0` | Router call timeout in seconds. Must be > 0. |
| `ASK_GENERAL` | `1` | Kill switch for general-knowledge answers. `0` restores slides-only answers and declines; change the env and restart the container. Must be `0` or `1`. |
| `ASK_CONTEXT_TOKENS` | `32768` | The model server's `--max-model-len`. |
| `ASK_CHARS_PER_TOKEN` | `3.2` | Used only by the conservative prompt-size pre-check. Set offline from vLLM `/tokenize` (see `eval/README.md`, `--tokenize`). |
| `ASK_IMAGE_TOKENS` | `1600` | Token allowance per image tile of 1440x810 px. |
| `ASK_VOICE` | `0` | Spoken answers. `0` off, `owner` owner invites only, `1` everyone. Must be one of these. Use `ASK_WIDGET_VERSION=3` for the voice widget. |
| `ASK_VOICE_URL` | `""` | The speech service https URL (port 8450). |
| `ASK_VOICE_JUDGE` | `0` | `1` turns on the model faithfulness judge for spoken text. Must be `0` or `1`. |

The service refuses to start if `ASK_CONTEXT_TOKENS`, `ASK_CHARS_PER_TOKEN` or `ASK_IMAGE_TOKENS` is not above 0, or if any single-part prompt would not fit in `ASK_CONTEXT_TOKENS`. An unparsable value raises an error at start.

## Routes

Every route except `/healthz` needs the shared key in the `X-Ask-Key` header and answers 401 without it. Routes that act for a learner also need an `X-Ask-Invite` header holding a valid invite code and the header `X-Requested-With: ask-instructor`, otherwise 403.

- `GET /healthz` - returns `ok`; no key needed.
- `GET /me?module=<module>` - needs only the key (and the invite header, if any). Answers `200 {"allowed": false}` for a missing or unknown invite or a part with no pack (it never answers 403). Otherwise returns `allowed: true`, `ready` (whether Gemma is ready), `widget` (the widget URL), `label`, `no_ask` (the no-ask slides), `cross_part` (true when `ASK_ROUTER` is on and more than one pack is loaded) and `has_pack` (false for a packless module), `voice` (always present; true when spoken answers are available for this invite), `video` (always present; true when the talking video is available for this invite right now: switched on, voice available and the worker healthy) and `video_enabled` (always present; true when video is switched on for this invite, whatever the worker's health), and `intros` (always present; how many intro clips this invite can fetch from `GET /video?intro=<n>`, 0 when video is switched off for it). `label` and `no_ask` come from the pack or the packless entry.
- `POST /transcribe?module=<module>` - key, invite and header; body is `audio/webm` or `audio/mp4` audio; returns `text`, `audio_seconds` and a `tid`. A packless module is accepted and uses its fallback pack's terms.
- `POST /answer` - key, invite and header; JSON body with required `module`, `question` (1 to 500 characters, 1 to 1000 when `source` is `spoken`) and `source` (`spoken` or `typed`), and optional `slide_id`, `stage`, `learner`, `history` and `tid` (the `tid` from `/transcribe`), and `voice` (boolean; anything else, including `null`, is a 400). `module` may be a packless module. Returns the checked answer:

  ```json
  {"id": "...", "in_scope": true, "basis": "slides", "answer": "...",
   "citations": [{"slide_id": "anatomy", "number": 10, "title": "Anatomy of the Window", "module": "part3", "label": "Part 3"}]}
  ```

  `basis` is `slides`, `general` or `none`. A `none` answer is cut to its first 2 sentences and at most 300 characters. `slide_id` in a citation is the bare slide id; `module` and `label` say which part it belongs to. A slide in the module's no-ask list returns `not_here` (403). When audio was queued, the response also carries `speech_id`; it is absent otherwise.
- `GET /speech?id=<speech_id>` - key and invite (no `X-Requested-With` header needed). Returns the job status as JSON with `samples`, `rate`, `audio_ms` and `done` (plus `state`). `p=1` (Listen click) or `p=2` (auto-start) records the first play. `GET /speech?id=<speech_id>&from=<sample offset>` returns raw PCM from that sample offset (`application/octet-stream`); `p` is ignored there. A missing invite, an unknown, expired or other invite's id, a bad `from`, or voice off all give 404 `{"error": "gone"}`.
- `POST /feedback` - key, invite and header; JSON `{"id": ..., "rating": "up" | "down"}` for one of the invite's own answers; returns 204.
- `GET /log` - key and an invite with the `owner` role; returns the 200 most recent rows, optionally filtered by `name` and `module`.

## Spoken answers

When `ASK_VOICE` is on, an answer can also be spoken by the speech service. The text that is spoken is derived from the checked answer and passes a deterministic check first.

**What the deterministic check cannot catch** (stated in the README and accepted for rollout):
- negation or direction flips ("increases" vs "reduces");
- changed relationships between terms that are present ("the encoder feeds the decoder" reversed);
- wrong lowercase claims built from common words;
- an invented name at the start of a sentence that happens to be in `STARTERS`;
- emphasis or omission that misleads;
- a number word written as a compound ("twenty five" for written "25") is falsely rejected, which is safe: the answer simply has no audio.

## Relay settings

The course site's app needs three settings to reach this service: `ASK_SERVICE_URL` (the https URL of this service), `ASK_SERVICE_KEY` (the content of `service.key`) and `ASK_SERVICE_CERT_PEM` (the content of `tls/cert.pem`). Without all three the relay answers 404.

## Tests

```
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q
```

Run these from this folder. The tests need neither a GPU nor faster-whisper.

## Build a pack

```
python tools/build_pack.py --captures <captures> --out <data>/packs/<module> [--width 1440] [--max-height 1620]
```

The module, label, title, aliases and no-ask slides all come from the `capture.json` that `tools/capture_deck.py` wrote (they are set only in the recipe); `module` and `label` are required in it. The builder resizes each stage image to `--width` and crops it to the top `--max-height` pixels. It runs on a development machine (it needs `requirements.txt`) and writes `terms.candidates.txt` as the starting point for the hand-curated `terms.txt`. The image copies in only `tools/check_av.py`, for the build check; the pack and invite tools are run from a checkout or, for invites, with `python -m ask_service.invites`. Packs, `packless.json`, `rules.txt`, `canaries.txt` and `service.key` are read only when the service starts; restart the container after changing them.

## Capture a deck

```
python tools/capture_deck.py --recipe tools/capture_recipes/<m>.json --out build/captures/<m>
```

`--repo-root` is optional; by default it is found with `git rev-parse` from the tool's folder.

Prerequisites: `pip install -r requirements-capture.txt` and `playwright install chromium`; Node and npm on the machine (the tool runs `npm ci` when `node_modules` is missing, then `npm run build`); and a clean deck folder, because the tool records the git commit and stops if `git status --porcelain` shows changes under the recipe's `deck_dir`. The deck must publish `window.__LLM_SLIDE__` (the slide hook) and slide ids must be unique.

Exit codes: `0` ok; `2` a precondition failed (bad recipe, dirty deck folder, output folder not empty, `npm` build failed, Playwright not installed, deck never published its slide hook, repo root not found); `3` navigation or capture failure.

It writes `capture.json`, and per slide `<id>/meta.json`, `<id>/text.txt` and `<id>/stage<N>.png`. When it finishes it prints one line per slide (index, id, stage count, title). A line ending in `THIN` marks a slide whose stage-1 text is under 40 characters; check these by eye, as the slide may be mostly graphics.

## Eval

The eval harness, question set, scorer and run order are described in `eval/README.md`. It runs on the ask host against a staging copy of `/data` and shares the live model server, so run it outside class hours.

## Add a part

1. Write `tools/capture_recipes/<module>.json` (the only place where module, label, title, aliases and no-ask slides are written).
2. Capture: `python tools/capture_deck.py --recipe tools/capture_recipes/<module>.json --out build/captures/<module>`.
3. Build: `python tools/build_pack.py --captures build/captures/<module> --out build/packs/<module>`. Hand-curate `terms.txt` from `terms.candidates.txt` if wanted.
4. Run the eval against a staging copy of `/data` that includes the new pack, outside class hours (see `eval/README.md`).
5. Copy `build/packs/<module>` to `<data>/packs/<module>`. If the module was listed in `packless.json`, its entry becomes inert (the pack wins); deleting it is optional.
6. Restart the container. No code change is needed.

## Add an invite

```
docker exec ask-service python -m ask_service.invites add --file /data/invites.tsv --name "<name>" --base-url https://<course-site>/part4/
```

This prints one link. Add `--role owner` for the instructor. The command runs inside the running container, so `/data/invites.tsv` is the container path of `<data>/invites.tsv`. The file is created owned by root with mode 600, so editing it on the host needs root. Removing a line revokes that invite without a restart.

## Run

```
docker build -t ask-service .
docker run -d --name ask-service --gpus all --network host -v <data>:/data --restart unless-stopped ask-service
```

A single gunicorn worker is required because limits and short-lived state are kept in memory.

PyAV is pinned below 18 in `requirements-gpu.txt` because faster-whisper 1.x passes `metadata_errors` to `av.open`, which newer PyAV rejects; the image build checks this.

## Rollback

Roll back the image, `rules.txt` and `part4.orig` together, and move `packless.json` aside. The old image with the new rules sends `{answer_policy}` literally in the prompt. The new image with the old rules refuses to start. To stop general answers only, restart with `ASK_GENERAL=0` (spec section 16.3). To stop spoken answers only: `sudo systemctl stop ask-voice` (instant, on the speech host) or set `ASK_VOICE=0` and restart.
