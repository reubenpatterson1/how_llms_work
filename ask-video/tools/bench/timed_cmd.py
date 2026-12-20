import argparse
import os
import subprocess
import sys
import time

from common import append_jsonl, out_dir
from gpu import GpuSampler


def probe_duration(path):
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=30)
        if r.returncode != 0:
            return None
        return float(r.stdout.strip())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--" in argv:
        i = argv.index("--")
        head, cmd = argv[:i], argv[i + 1:]
    else:
        head, cmd = argv, []
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--media", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(head)
    if not cmd:
        print("refused: no command after --", file=sys.stderr)
        return 2
    out = out_dir(a.out)
    sampler = GpuSampler()
    sampler.start()
    t0 = time.monotonic()
    try:
        rc = subprocess.run(cmd).returncode
    except OSError:
        rc = 127
    wall = time.monotonic() - t0
    sampler.stop()
    media_s = None
    if rc == 0 and os.path.exists(a.media):
        media_s = probe_duration(a.media)
    mean, peak = sampler.util()
    append_jsonl(out / "results.jsonl", {
        "kind": "external",
        "name": a.name,
        "status": "ok" if rc == 0 else "error",
        "exit_code": rc,
        "wall_s": round(wall, 3),
        "media_s": media_s,
        "speed": round(media_s / wall, 3) if media_s and wall > 0 else None,
        "peak_vram_mib": sampler.peak_any_mib(),
        "gpu_util_mean": mean,
        "gpu_util_peak": peak,
    })
    return rc


if __name__ == "__main__":
    sys.exit(main())
