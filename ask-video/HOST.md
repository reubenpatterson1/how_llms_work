# Host facts (video host, B0)

## Host

- g6e.xlarge, us-west-2, Ubuntu 22.04 Deep Learning AMI, service user `ubuntu`.
- NVIDIA driver 595.112.07; GPU NVIDIA L40S (compute capability 8.9, 46068 MiB); CUDA 13.2 (runtime reported by nvidia-smi).
- Python 3.10.22 (FlashHead environment).

## Model

- FlashHead Lite, `VIDEO_SLOTS=3`.
- FlashHead commit 8ca0f753181ec972eb6eff8455638f0878a74317 (`flashhead-commit` in `host-facts.txt`).
- `tgt_fps` = 25 (the `fps` of every B0 `flashhead/lite` online stream record).
- `FLASHHEAD_LOSSY_ACCEL` unset.

## B0 numbers

Spec 7.1 Lite rows (online mode, paced feeder, clips of 15, 30 and 45 s; per-concurrency minimum speed and maximum first frame; start buffer for the 45 s clip):

| Run | c1 speed / first frame | c2 | c3 | Start buffer | Slots |
| --- | --- | --- | --- | --- | --- |
| FlashHead Lite | 3.25x / 500 ms | 2.29x / 743 ms | 1.55x / 946 ms | 1000 ms | 3, PASS |
| FlashHead Lite, re-run folder | 3.24x / 499 ms | 2.11x / 729 ms | 1.54x / 947 ms | 1000 ms | 3, PASS |

The first row is reproduced from the main `results.jsonl`. The re-run row is restated from spec 7.1.

- Peak VRAM per process, FlashHead Lite at c3: 6288 MiB (maximum `peak_vram_mib` over the c3 records).
- Encoder probe (libx264, 45 s at 25 fps, `cpu_pct_per_stream` / `realtime`):

| Concurrency | cpu_pct_per_stream | realtime |
| --- | --- | --- |
| 1 | 12.6 | True |
| 2 | 11.8 | True |
| 3 | 12.0 | True |

## Environment

Frozen into `requirements.lock.txt` from the B0 FlashHead environment. Pins that matter:

- `torch==2.7.1+cu128`
- `flash_attn==2.8.0.post2`
- `numpy==1.26.4`
- `mediapipe==0.10.15`
- `opencv-python==4.11.0.86`
- `xfuser==0.4.5`

Not pinned by pip: (none; every line of the B0 freeze was a plain `name==version` pin and none was dropped)

## Layout

Root `/mnt/video`, service port 8460.

| Path | Contents |
| --- | --- |
| `releases/<sha>/` | extracted release |
| `current` | symlink to `releases/<sha>/ask-video` |
| `envs/ask-video/` | conda environment cloned from the B0 FlashHead environment |
| `models/SoulX-FlashHead/` | FlashHead repository and weights |
| `identities/reuben/` | `source.png`, `idle.mp4`, `SHA256SUMS` (mode 600) |
| `secrets/` | `video.key`, `ask-cert.sha256` (mode 600) |
| `tls/` | `key.pem` (600), `cert.pem` (644) |

## Cold start

cold-start: boot_to_ready_s=535 load_warm_s=365.6 console_to_running_s=10 decision=always-on (owner, 2026-12-21)

note: boot_to_ready_s is an upper bound from the B0 bench (boot plus load_warm_s, including the owner's login delay); the spec 12 bar of 180 s is not met, so the host stays always-on, and O9 on the installed service replaces the figure.
