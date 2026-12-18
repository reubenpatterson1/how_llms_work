# ask-voice

Speech service for "Ask the instructor" Phase 2. It is stateless: text in, audio out: it serves both `/v1/render` (a finished WAV) and `/v1/stream` (framed PCM). Phase 3 (video generation) can reuse it as is. It runs on one dedicated GPU of the test node (GPU 2) behind TLS on port 8450.

Nothing here may hold the voice reference, its transcript, keys or certificates; `.gitignore` and `tests/test_hygiene.py` enforce this.

## API (spec 6.5)

- `GET /healthz`: `200 ok` once the model is loaded and warmed, `503` before then. No key.
- `POST /v1/render`: header `X-Voice-Key`; JSON `{"text": 1-600 chars, "voice": "reuben", "style": "teacher_warm"}`. Returns `200 audio/wav` (mono 16-bit PCM at the model's native rate) with headers `X-Audio-Seconds` and `X-Render-Ms`.
- `POST /v1/stream`: same headers, body and limit as `/v1/render`. Returns `200 application/octet-stream` of framed PCM (`X-Audio-Format: pcm_s16le_framed`): each frame is a 4-byte little-endian length followed by that many bytes of mono 16-bit PCM at the rate in `X-Sample-Rate`; a zero-length frame is the end marker, and a stream that ends without it failed part-way. `/v1/render` stays for Phase 3 and tools.
- `GET /healthz` returns `503 stuck` (`{"error": "stuck"}`) when a request has held the speech lock for more than 45 s.
- Errors are JSON `{"error": code}`: 400 `bad_request`, 401 `unauthorized`, 503 `busy` or `not_ready`, 500 `failed`.
- One log line per render or stream: status, text length, audio seconds, render ms (streams add `complete=0|1`, 1 only when the end marker was sent). Never the text, never the key.

## Host layout (`/mnt/qwen/tts`)

| Path | Mode | Contents |
| --- | --- | --- |
| `releases/<sha>/` | default | extracted release |
| `current` | symlink | `releases/<sha>/ask-voice` |
| `venv-svc/` | default | service venv |
| `voices/`, `voices/reuben/` | 700 | `ref.wav`, `ref.txt`, `SHA256SUMS` (files 600) |
| `secrets/` | 700 | `voice.key` (600) |
| `tls/` | 700 | `key.pem` (600), `cert.pem` (644) |

## Install

Run by you on the speech host, on a real terminal, typing `yes` at each prompt:

```
bash <extracted>/ask-voice/deploy/install.sh --sha <sha> --archive <path>/ask-voice-<sha>.tar --gpu 2 --bind <private-ip>:8450 --revision <rev>
```

Before the first prompt it prints the chosen GPU's state and refuses (exit 2) if that GPU already uses more than 2048 MiB, unless you pass `--force-busy-gpu`. When ask-voice is already running (re-run or upgrade), its own model memory makes the GPU read busy: confirm from the process list printed in the plan that the PIDs on that GPU are ask-voice's before using `--force-busy-gpu`. If you decline the unit prompt, `current` already points at the new release: rerun to finish, or `ln -sfn` back. It is idempotent, never overwrites an existing key, certificate or voice file, and never enables, starts, stops or restarts the service. Then:

1. Install the voice reference as `voices/reuben/ref.wav` and `ref.txt` (mode 600) and write `SHA256SUMS`.
2. Create `secrets/voice.key` (`umask 077`).
3. `sudo systemctl enable --now ask-voice`, then `journalctl -u ask-voice -n 20` until the model has loaded.
4. `bash /mnt/qwen/tts/current/deploy/smoke.sh --bind <private-ip>:8450`, listen to the WAV, delete it.
5. Check `nvidia-smi`: the service appears only on its assigned GPU.

The unit sets `CUDA_DEVICE_ORDER=PCI_BUS_ID` and `CUDA_VISIBLE_DEVICES=<gpu>`: the node is shared, and device numbering must match `nvidia-smi`'s PCI order.

## Operations notes

- A render that hangs (GPU fault) keeps the service answering `503 busy` until the unit is restarted: `sudo systemctl restart ask-voice`.
- Never paste startup tracebacks or journal output into Jira (Jira comments are public) or git.
- Accepted risk for the first release (spec 8, "Steered-answer abuse"): a learner can steer the written answer, and therefore what this service speaks in the cloned voice; there is no novelty limit yet, so start live tests with `ASK_VOICE=owner` and audit the `spoken` log column.

## Rollback (spec 10)

- Instant: `sudo systemctl stop ask-voice`. Within 5 s every answer is text-only, with no ask-service change.
- Config: `ASK_VOICE=0` on the ask container and restart.
- Speech service: `ln -sfn releases/<previous sha>/ask-voice /mnt/qwen/tts/current && sudo systemctl restart ask-voice`, or `sudo systemctl disable --now ask-voice`.
- Network: revoke the 8450 security-group rule.

## Migration to the new EC2 (spec 10)

1. Portable inputs: `requirements.lock.txt` and `HOST.md`; `rsync -a /mnt/qwen/hf-tts/ <new>:/mnt/qwen/hf-tts/` (check `refs/main` equals the pinned revision); the voice folder, verified with `sha256sum -c SHA256SUMS`.
2. On the new host run `install.sh` with its own `--gpu` and `--bind`.
3. A new certificate (generated when `tls/` is empty) and a new `voice.key`, copied to the ask host.
4. Re-run the health, fault, kill-switch and GPU-isolation checks, then point `ASK_VOICE_URL` at the new address.
5. On the old node: `sudo systemctl disable --now ask-voice`, `shred -u` the voice files and secrets, remove the folders, and revoke the 8450 rule.
