import argparse
import json
import random
import subprocess
import sys
from pathlib import Path

from common import out_dir

HEADER = ("pair,better(left/right/same),teeth_left(1-5),teeth_right(1-5),"
          "expression_left(1-5),expression_right(1-5),"
          "head_motion_left(1-5),head_motion_right(1-5),notes")

REF_CHAIN = "crop='min(iw,ih)':'min(iw,ih)',scale=-2:512,setsar=1"
CAND_CHAIN = "scale=-2:512,setsar=1"


def main(argv=None):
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
        chains = [REF_CHAIN if ll == "reference" else CAND_CHAIN,
                  REF_CHAIN if rl == "reference" else CAND_CHAIN]
        fc = (f"[0:v]{chains[0]}[l];[1:v]{chains[1]}[r];"
              "[l][r]hstack=inputs=2[v]")
        r = subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", lp, "-i", rp,
             "-filter_complex", fc, "-map", "[v]", "-map", f"{ref_index}:a?",
             "-shortest", "-c:v", "libx264", "-crf", "18",
             "-pix_fmt", "yuv420p", "-c:a", "aac", str(out / f"{name}.mp4")])
        if r.returncode != 0:
            print(f"ffmpeg failed for {name}", file=sys.stderr)
            return 1
        key[name] = {"left": ll, "right": rl}
        rows.append(name)
    key_path.write_text(json.dumps(key, indent=2, sort_keys=True) + "\n",
                        encoding="utf-8")
    (out / "ratings.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    print(f"wrote {len(cands)} pairs; open the key only after rating")
    return 0


if __name__ == "__main__":
    sys.exit(main())
