# Ask service

## What this is

A small Flask service that runs next to a local Gemma server on a GPU machine. It answers a learner's question about one course part from that part's slides (a "knowledge pack"). It takes typed or spoken questions (speech-to-text with faster-whisper on the same GPU), checks each answer, and logs it. It is reached only through the course site's relay with a shared key, and only by browsers holding an invite.

## Data folder

The service reads and writes everything under `/data` (set by `ASK_DATA_DIR`):

- `packs/<module>/` - one knowledge pack per course part, built by `tools/build_pack.py`. Holds `pack.json`, `img/` and an optional hand-curated `terms.txt`.
- `rules.txt` - required. The model's instructions; `{label}` is replaced by the part's label.
- `canaries.txt` - optional. One phrase per line that must never appear in an answer.
- `invites.tsv` - tab-separated code, name, role.
- `service.key` - required. The shared key, at least 32 characters.
- `tls/cert.pem` and `tls/key.pem` - the certificate and key gunicorn serves with.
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
| `ASK_SECOND_IMAGE` | `1` | Any value except `0` turns the second image on. |
| `ASK_STT` | `whisper` | Speech-to-text backend. |

## Routes

Every route except `/healthz` needs the shared key in the `X-Ask-Key` header and answers 401 without it. Routes that act for a learner also need an `X-Ask-Invite` header holding a valid invite code and a non-empty `X-Requested-With` header, otherwise 403.

- `GET /healthz` - returns `ok`; no key needed.
- `GET /me?module=<module>` - key and invite; says whether this invite may ask about the module, whether Gemma is ready, and gives the widget URL, the label and the no-ask slides.
- `POST /transcribe?module=<module>` - key, invite and header; body is `audio/webm` or `audio/mp4` audio; returns the transcribed text.
- `POST /answer` - key, invite and header; JSON body with `module`, `question` (1 to 500 characters), `source`, `slide_id`, `stage`, `learner`, `history`, `tid`; returns the checked answer.
- `POST /feedback` - key, invite and header; JSON `{"id": ..., "rating": "up" | "down"}` for one of the invite's own answers; returns 204.
- `GET /log` - key and an invite with the `owner` role; returns the 200 most recent rows, optionally filtered by `name` and `module`.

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

## Add an invite

```
python -m ask_service.invites add --file /data/invites.tsv --name "<name>" --base-url https://<course-site>/part4/
```

This prints one link. Add `--role owner` for the instructor. Removing the line from the file revokes the invite without a restart.

## Run

```
docker build -t ask-service .
docker run -d --name ask-service --gpus all --network host -v <data>:/data --restart unless-stopped ask-service
```

A single gunicorn worker is required because limits and short-lived state are kept in memory.
