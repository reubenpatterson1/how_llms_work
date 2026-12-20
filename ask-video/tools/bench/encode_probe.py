import argparse
import os
import subprocess
import sys
import time

from common import append_jsonl, out_dir


def build_argv(seconds, fps, target):
    return [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-re", "-f", "lavfi", "-i", f"testsrc2=size=512x512:rate={fps}",
        "-re", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
        "-t", str(seconds), "-map", "0:v", "-map", "1:a",
        "-c:v", "libx264", "-profile:v", "main", "-level:v", "3.1",
        "-pix_fmt", "yuv420p", "-preset", "veryfast", "-tune", "zerolatency",
        "-b:v", "700k", "-maxrate", "700k", "-bufsize", "700k",
        "-g", str(fps), "-keyint_min", str(fps), "-sc_threshold", "0",
        "-force_key_frames", "expr:gte(t,n_forced*1)",
        "-c:a", "aac", "-b:a", "64k", "-ac", "1", "-ar", "48000",
        "-movflags", "empty_moov+default_base_moof+frag_keyframe",
        "-frag_duration", "1000000", "-f", "mp4", str(target),
    ]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--concurrency", type=int, choices=(1, 2, 3), required=True)
    ap.add_argument("--seconds", type=int, default=45)
    ap.add_argument("--fps", type=int, default=25)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    out = out_dir(a.out)
    n = a.concurrency
    t0 = time.monotonic()
    procs = []
    for i in range(n):
        target = out / f"enc_{i}.mp4"
        procs.append(subprocess.Popen(build_argv(a.seconds, a.fps, target)))
    codes = []
    walls = []
    cpu = 0.0
    for p in procs:
        _, status, ru = os.wait4(p.pid, 0)
        walls.append(time.monotonic() - t0)
        codes.append(os.waitstatus_to_exitcode(status))
        cpu += ru.ru_utime + ru.ru_stime
        p.returncode = codes[-1]
    for f in out.glob("enc_*.mp4"):
        f.unlink()
    wall_max = max(walls)
    ok = all(c == 0 for c in codes)
    append_jsonl(out / "results.jsonl", {
        "kind": "encoder",
        "concurrency": n,
        "seconds": a.seconds,
        "fps": a.fps,
        "status": "ok" if ok else "error",
        "exit_codes": codes,
        "wall_s_max": round(wall_max, 3),
        "cpu_s_total": round(cpu, 3),
        "cpu_pct_per_stream": round(cpu / n / wall_max * 100, 1),
        "realtime": wall_max <= a.seconds * 1.05 + 1.0,
    })
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
