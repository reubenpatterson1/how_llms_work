"""Render the idle loop for an identity. Usage: make_idle.py --identity-dir DIR --name NAME"""
import argparse
import hashlib
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from video_service.identity import IDLE_MAX  # noqa: E402
from video_service.models import make_model  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
CRFS = (23, 27, 31, 35)


def _frames(model, seconds):
    want = round(seconds * model.fps)
    import numpy as np  # noqa: PLC0415
    silence = np.zeros(model.slice_samples, np.float32)
    got = []
    while sum(len(c) for c in got) < want:
        got.append(model.render_slice(silence))
    return [f for c in got for f in c][:want]


def _encode(run, data, w, h, fps, crf, tmp):
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps),
           "-i", "pipe:0", "-an",
           "-vf", "scale=512:512:flags=bicubic,setsar=1",
           "-c:v", "libx264", "-profile:v", "main", "-level:v", "3.1",
           "-pix_fmt", "yuv420p", "-crf", str(crf), "-movflags", "+faststart", str(tmp)]
    return run(cmd, input=data, capture_output=True)


def main(argv=None, model_factory=None, run=subprocess.run):
    ap = argparse.ArgumentParser()
    ap.add_argument("--identity-dir", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--seconds", type=float, default=3)
    ap.add_argument("--model", default="flashhead-lite")
    a = ap.parse_args(argv)
    root = Path(a.identity_dir).resolve()
    if root == REPO_ROOT or REPO_ROOT in root.parents:
        print("refused: identity dir must be outside the repository", file=sys.stderr)
        return 2
    d = root / a.name
    model = (model_factory or make_model)(a.model, os.environ)
    model.load()
    model.begin(str(d / "source.png"))
    frames = _frames(model, a.seconds)
    seq = frames + frames[-2:0:-1]
    h, w = seq[0].shape[0], seq[0].shape[1]
    data = b"".join(f.tobytes() for f in seq)
    tmp = d / ".idle.tmp.mp4"
    try:
        for crf in CRFS:
            r = _encode(run, data, w, h, model.fps, crf, tmp)
            if r.returncode != 0:
                print("ffmpeg failed", file=sys.stderr)
                return 1
            if tmp.stat().st_size <= IDLE_MAX:
                break
        else:
            print("idle loop over 1 MB", file=sys.stderr)
            return 1
        os.chmod(tmp, 0o600)
        idle = d / "idle.mp4"
        os.replace(tmp, idle)
    finally:
        if tmp.exists():
            tmp.unlink()
    digest = hashlib.sha256(idle.read_bytes()).hexdigest()
    sums_file = d / "SHA256SUMS"
    lines = [ln for ln in sums_file.read_text().splitlines()
             if ln.strip() and not ln.strip().endswith("  idle.mp4")]
    lines.append(f"{digest}  idle.mp4")
    sums_file.write_text("\n".join(lines) + "\n")
    os.chmod(sums_file, 0o600)
    print(f"idle.mp4 {idle.stat().st_size} bytes, {len(seq)} frames")
    return 0


if __name__ == "__main__":
    sys.exit(main())
