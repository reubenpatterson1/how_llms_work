# B0 benchmark runbook (owner)

**Cost reminder (read first).** The benchmark instance is billed while it is running (always-on is about $1,640/month on a g6e.2xlarge, to be verified). Turn it down manually when testing is done. Claude never changes security groups, and Claude never runs these scripts on the instance: you run everything below.

Placeholders: `<sha>` is the packed commit, `<date>` is today's date, `<ditto-python>` and `<flashhead-python>` are the interpreters of the two environments, `<ab-kit>` is your `ab-kit` folder, `<repo>` is the checkout of the FlashHead repository. No hostnames, addresses, account ids or tokens go into any file.

## 0. Instance (owner)

- g6e.2xlarge in us-west-2, Deep Learning Base GPU AMI (Ubuntu 22.04), root gp3 of 100 GB, data gp3 of 200 GB mounted at `/mnt/video`.
- Access by SSM only; egress open for setup. B0 needs no inbound rule. Claude never touches security groups.
- Add the data volume to `/etc/fstab` (by UUID, with `nofail`) so `/mnt/video` is mounted again after a stop and start. A reboot clears every exported variable, so you re-export them for step 10.
- File transfer is SSH over an SSM port-forward (or `scp` through it). No S3: the likeness is never stored in S3.
- Preflight on the instance:
  - `nvidia-smi --query-gpu=name,compute_cap --format=csv,noheader` shows the L40S and `8.9`.
  - `ffmpeg -hide_banner -encoders | grep libx264` finds the encoder (imageio and the benchmark need it).
  - `echo "FLASHHEAD_LOSSY_ACCEL=${FLASHHEAD_LOSSY_ACCEL:-unset}"`. FlashHead Pro's speed depends on this variable (upstream README: 30.6 vs 20.2 FPS); the baseline run leaves it unset (see step 7). It is recorded in `host-facts.txt` and printed at the top of every matrix run; keep it identical across runs EXCEPT the documented accel re-run of step 7 (`FLASHHEAD_LOSSY_ACCEL=1`).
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

All locations are absolute and match step 3. Write the exports to a file on the data volume and `source` it now, in every new shell (including the fresh shell opened below), and after the step-10 reboot:

```
mkdir -p /mnt/video/models
cat > /mnt/video/bench.env <<'EOF'
export DITTO_REPO=/mnt/video/models/ditto-talkinghead
export FLASHHEAD_REPO=/mnt/video/models/SoulX-FlashHead
EOF
source /mnt/video/bench.env
```

Step 3 appends the rest of the variables to this same file.

Tools: `sudo apt-get update && sudo apt-get install -y git git-lfs ffmpeg tmux`. Check that conda exists with `conda --version`; if not (the Deep Learning AMI may not ship it), install Miniconda from the official installer into `/mnt/video/miniconda3` and run `/mnt/video/miniconda3/bin/conda init bash`, then open a new shell and run `source /mnt/video/bench.env` again.

Ditto (Python 3.10, `tensorrt==8.6.1` per the upstream README):

```
git lfs install
git clone https://github.com/antgroup/ditto-talkinghead "$DITTO_REPO"
git clone https://huggingface.co/digital-avatar/ditto-talkinghead "$DITTO_REPO/checkpoints"
cd "$DITTO_REPO" && conda env create -f environment.yaml
conda activate ditto
```

Ditto TensorRT needs cuDNN 8 (the DLAMI ships cuDNN 9). Install the cuDNN 8.9.x wheel into a directory on the data volume, put its lib dir first on `LD_LIBRARY_PATH` in `bench.env`, and make `polygraphy` (installed in the ditto env) available on `PATH`. Without cuDNN 8 the upstream converter fails on `libcudnn.so.8` but still prints success.

(`ditto` is the env name in the upstream `environment.yaml`; use the name it declares if that differs. Note the interpreter with `which python` and use it as `<ditto-python>`.)

Check that the checkpoints are real files and not LFS pointer stubs BEFORE the TensorRT rebuild in step 5:

```
cd "$DITTO_REPO/checkpoints" && git lfs ls-files | head
git lfs ls-files | grep ' - '                          # expect NO output: a "-" marks a file that is still a pointer
find ditto_onnx ditto_pytorch ditto_cfg -type f -size -1k   # expect NO output: any hit is a stub
head -c 200 ditto_cfg/v0.4_hubert_cfg_pytorch.pkl | head -c 80   # expect binary data; a stub starts with "version https://git-lfs"
```

If a stub shows up, run `git lfs pull` inside `$DITTO_REPO/checkpoints`.

FlashHead (Python 3.10, torch 2.7.1 on cu128, `flash_attn==2.8.0.post2`):

```
git clone https://github.com/Soul-AILab/SoulX-FlashHead "$FLASHHEAD_REPO"
conda create -y -n flashhead python=3.10 && conda activate flashhead
pip install torch==2.7.1 torchvision==0.22.1 --index-url https://download.pytorch.org/whl/cu128
pip install -r "$FLASHHEAD_REPO/requirements.txt"
```

Pins that worked on B0: the upstream requirements conflict (`mediapipe==0.10.9` is not on PyPI; `opencv-python>=4.12` needs numpy 2), so install `numpy==1.26.4 mediapipe==0.10.15 opencv-python==4.11.* opencv-python-headless==4.11.*`, do not pin `nvidia-nccl-cu12`, and install `xfuser==0.4.5` under a constraints file that keeps those versions (FlashHead Pro needs xfuser).

```
pip install ninja
pip install flash_attn==2.8.0.post2 --no-build-isolation
pip install "huggingface_hub[cli]"
huggingface-cli download Soul-AILab/SoulX-FlashHead-1_3B --local-dir "$FLASHHEAD_REPO/models/SoulX-FlashHead-1_3B"
huggingface-cli download facebook/wav2vec2-base-960h --local-dir "$FLASHHEAD_REPO/models/wav2vec2-base-960h"
```

Note `which python` inside that env as `<flashhead-python>`. Any HF login is interactive and is never written to a file. To keep the weights elsewhere, export `FLASHHEAD_CKPT` and `FLASHHEAD_WAV2VEC` as absolute paths instead. If a download command differs from the upstream README (lines for the two weights), follow the README.

Afterwards: `export HF_HUB_OFFLINE=1 CUDA_VISIBLE_DEVICES=0`.

Interpreter check (after step 3 sets `<ditto-python>` and `<flashhead-python>`), for each of the two interpreters: `<python> -c "import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())"`, then `<that path> -hide_banner -encoders | grep libx264` must find the encoder.

Note: the activated Ditto conda env puts its own ffmpeg (4.3) first on `PATH`. `blind_prep.py` and `encode_probe.py` call plain `ffmpeg`, so run them (and `run_matrix.sh`, which calls the probe) from a shell with the conda env deactivated (`conda deactivate`), using `$BENCH_PYTHON`; the model interpreters are called by absolute path and need no activation.

## 3. Environment block

Run everything below inside `tmux` (or under `nohup`) so a dropped SSH session does not orphan GPU processes.

```
cat >> /mnt/video/bench.env <<'EOF'
export BENCH_OUT=/mnt/video/bench-out/<date>
export BENCH_SOURCE=/mnt/video/bench-in/still_512.png
export BENCH_CLIPS=/mnt/video/bench-in/clips
export DITTO_DATA_ROOT_TRT=$DITTO_REPO/checkpoints/ditto_trt_sm89
export DITTO_DATA_ROOT_PT=$DITTO_REPO/checkpoints/ditto_pytorch
export DITTO_CFG_TRT=$DITTO_REPO/checkpoints/ditto_cfg/v0.4_hubert_cfg_trt.pkl
export DITTO_CFG_TRT_ONLINE=$DITTO_REPO/checkpoints/ditto_cfg/v0.4_hubert_cfg_trt_online.pkl
export DITTO_CFG_PT=$DITTO_REPO/checkpoints/ditto_cfg/v0.4_hubert_cfg_pytorch.pkl
# DITTO_CFG_PT_ONLINE: leave unset unless an online PyTorch config exists
export DITTO_PYTHON=<ditto-python>
export FLASHHEAD_PYTHON=<flashhead-python>
export BENCH_PYTHON=python3
export HF_HUB_OFFLINE=1 CUDA_VISIBLE_DEVICES=0
EOF
source /mnt/video/bench.env
mkdir -p "$BENCH_OUT"
```

A missing path makes that variant record `skipped`, which the evaluator reports as a failure.

## 4. Inputs

```
install -d -m 700 /mnt/video/bench-in
```

Copy over the SSM-forwarded SSH (mode 600): `<ab-kit>/characters/reuben/still_512.png`, `still_640.png`, `~/training-videos/me.jpg`, and from `<ab-kit>/results/reuben_photo/` the files `pilot_clip3_8steps.mp4` and `pilot_audio.wav`, plus the cached Phase 2 TTS WAVs (`<w1>.wav`, `<w2>.wav` below). Then:

```
chmod 600 /mnt/video/bench-in/*
ffmpeg -i /mnt/video/bench-in/pilot_audio.wav -ac 1 -c:a pcm_s16le /mnt/video/bench-in/pilot_audio_mono.wav
mv /mnt/video/bench-in/pilot_audio_mono.wav /mnt/video/bench-in/pilot_audio.wav
for w in <w1> <w2>; do
  ffmpeg -i /mnt/video/bench-in/$w.wav -ac 1 -c:a pcm_s16le /mnt/video/bench-in/${w}_mono.wav
  mv /mnt/video/bench-in/${w}_mono.wav /mnt/video/bench-in/$w.wav
done
$BENCH_PYTHON prep_inputs.py --wav /mnt/video/bench-in/<w1>.wav --wav /mnt/video/bench-in/<w2>.wav --out "$BENCH_CLIPS"
```

## 5. TensorRT rebuild

```
bash trt_rebuild.sh
```

It refuses to run unless the GPU is sm_89 and never overwrites existing engines. It now exits 5 unless exactly 12 `.engine` files exist (override with `DITTO_TRT_ENGINE_COUNT`); a full B0 build took about 40 minutes (2438 s). After a failed build, run `rm -rf "$DITTO_DATA_ROOT_TRT"` before retrying.

Contingency: the upstream `cvt_onnx_to_trt.py` builds with the Ampere_Plus hardware-compatibility level on any sm>=80 GPU, so the engines may be slower than a native sm_89 build. If Ditto TRT misses the speed gate by 10% or less, rebuild natively. The script is the upstream clone, so keep a backup and edit it in place: `cp "$DITTO_REPO/scripts/cvt_onnx_to_trt.py" "$DITTO_REPO/scripts/cvt_onnx_to_trt.py.orig"`, then change BOTH `cap[0] >= 8` checks in `$DITTO_REPO/scripts/cvt_onnx_to_trt.py` to `False` (the polygraphy `Ampere_Plus` argument and the gridsample `config.hardware_compatibility_level` path). Then:

```
DITTO_DATA_ROOT_TRT=$DITTO_REPO/checkpoints/ditto_trt_sm89_native bash trt_rebuild.sh
```

Re-run `ditto/trt` into its OWN results folder (new `BENCH_OUT`, never the same folder) with the SAME `DITTO_DATA_ROOT_TRT=$DITTO_REPO/checkpoints/ditto_trt_sm89_native` override set, and run `host_facts.sh` with that same override so `host-facts.txt` records which engines (default or native) were used. Without the override the re-run silently measures the old engines.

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

A failed run prints `run failed: ... (continuing)` and the loop goes on. The encoder probe and the evaluation run at the end. A busy GPU is different: `run_matrix.sh` stops with exit 3 (before the encoder probe and the evaluation), and `tee` hides the exit code. Check `matrix.log` for `GPU still in use`; if present, kill the leftover processes and re-run the remaining rows into `RERUN_OUT` (see Re-runs below).

Only if Pro misses the real-time bar, re-run Pro with the accelerator into a separate folder and judge its quality by eye (step 9):

```
# FLASHHEAD_LOSSY_ACCEL=1 enables it (any other value is off): FP8 GEMM, fp16 VAE accumulation,
# a fused RMSNorm+RoPE kernel and cudnn.benchmark (flash_head/configs/inference_config.py)
export FLASHHEAD_LOSSY_ACCEL=1
mkdir -p "$BENCH_OUT/accel"
BENCH_OUT=$BENCH_OUT/accel BENCH_MODELS=flashhead/pro BENCH_ENCODER=0 bash run_matrix.sh 2>&1 | tee "$BENCH_OUT/accel/matrix.log"
bash host_facts.sh "$BENCH_OUT/accel"   # records flashhead-lossy-accel 1 here (the baseline folder says unset)
unset FLASHHEAD_LOSSY_ACCEL
```

**Re-runs.** `evaluate.py` reports FAIL for any failed run record forever, so after killing strays or fixing something, never re-run into the same folder: use a NEW folder, built from the ORIGINAL `<date>` value:

```
export RERUN_OUT=/mnt/video/bench-out/<date>-r2
echo "export RERUN_OUT=$RERUN_OUT" >> /mnt/video/bench.env   # survives a new shell or reboot
mkdir -p "$RERUN_OUT"
BENCH_OUT=$RERUN_OUT BENCH_MODELS=<model/variant of the failed rows> bash run_matrix.sh 2>&1 | tee "$RERUN_OUT/matrix.log"
$BENCH_PYTHON evaluate.py "$RERUN_OUT/results.jsonl"
```

`evaluate.py` accepts several results files, but listing the ORIGINAL folder together with a re-run folder brings the original failed records (and their FAIL) back. So evaluate each folder on its own: the re-run folder covers the rows it re-ran, and the original folder is only used for the rows it passed. Judge the accel folder on its own too: `$BENCH_PYTHON evaluate.py "$BENCH_OUT/accel/results.jsonl"`. Never list the baseline and the accel folder together (both hold `flashhead/pro`).

## 8. Optional crop check

One Ditto TensorRT online c1 run with the 640 crop:

```
BENCH_OUT=$BENCH_OUT/crop640 BENCH_SOURCE=/mnt/video/bench-in/still_640.png BENCH_MODELS=ditto/trt BENCH_MODES=online BENCH_CONCURRENCY=1 BENCH_ENCODER=0 bash run_matrix.sh
```

This runs concurrency 1 only, so its `verdict FAIL` (fewer than 2 slots) is expected. Read the `c1` lines only.

## 9. Blind review (run 5)

Offline c1 renders from the reference's own audio, so the speech is identical on both sides. Use each model's own interpreter. The render runs write their records into `$BENCH_OUT/review` (not the main `results.jsonl`, so they cannot affect the verdict), and `--render-out` keeps the mp4:

```
<ditto-python> run.py --model ditto --variant trt --mode offline --concurrency 1 --wav /mnt/video/bench-in/pilot_audio.wav --source "$BENCH_SOURCE" --out "$BENCH_OUT/review" --render-out "$BENCH_OUT/review/renders"
<flashhead-python> run.py --model flashhead --variant lite --mode offline --concurrency 1 --wav /mnt/video/bench-in/pilot_audio.wav --source "$BENCH_SOURCE" --out "$BENCH_OUT/review" --render-out "$BENCH_OUT/review/renders"
<flashhead-python> run.py --model flashhead --variant pro --mode offline --concurrency 1 --wav /mnt/video/bench-in/pilot_audio.wav --source "$BENCH_SOURCE" --out "$BENCH_OUT/review" --render-out "$BENCH_OUT/review/renders"
FLASHHEAD_LOSSY_ACCEL=1 <flashhead-python> run.py --model flashhead --variant pro --mode offline --concurrency 1 --wav /mnt/video/bench-in/pilot_audio.wav --source "$BENCH_SOURCE" --out "$BENCH_OUT/review-accel" --render-out "$BENCH_OUT/review-accel/renders"
```

The last line is the Pro render with the accelerator on, so there is a clip to judge by eye; it is a separate `--candidate flashhead/pro-accel=<render>` below (the line before it is Pro without the accelerator).

Then:

```
$BENCH_PYTHON blind_prep.py --reference /mnt/video/bench-in/pilot_clip3_8steps.mp4 --candidate ditto/trt=<render> --candidate flashhead/lite=<render> --candidate flashhead/pro=<render> --candidate flashhead/pro-accel=<render> [--candidate musetalk=<render>] --out "$BENCH_OUT/blind" --key "$BENCH_OUT/blind-key.json"
```

To include MuseTalk, run its step-11 `timed_cmd.py` line first; otherwise omit the musetalk candidate. `blind_prep.py` crops every input to a centred square, scales it to 512x512 at 25 fps, strips metadata, and keeps only the reference's audio on every pair. Pairs are cut to the shorter clip. Copy `blind/` to your laptop outside any git folder, fill in `ratings.csv`, and only then open the key.

## 10. Cold start

Do this after the blind renders of step 9 (they must run before the stop and start). Stop and start the instance. Note the console start time separately (the record counts from kernel boot). Right after connecting, the shell is fresh: the data volume must be mounted again (fstab entry, check with `mountpoint /mnt/video`), and every exported variable is gone. Open `tmux`, `source /mnt/video/bench.env` (it holds every variable of steps 2 and 3, including the interpreters and `HF_HUB_OFFLINE`), then go back to the scripts and run each passing variant with that model's own interpreter, and the source image:

```
cd /mnt/video/bench/<sha>/ask-video/tools/bench
"$DITTO_PYTHON" run.py --model ditto --variant trt --mode online --concurrency <slots> --cold-start --source "$BENCH_SOURCE" --out "$BENCH_OUT"
"$FLASHHEAD_PYTHON" run.py --model flashhead --variant lite --mode online --concurrency <slots> --cold-start --source "$BENCH_SOURCE" --out "$BENCH_OUT"
"$FLASHHEAD_PYTHON" run.py --model flashhead --variant pro --mode online --concurrency <slots> --cold-start --source "$BENCH_SOURCE" --out "$BENCH_OUT"
```

`<slots>` is the slot count printed by `evaluate.py` (the `slots 3` or `slots 2` line; run `$BENCH_PYTHON evaluate.py "$BENCH_OUT/results.jsonl"` first, WITHOUT `--look-ok`, and read its `slots N` line; it prints the slot count even while the look verdict is still pending. If the passing rows are in a re-run folder, evaluate `"$RERUN_OUT/results.jsonl"` separately the same way), not a fixed 3. Run only the lines of the variants that passed (use `ditto --variant pytorch` with `$DITTO_PYTHON` if that one passed). `--source` is required; without it the run exits with code 2.

`total_s` includes your own login delay (the record counts from kernel boot until the run ends). The production estimate is boot-to-service-ready plus `load_warm_s`, not `total_s`.

## 11. Optional runs 3-4

```
$BENCH_PYTHON timed_cmd.py --name musetalk-1.5 --media <result.mp4> --out "$BENCH_OUT" -- <MuseTalk 1.5 inference command per its README, 20 s neutral clip>
$BENCH_PYTHON timed_cmd.py --name ltx-2.5-a2v-25s --media <result.mp4> --out "$BENCH_OUT" -- <owner's LTX-2.5 a2v command: distilled, fp8-cast, 768x448>
$BENCH_PYTHON timed_cmd.py --name ltx-2.5-a2v-2s --media <result.mp4> --out "$BENCH_OUT" -- <owner's LTX-2.5 a2v command: distilled, fp8-cast, 768x448>
```

## 12. Verdict

```
$BENCH_PYTHON evaluate.py "$BENCH_OUT/results.jsonl" --look-ok <model/variant>
# every other folder on its own (accel, re-runs), whichever exist:
$BENCH_PYTHON evaluate.py "$BENCH_OUT/accel/results.jsonl" --look-ok <model/variant>
$BENCH_PYTHON evaluate.py "$RERUN_OUT/results.jsonl" --look-ok <model/variant>
```

- `PASS` with 3 or 2 slots: approach 1 with that model, and `VIDEO_SLOTS` is the slot count.
- `FAIL` for every variant: stop, approach 2.
- A model with the best look but `FAIL`: the owner decides.

## 13. Hand-back

```
bash host_facts.sh "$BENCH_OUT"
mkdir -p ~/b0-handback/main ~/b0-handback/accel ~/b0-handback/rerun
cp "$BENCH_OUT/results.jsonl" "$BENCH_OUT/host-facts.txt" "$BENCH_OUT"/requirements-*.lock.txt ~/b0-handback/main/
cp "$BENCH_OUT/accel/results.jsonl" "$BENCH_OUT/accel/host-facts.txt" ~/b0-handback/accel/    # if the accel run exists
cp "$RERUN_OUT/results.jsonl" ~/b0-handback/rerun/                                         # if a re-run exists
```

Save the evaluate outputs of step 12 next to them. Then copy `~/b0-handback/` (every folder that counted: main, accel, re-runs) to the laptop over the SSM-forwarded SSH.

Copy only the `results.jsonl` files, the evaluate output, `host-facts.txt` and the two lock files (`requirements-ditto.lock.txt`, `requirements-flashhead.lock.txt`) to `.claude/ask-video-work/b0/`: never media or keys. Claude checks them for hostnames, addresses and tokens before anything is committed.

## 14. Cleanup

```
find /mnt/video/bench-in -type f -exec shred -u {} + && rm -rf /mnt/video/bench-in
rm -rf "$BENCH_OUT/review" "$BENCH_OUT/review-accel" "$BENCH_OUT/blind" ~/b0-handback /tmp/bench-ditto-* /tmp/bench-flashhead-*
rm -f <the MuseTalk and LTX output media (they show your face)>
```

Delete the laptop copy of the pairs after the verdict. Snapshot the data volume.

**Last reminder.** The instance keeps billing until you turn it down: stop or terminate it yourself when testing is complete. Claude never changes security groups.

## B0 outcome (2026-12-20, g6e.xlarge, 1x L40S)

| Model | c1 speed / first frame | c2 | c3 | Slots |
|---|---|---|---|---|
| flashhead/lite | 3.25x / 500 ms | 2.29x / 743 ms | 1.55x / 946 ms (start buffer 1000 ms) | 3 PASS |
| ditto/trt | 2.09x / 333 ms | 1.20x / 400 ms | 0.82x, start buffer 8000 ms FAIL | 2 |
| flashhead/pro (no accelerator) | 0.56-0.58x offline | | out of memory (about 16 GiB per process) | 0 |
| ditto/pytorch | never ran successfully | | | 0 |

Re-run folder reproduced Lite (3.24x / 2.11x / 1.54x).

Blind review picked FlashHead Pro and Pro-accelerator over the reference, with Lite and Ditto TRT below it, and Lite above Ditto.

Owner decision: FlashHead Lite, VIDEO_SLOTS=3, because it is the only candidate that passed the first-frame gate and it beat Ditto on look.
