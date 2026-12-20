import argparse
import math
import sys
from dataclasses import dataclass

from common import read_jsonl

SPEED_MIN = 1.0
FIRST_FRAME_MAX_MS = 1000
START_BUFFER_MAX_MS = 2000
CLIPS = ("in_15", "in_30", "in_45")
START_BUFFER_CLIP = "in_45"
MIN_SLOTS = 2

NAMES = ("speed>=1.0", "first_frame<=1000ms", "start_buffer<=2000ms")


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str


def _num(v):
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(v))


def _complete(recs, c):
    if not recs:
        return False
    groups = {}
    for r in recs:
        groups.setdefault((r.get("run_id"), r.get("clip")), []).append(r.get("slot"))
    for slots in groups.values():
        if len(slots) != c or set(slots) != set(range(c)):
            return False
    clips = {}
    for run_id, clip in groups:
        clips.setdefault(run_id, set()).add(clip)
    return all(set(CLIPS) <= have for have in clips.values())


def _max_check(name, values, limit):
    if not values or not all(_num(v) for v in values):
        return Check(name, "FAIL", "no measure")
    m = max(values)
    return Check(name, "PASS" if m <= limit else "FAIL", f"max={m}ms")


def _short(r):
    clip_s, fps, frames = r.get("clip_s"), r.get("fps"), r.get("frames")
    if not (_num(clip_s) and _num(fps) and _num(frames)):
        return True
    return frames < math.ceil(clip_s * fps) - 1


def _setup_line(recs):
    vals = sorted(r["setup_ms"] for r in recs if _num(r.get("setup_ms")))
    if not vals:
        return None
    mid = len(vals) // 2
    med = vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2
    return f"setup_ms median={med:g} max={vals[-1]:g} (informational)"


def _checks(recs, c):
    if not _complete(recs, c):
        return [Check(n, "FAIL", "missing") for n in NAMES]
    statuses = {r.get("status") for r in recs}
    if "skipped" in statuses:
        return [Check(n, "FAIL", "skipped") for n in NAMES]
    if statuses != {"ok"}:
        return [Check(n, "FAIL", "error") for n in NAMES]
    if any(_short(r) for r in recs):
        return [Check(n, "FAIL", "short") for n in NAMES]
    speeds = [r.get("speed") for r in recs]
    if not all(_num(s) for s in speeds):
        c0 = Check(NAMES[0], "FAIL", "no measure")
    else:
        lo = min(speeds)
        c0 = Check(NAMES[0], "PASS" if lo >= SPEED_MIN else "FAIL",
                   f"min={lo:.3f} n={len(speeds)}")
    c1 = _max_check(NAMES[1], [r.get("first_frame_ms") for r in recs],
                    FIRST_FRAME_MAX_MS)
    c2 = _max_check(NAMES[2],
                    [r.get("start_buffer_ms") for r in recs
                     if r["clip"] == START_BUFFER_CLIP],
                    START_BUFFER_MAX_MS)
    return [c0, c1, c2]


def evaluate(records, look_ok):
    by_key = {}
    for r in records:
        if r.get("kind") != "stream" or r.get("mode") != "online":
            continue
        by_key.setdefault(f"{r['model']}/{r['variant']}", []).append(r)
    result = {}
    for key, recs in by_key.items():
        checks = {
            c: _checks([r for r in recs if r["concurrency"] == c], c)
            for c in (1, 2, 3)
        }
        slots = 0
        for c in (1, 2, 3):
            if all(ch.status == "PASS" for ch in checks[c]):
                slots = c
        if key in look_ok:
            look = Check("look", "PASS", "owner accepted")
        else:
            look = Check("look", "PENDING",
                         "owner verdict after the blind review")
        if slots < MIN_SLOTS:
            verdict = "FAIL"
        elif look.status == "PENDING":
            verdict = "PENDING"
        else:
            verdict = "PASS"
        setup = {c: _setup_line([r for r in recs if r["concurrency"] == c])
                 for c in (1, 2, 3)}
        result[key] = {"checks": checks, "slots": slots, "look": look,
                       "verdict": verdict, "setup": setup}
    return result


def format_report(result):
    lines = []
    for key in sorted(result):
        r = result[key]
        lines.append(f"== {key} ==")
        for c in (1, 2, 3):
            for ch in r["checks"][c]:
                lines.append(f"c{c} {ch.name} {ch.status} {ch.detail}")
                if ch.name == NAMES[1] and r["setup"][c]:
                    lines.append(f"c{c} {r['setup'][c]}")
        lines.append(f"look {r['look'].status} {r['look'].detail}")
        extra = (" (third simultaneous learner gets audio-only)"
                 if r["slots"] == 2 else "")
        lines.append(f"slots {r['slots']}{extra}")
        lines.append(f"verdict {r['verdict']}")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("results", nargs="+")
    ap.add_argument("--look-ok", nargs="*", default=[])
    args = ap.parse_args(argv)
    try:
        records = read_jsonl(args.results)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(format_report(evaluate(records, set(args.look_ok))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
