# ask-video

Talking-head video worker for "Ask the instructor" Phase 3. It runs FlashHead Lite with 3 render slots on one L40S, behind TLS on port 8460. It pulls the speech PCM from the ask host (`/video-pcm`) and returns fMP4 chunks. B0 numbers and the frozen environment are in `HOST.md`.

Claude never runs install.sh. Every step that touches the host is run by you, on a real terminal, typing `yes` at each prompt. Nothing is enabled, started, stopped or restarted by the scripts.

Keep the repository clean: never put the photo, the idle loop or the key in git. `.gitignore` and `tests/test_hygiene.py` enforce this.

## Layout (`/mnt/video`)

See `HOST.md` for the table: `releases/<sha>/`, `current`, `envs/ask-video/`, `identities/`, `secrets/`, `tls/`.

## Owner-run order

The exact steps (O1 pack, O2 install, O3-O8 key, identity, idle loop, fingerprint, start, smoke) are in the plan `docs/superpowers/plans/2026-12-20-ask-video-build.md`, wave W3.

- Pack (`bash ask-video/deploy/pack.sh <sha>`) writes `.claude/ask-video-work/ask-video-<sha>.tar` and its `.sha256`.
- Install: `bash <extracted>/ask-video/deploy/install.sh --sha <sha> --archive <tar> --bind <private-ip>:8460 --pcm-url https://<ask-private-ip>:8443/video-pcm --slots 3 --conda <conda> --src-env <flashhead-env>`.
- Use the instance's PRIVATE VPC address for `--bind` and `--pcm-url`, never a public one. The address can change when the instance is stopped and started: if it does, run the install step again with the new address (the unit is rendered again and asks for a second `yes`). The TLS certificate is generated for the bind address and is never overwritten, so delete the old `tls/cert.pem` and `tls/key.pem` by hand first if the bind address changed, then re-run, and refresh the fingerprint on the ask host.
- Smoke: `bash /mnt/video/current/deploy/smoke.sh --bind <private-ip>:8460`.

## Rollback

Point `current` back at the previous release (`ln -sfn releases/<old-sha>/ask-video /mnt/video/current`), then `sudo systemctl restart ask-video`. Releases are never deleted by the scripts. To stop the feature, `sudo systemctl disable --now ask-video`; the ask service then falls back to audio only.
