# Ask service

## What this is

A small Flask service that runs next to a local Gemma server on a GPU machine. It answers a learner's question about one course part from that part's slides (a "knowledge pack"). It takes typed or spoken questions (speech-to-text with faster-whisper on the same GPU), checks each answer, and logs it. It is meant to be reached only through the course site's relay, which holds the shared key; the port should also be closed to everything else at the network level. Only browsers holding an invite are served.

## Data folder

The service reads and writes everything under `/data` (set by `ASK_DATA_DIR`):

- `packs/<module>/` - one knowledge pack per course part, built by `tools/build_pack.py`. Holds `pack.json`, `img/` and an optional hand-curated `terms.txt`.
- `rules.txt` - required. The model's instructions; `{label}` is replaced by the part's label.
- `canaries.txt` - one phrase per line that must never appear in an answer. Without it (or if it is empty) the leak check is off and a warning is logged at start.
- `invites.tsv` - tab-separated code, name, role.
- `service.key` - required. The shared key, at least 32 characters.
- `tls/cert.pem` and `tls/key.pem` - required. The certificate and key gunicorn serves with; the server does not start without them.
- `log.sqlite3` - created on first start. Questions and answers, never audio.
- `models/` - download cache for the speech model.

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

## Routes

Every route except `/healthz` needs the shared key in the `X-Ask-Key` header and answers 401 without it. Routes that act for a learner also need an `X-Ask-Invite` header holding a valid invite code and the header `X-Requested-With: ask-instructor`, otherwise 403.

- `GET /healthz` - returns `ok`; no key needed.
- `GET /me?module=<module>` - needs only the key (and the invite header, if any). Answers `200 {"allowed": false}` for a missing or unknown invite or a part with no pack (it never answers 403). Otherwise says whether Gemma is ready and gives the widget URL, the label and the no-ask slides.
- `POST /transcribe?module=<module>` - key, invite and header; body is `audio/webm` or `audio/mp4` audio; returns `text`, `audio_seconds` and a `tid`.
- `POST /answer` - key, invite and header; JSON body with required `module`, `question` (1 to 500 characters) and `source` (`spoken` or `typed`), and optional `slide_id`, `stage`, `learner`, `history` and `tid` (the `tid` from `/transcribe`); returns the checked answer.
- `POST /feedback` - key, invite and header; JSON `{"id": ..., "rating": "up" | "down"}` for one of the invite's own answers; returns 204.
- `GET /log` - key and an invite with the `owner` role; returns the 200 most recent rows, optionally filtered by `name` and `module`.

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
python tools/build_pack.py --captures <captures> --out <data>/packs/<module> --module <module> --label "<label>" [--no-ask <slide> ...] [--width 1440]
```

The builder runs on a development machine (it needs `requirements.txt`) and writes `terms.candidates.txt` as the starting point for the hand-curated `terms.txt`. The image copies in only `tools/check_av.py`, for the build check; the pack and invite tools are run from a checkout or, for invites, with `python -m ask_service.invites`. Packs, `rules.txt`, `canaries.txt` and `service.key` are read only when the service starts; restart the container after changing them.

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
