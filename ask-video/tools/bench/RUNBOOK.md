# B0 benchmark runbook (owner)

**Cost reminder (read first).** The benchmark instance is billed while it is running (always-on is about $1,640/month on a g6e.2xlarge, to be verified). Turn it down manually when testing is done. Claude never changes security groups, and Claude never runs these scripts on the instance: you run everything below.

Placeholders: `<sha>` is the packed commit, `<date>` is today's date, `<ditto-python>` and `<flashhead-python>` are the interpreters of the two environments, `<ab-kit>` is your `ab-kit` folder, `<repo>` is the checkout of the FlashHead repository. No hostnames, addresses, account ids or tokens go into any file.

## 0. Instance (owner)

- g6e.2xlarge in us-west-2, Deep Learning Base GPU AMI (Ubuntu 22.04), root gp3 of 100 GB, data gp3 of 200 GB mounted at `/mnt/video`.
- Access by SSM only; egress open for setup. B0 needs no inbound rule. Claude never touches security groups.
- Add the data volume to `/etc/fstab` (by UUID, with `nofail`) so `/mnt/video` is mounted again after a stop and start. A reboot clears every exported variable, so you re-export them for step 9.
- File transfer is SSH over an SSM port-forward (or `scp` through it). No S3: the likeness is never stored in S3.
- Preflight on the instance:
  - `nvidia-smi --query-gpu=name,compute_cap --format=csv,noheader` shows the L40S and `8.9`.
  - `ffmpeg -hide_banner -encoders | grep libx264` finds the encoder (imageio and the benchmark need it).
  - The ffmpeg that imageio uses also has it: `$BENCH_PYTHON -c "import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())"` (run it with the FlashHead and the Ditto interpreters), then `<that path> -hide_banner -encoders | grep libx264`.
  - `echo "FLASHHEAD_LOSSY_ACCEL=${FLASHHEAD_LOSSY_ACCEL:-unset}"`. FlashHead Pro's speed depends on this variable (upstream README: 30.6 vs 20.2 FPS); the baseline run leaves it unset (see step 7). It is recorded in `host-facts.txt` and printed at the top of every matrix run; keep it identical across runs.
  - `nvidia-smi` lists no stray python processes. Kill leftovers before every run: benchmark child processes can outlive a dropped SSH session and keep holding GPU memory.

## 1. Pack (Claude locally, after your go; then you copy)

Claude, in the repository:

```
mkdir -p .claude/ask-video-work
git archive --format=tar -o .claude/ask-video-work/bench-<sha>.tar <sha> ask-video
cd .claude/ask-video-work && shasum -a 256 bench-<sha>.tar > bench-<sha>.tar.sha256
```

You: copy both files to `/mnt/video/bench/` over the SSM-forwarded SSH, then on the instance:

```
cd /mnt/video/bench && sha256sum -c bench-<sha>.tar.sha256
mkdir -p /mnt/video/bench/<sha> && tar -xf bench-<sha>.tar -C /mnt/video/bench/<sha>
cd /mnt/video/bench/<sha>/ask-video/tools/bench
```

## 2. Environments

All locations are absolute and match step 3. Set them first (they are repeated in step 3):

```
export DITTO_REPO=/mnt/video/models/ditto-talkinghead
export FLASHHEAD_REPO=/mnt/video/models/SoulX-FlashHead
mkdir -p /mnt/video/models
```

Tools: `sudo apt-get update && sudo apt-get install -y git git-lfs ffmpeg tmux`. Check that conda exists with `conda --version`; if not (the Deep Learning AMI may not ship it), install Miniconda from the official installer into `/mnt/video/miniconda3` and run `/mnt/video/miniconda3/bin/conda init bash`, then open a new shell.

Ditto (Python 3.10, `tensorrt==8.6.1` per the upstream README):

```
git lfs install
git clone https://github.com/antgroup/ditto-talkinghead "$DITTO_REPO"
git clone https://huggingface.co/digital-avatar/ditto-talkinghead "$DITTO_REPO/checkpoints"
cd "$DITTO_REPO" && conda env create -f environment.yaml
conda activate ditto
```

(`ditto` is the env name in the upstream `environment.yaml`; use the name it declares if that differs. Note the interpreter with `which python` and use it as `<ditto-python>`.)

Check that the checkpoints are real files and not LFS pointer stubs BEFORE the TensorRT rebuild in step 5:

```
cd "$DITTO_REPO/checkpoints" && git lfs ls-files | head
find ditto_onnx ditto_pytorch -type f -size -1M | head   # expect no model file listed
head -c 200 ditto_cfg/v0.4_hubert_cfg_pytorch.pkl | head -c 80   # a stub would start with "version https://git-lfs"
```

If a stub shows up, run `git lfs pull` inside `$DITTO_REPO/checkpoints`.

FlashHead (Python 3.10, torch 2.7.1 on cu128, `flash_attn==2.8.0.post2`):

```
git clone https://github.com/Soul-AILab/SoulX-FlashHead "$FLASHHEAD_REPO"
conda create -y -n flashhead python=3.10 && conda activate flashhead
pip install torch==2.7.1 torchvision==0.22.1 --index-url https://download.pytorch.org/whl/cu128
pip install -r "$FLASHHEAD_REPO/requirements.txt"
pip install flash_attn==2.8.0.post2 --no-build-isolation
pip install -U "huggingface_hub[cli]"
huggingface-cli download Soul-AILab/SoulX-FlashHead-1_3B --local-dir "$FLASHHEAD_REPO/models/SoulX-FlashHead-1_3B"
huggingface-cli download facebook/wav2vec2-base-960h --local-dir "$FLASHHEAD_REPO/models/wav2vec2-base-960h"
```

Note `which python` inside that env as `<flashhead-python>`. Any HF login is interactive and is never written to a file. To keep the weights elsewhere, export `FLASHHEAD_CKPT` and `FLASHHEAD_WAV2VEC` as absolute paths instead. If a download command differs from the upstream README (lines for the two weights), follow the README.

Afterwards: `export HF_HUB_OFFLINE=1 CUDA_VISIBLE_DEVICES=0`.

## 3. Environment block

Run everything below inside `tmux` (or under `nohup`) so a dropped SSH session does not orphan GPU processes.

```
export BENCH_OUT=/mnt/video/bench-out/<date>
export BENCH_SOURCE=/mnt/video/bench-in/still_512.png
export BENCH_CLIPS=/mnt/video/bench-in/clips
export DITTO_REPO=/mnt/video/models/ditto-talkinghead
export DITTO_DATA_ROOT_TRT=$DITTO_REPO/checkpoints/ditto_trt_sm89
export DITTO_DATA_ROOT_PT=$DITTO_REPO/checkpoints/ditto_pytorch
export DITTO_CFG_TRT=$DITTO_REPO/checkpoints/ditto_cfg/v0.4_hubert_cfg_trt.pkl
export DITTO_CFG_TRT_ONLINE=$DITTO_REPO/checkpoints/ditto_cfg/v0.4_hubert_cfg_trt_online.pkl
export DITTO_CFG_PT=$DITTO_REPO/checkpoints/ditto_cfg/v0.4_hubert_cfg_pytorch.pkl
# DITTO_CFG_PT_ONLINE: leave unset unless an online PyTorch config exists
export FLASHHEAD_REPO=/mnt/video/models/SoulX-FlashHead
export DITTO_PYTHON=<ditto-python>
export FLASHHEAD_PYTHON=<flashhead-python>
export BENCH_PYTHON=python3
mkdir -p "$BENCH_OUT"
```

A missing path makes that variant record `skipped`, which the evaluator reports as a failure.

## 4. Inputs

```
install -d -m 700 /mnt/video/bench-in
```

Copy over the SSM-forwarded SSH (mode 600): `<ab-kit>/characters/reuben/still_512.png`, `still_640.png`, `~/training-videos/me.jpg`, and from `<ab-kit>/results/reuben_photo/` the files `pilot_clip3_8steps.mp4` and `pilot_audio.wav`, plus the cached Phase 2 TTS WAVs. Then:

```
chmod 600 /mnt/video/bench-in/*
ffmpeg -i /mnt/video/bench-in/pilot_audio.wav -ac 1 -c:a pcm_s16le /mnt/video/bench-in/pilot_audio_mono.wav
mv /mnt/video/bench-in/pilot_audio_mono.wav /mnt/video/bench-in/pilot_audio.wav
$BENCH_PYTHON prep_inputs.py --wav <w1> --wav <w2> --out "$BENCH_CLIPS"
```

## 5. TensorRT rebuild

```
bash trt_rebuild.sh
```

It refuses to run unless the GPU is sm_89 and never overwrites existing engines. After a failed build, run `rm -rf "$DITTO_DATA_ROOT_TRT"` before retrying.

## 6. Dry run

```
BENCH_MODELS=fake/fake BENCH_ENCODER=0 BENCH_OUT=$BENCH_OUT/dry bash run_matrix.sh
```

Expect `verdict PENDING` for `fake/fake`, and `"gpu": "NVIDIA L40S"` and `"compute_cap": "8.9"` in the host record of `$BENCH_OUT/dry/results.jsonl`.

## 7. Matrix (runs 1-2)

Check `nvidia-smi` for stray python processes first (kill leftovers), then, inside `tmux`. FlashHead Pro runs FIRST with `FLASHHEAD_LOSSY_ACCEL` unset (quality baseline):

```
unset FLASHHEAD_LOSSY_ACCEL
mkdir -p "$BENCH_OUT"
BENCH_MODELS="flashhead/pro ditto/trt ditto/pytorch flashhead/lite" bash run_matrix.sh 2>&1 | tee "$BENCH_OUT/matrix.log"
```

A failed run prints `run failed: ... (continuing)` and the loop goes on. The encoder probe and the evaluation run at the end.

Only if Pro misses the real-time bar, re-run Pro with the accelerator into a separate folder and judge its quality by eye (step 11):

```
# TODO owner: use the FLASHHEAD_LOSSY_ACCEL value documented in the upstream README (see the upstream README)
export FLASHHEAD_LOSSY_ACCEL=<value from the upstream README>
BENCH_OUT=$BENCH_OUT/accel BENCH_MODELS=flashhead/pro BENCH_ENCODER=0 bash run_matrix.sh 2>&1 | tee -a "$BENCH_OUT/matrix.log"
unset FLASHHEAD_LOSSY_ACCEL
```

**Re-runs.** `evaluate.py` reports FAIL for any failed run record forever, so after killing strays or fixing something, never re-run into the same folder: use a NEW folder (for example `BENCH_OUT=/mnt/video/bench-out/<date>-r2`, and `mkdir -p` it). `evaluate.py` accepts several results files, so a re-run folder is judged on its own with `$BENCH_PYTHON evaluate.py "$BENCH_OUT-r2/results.jsonl"`, or together with other folders by listing the files.

## 8. Optional crop check

One Ditto TensorRT online c1 run with the 640 crop:

```
BENCH_OUT=$BENCH_OUT/crop640 BENCH_SOURCE=/mnt/video/bench-in/still_640.png BENCH_MODELS=ditto/trt BENCH_MODES=online BENCH_CONCURRENCY=1 BENCH_ENCODER=0 bash run_matrix.sh
```

## 9. Cold start

Stop and start the instance. Note the console start time separately (the record counts from kernel boot). Right after connecting, the shell is fresh: the data volume must be mounted again (fstab entry, check with `mountpoint /mnt/video`), and every exported variable is gone. Open `tmux`, re-export the variables of step 3 (including `DITTO_*`, `FLASHHEAD_*`, `BENCH_*`, `<ditto-python>` and `<flashhead-python>`) and `export HF_HUB_OFFLINE=1 CUDA_VISIBLE_DEVICES=0`, then go back to the scripts and run each passing variant with that model's own interpreter, and the source image:

```
cd /mnt/video/bench/<sha>/ask-video/tools/bench
"$DITTO_PYTHON" run.py --model ditto --variant trt --mode online --concurrency 3 --cold-start --source "$BENCH_SOURCE" --out "$BENCH_OUT"
"$FLASHHEAD_PYTHON" run.py --model flashhead --variant lite --mode online --concurrency 3 --cold-start --source "$BENCH_SOURCE" --out "$BENCH_OUT"
"$FLASHHEAD_PYTHON" run.py --model flashhead --variant pro --mode online --concurrency 3 --cold-start --source "$BENCH_SOURCE" --out "$BENCH_OUT"
```

Run only the lines of the variants that passed (use `ditto --variant pytorch` with `$DITTO_PYTHON` if that one passed). `--source` is required; without it the run exits with code 2.

## 10. Optional runs 3-4

```
$BENCH_PYTHON timed_cmd.py --name musetalk-1.5 --media <result.mp4> --out "$BENCH_OUT" -- <MuseTalk 1.5 inference command per its README, 20 s neutral clip>
$BENCH_PYTHON timed_cmd.py --name ltx-2.5-a2v-25s --media <result.mp4> --out "$BENCH_OUT" -- <owner's LTX-2.5 a2v command: distilled, fp8-cast, 768x448>
$BENCH_PYTHON timed_cmd.py --name ltx-2.5-a2v-2s --media <result.mp4> --out "$BENCH_OUT" -- <owner's LTX-2.5 a2v command: distilled, fp8-cast, 768x448>
```

## 11. Blind review (run 5)

Offline c1 renders from the reference's own audio, so the speech is identical on both sides. Use each model's own interpreter, and `--render-out` keeps the mp4:

```
<ditto-python> run.py --model ditto --variant trt --mode offline --concurrency 1 --wav /mnt/video/bench-in/pilot_audio.wav --source "$BENCH_SOURCE" --out "$BENCH_OUT" --render-out "$BENCH_OUT/review"
<flashhead-python> run.py --model flashhead --variant lite --mode offline --concurrency 1 --wav /mnt/video/bench-in/pilot_audio.wav --source "$BENCH_SOURCE" --out "$BENCH_OUT" --render-out "$BENCH_OUT/review"
<flashhead-python> run.py --model flashhead --variant pro --mode offline --concurrency 1 --wav /mnt/video/bench-in/pilot_audio.wav --source "$BENCH_SOURCE" --out "$BENCH_OUT" --render-out "$BENCH_OUT/review"
```

Then:

```
$BENCH_PYTHON blind_prep.py --reference /mnt/video/bench-in/pilot_clip3_8steps.mp4 --candidate ditto/trt=<render> --candidate flashhead/lite=<render> --candidate flashhead/pro=<render> [--candidate musetalk=<render>] --out "$BENCH_OUT/blind" --key "$BENCH_OUT/blind-key.json"
```

`blind_prep.py` crops every input to a centred square, scales it to 512x512 at 25 fps, strips metadata, and keeps only the reference's audio on every pair. Pairs are cut to the shorter clip. Copy `blind/` to your laptop outside any git folder, fill in `ratings.csv`, and only then open the key.

## 12. Verdict

```
$BENCH_PYTHON evaluate.py "$BENCH_OUT/results.jsonl" --look-ok <model/variant>
```

- `PASS` with 3 or 2 slots: approach 1 with that model, and `VIDEO_SLOTS` is the slot count.
- `FAIL` for every variant: stop, approach 2.
- A model with the best look but `FAIL`: the owner decides.

## 13. Hand-back

```
bash host_facts.sh "$BENCH_OUT"
```

Copy only `results.jsonl`, the evaluate output, `host-facts.txt` and the two lock files (`requirements-ditto.lock.txt`, `requirements-flashhead.lock.txt`) to `.claude/ask-video-work/b0/`: never media or keys. Claude checks them for hostnames, addresses and tokens before anything is committed.

## 14. Cleanup

```
find /mnt/video/bench-in -type f -exec shred -u {} + && rm -rf /mnt/video/bench-in
rm -rf "$BENCH_OUT/review" "$BENCH_OUT/blind" /tmp/bench-ditto-* /tmp/bench-flashhead-*
rm -f <the MuseTalk and LTX output media (they show your face)>
```

Delete the laptop copy of the pairs after the verdict. Snapshot the data volume.

**Last reminder.** The instance keeps billing until you turn it down: stop or terminate it yourself when testing is complete. Claude never changes security groups.
