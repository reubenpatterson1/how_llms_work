import argparse
import json
import os
import random
import subprocess
import sys
from pathlib import Path

from common import out_dir

HEADER = ("pair,better(left/right/same),teeth_left(1-5),teeth_right(1-5),"
          "expression_left(1-5),expression_right(1-5),"
          "head_motion_left(1-5),head_motion_right(1-5),notes")

CHAIN = "crop='min(iw,ih)':'min(iw,ih)',scale=512:512,setsar=1,fps=25"


def probe_duration(path):
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=30)
        return float(r.stdout.strip()) if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def main(argv=None):
    """Build blind side-by-side pairs.

    Every input is cropped to a centred square, scaled to 512x512 and
    resampled to 25 fps, and output metadata is stripped, so nothing but the
    picture identifies a side. Pairs are truncated to the shorter clip
    (-shortest); the truncated length is printed to stderr.
    """
    ap = argparse.ArgumentParser()
    ap.add_argument("--reference", required=True)
    ap.add_argument("--candidate", action="append", default=[], required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--key", required=True)
    ap.add_argument("--seed", type=int)
    a = ap.parse_args(argv)
    cands = []
    for c in a.candidate:
        label, sep, path = c.partition("=")
        if not sep or not label or not path:
            print("refused: --candidate needs LABEL=PATH", file=sys.stderr)
            return 2
        cands.append((label, path))
    labels = [c[0] for c in cands]
    if len(set(labels)) != len(labels) or "reference" in labels:
        print("refused: candidate labels must be unique and not 'reference'",
              file=sys.stderr)
        return 2
    for path in [a.reference] + [c[1] for c in cands]:
        if not os.path.isfile(path):
            print("refused: an input file does not exist", file=sys.stderr)
            return 2
    out = out_dir(a.out)
    key_path = Path(a.key).resolve()
    key_parent = out_dir(key_path.parent)
    if key_parent == out or out in key_parent.parents:
        print("refused: key must be outside the pairs folder", file=sys.stderr)
        return 2
    rng = random.Random(a.seed) if a.seed is not None else random.SystemRandom()
    rng.shuffle(cands)
    key = {}
    rows = [HEADER]
    for i, (label, path) in enumerate(cands, 1):
        name = f"pair_{i:02d}"
        sides = [("reference", a.reference), (label, path)]
        rng.shuffle(sides)
        (ll, lp), (rl, rp) = sides
        ref_index = 0 if ll == "reference" else 1
        fc = f"[0:v]{CHAIN}[l];[1:v]{CHAIN}[r];[l][r]hstack=inputs=2[v]"
        r = subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", lp, "-i", rp,
             "-filter_complex", fc, "-map", "[v]", "-map", f"{ref_index}:a?",
             "-map_metadata", "-1", "-map_metadata:s:v", "-1",
             "-map_metadata:s:a", "-1", "-map_chapters", "-1",
             "-fflags", "+bitexact", "-flags:v", "+bitexact",
             "-flags:a", "+bitexact",
             "-metadata:s:v", "handler_name=", "-metadata:s:a", "handler_name=",
             "-shortest", "-c:v", "libx264", "-crf", "18",
             "-pix_fmt", "yuv420p", "-c:a", "aac", str(out / f"{name}.mp4")])
        if r.returncode != 0:
            print(f"ffmpeg failed for {name}", file=sys.stderr)
            return 1
        durs = [d for d in (probe_duration(lp), probe_duration(rp)) if d]
        if durs:
            print(f"{name} truncated to {min(durs):.3f}s", file=sys.stderr)
        key[name] = {"left": ll, "right": rl}
        rows.append(name)
    key_path.write_text(json.dumps(key, indent=2, sort_keys=True) + "\n",
                        encoding="utf-8")
    (out / "ratings.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    print(f"wrote {len(cands)} pairs; open the key only after rating")
    return 0


if __name__ == "__main__":
    sys.exit(main())
