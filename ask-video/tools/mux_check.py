"""Check a fragmented MP4 produced by the muxer. Usage: mux_check.py FILE [--fps 25]"""
import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from video_service.framing import Fmp4Splitter  # noqa: E402


def _packets(path, kind):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-of", "json", "-select_streams", kind,
         "-show_packets", "-show_entries", "packet=pts_time,duration_time,flags", str(path)],
        capture_output=True, text=True, check=True)
    return json.loads(r.stdout).get("packets", [])


def _span(packets):
    start = min(float(p["pts_time"]) for p in packets)
    end = max(float(p["pts_time"]) + float(p["duration_time"]) for p in packets)
    return end - start


def check(path, fps):
    video = _packets(path, "v:0")
    audio = _packets(path, "a:0")
    if not video or not audio:
        return "fail missing video or audio packets"
    for i, p in enumerate(video):
        if (i == 0 or i % fps == 0) and "K" not in p.get("flags", ""):
            return f"fail video packet {i} is not a keyframe"
    video_s = _span(video)
    audio_s = _span(audio)
    if abs(video_s - audio_s) > 1.0 / fps:
        return f"fail duration mismatch video_s={video_s:.3f} audio_s={audio_s:.3f}"
    ordered = sorted(audio, key=lambda p: float(p["pts_time"]))
    for prev, cur in zip(ordered, ordered[1:]):
        exp = float(prev["pts_time"]) + float(prev["duration_time"])
        if abs(float(cur["pts_time"]) - exp) > 0.001:
            return f"fail audio gap at pts {cur['pts_time']}"
    parts = Fmp4Splitter().feed(Path(path).read_bytes())
    fragments = len(parts) - 1
    expected = math.ceil(len(video) / fps)
    if fragments != expected:
        return f"fail fragments={fragments} expected={expected}"
    return f"ok fragments={fragments} video_s={video_s:.3f} audio_s={audio_s:.3f} audio_gaps=0"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--fps", type=int, default=25)
    a = ap.parse_args(argv)
    try:
        line = check(a.file, a.fps)
    except Exception as e:  # noqa: BLE001
        line = f"fail {type(e).__name__}: {e}"
    print(line)
    return 0 if line.startswith("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
