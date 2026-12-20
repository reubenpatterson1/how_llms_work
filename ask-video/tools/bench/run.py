import argparse
import math
import multiprocessing
import os
import queue as queue_mod
import resource
import sys
import threading
import time
from pathlib import Path

from adapters import SkipRun, make_adapter
from common import append_jsonl, host_record, out_dir, wav_info
from feeder import Feeder
from gpu import GpuSampler
from metrics import first_frame_ms, speed, start_buffer_ms

LOAD_TIMEOUT_S = 1800
BARRIER_TIMEOUT_S = 600
WATCHDOG_MIN_S = 600
WATCHDOG_CLIP_MULT = 10
CLIP_NAMES = ("in_15", "in_30", "in_45")


def _cpu_s():
    a = resource.getrusage(resource.RUSAGE_SELF)
    b = resource.getrusage(resource.RUSAGE_CHILDREN)
    return a.ru_utime + a.ru_stime + b.ru_utime + b.ru_stime


def slot_main(slot, args, barrier, queue):
    remaining = list(args["clips"])
    pid = os.getpid()

    def emit_rest(kind, error):
        for name, _ in (remaining or [(None, None)]):
            queue.put({"type": kind, "slot": slot, "clip": name, "error": error})

    try:
        adapter = make_adapter(args["model"], args["variant"], args["mode"], slot)
        t = time.monotonic()
        adapter.load()
        load_s = time.monotonic() - t
        t = time.monotonic()
        adapter.warm(args["source"])
        warm_s = time.monotonic() - t
        queue.put({"type": "ready", "slot": slot, "pid": pid,
                   "load_s": round(load_s, 3), "warm_s": round(warm_s, 3)})
    except SkipRun as e:
        barrier.abort()
        emit_rest("skipped", str(e))
        return
    except Exception as e:
        barrier.abort()
        emit_rest("error", f"{type(e).__name__}: {str(e)[:200]}")
        return

    while remaining:
        name, wav = remaining[0]
        try:
            clip_s = wav_info(wav)[2]
            out_path = None
            if args.get("render_out"):
                out_path = str(Path(args["render_out"]) /
                               f"{args['model']}-{args['variant']}-{name}.mp4")
            t = time.monotonic()
            adapter.prepare(wav, args["source"], out_path)
            setup_ms = round((time.monotonic() - t) * 1000)
            barrier.wait(timeout=BARRIER_TIMEOUT_S)
            t0 = time.monotonic()
            gate = Feeder(clip_s, t0).wait_for if args["mode"] == "online" else None
            times = []

            def on_frame():
                times.append(time.monotonic() - t0)

            cpu0 = _cpu_s()
            frames = adapter.render(wav, args["source"], gate, on_frame, out_path)
            wall_s = time.monotonic() - t0
            cpu_pct = round((_cpu_s() - cpu0) / wall_s * 100, 1) if wall_s > 0 else None
            queue.put({
                "type": "stream", "slot": slot, "clip": name, "pid": pid,
                "fps": adapter.fps, "frames": frames,
                "first_frame_ms": first_frame_ms(times),
                "speed": speed(times, adapter.fps),
                "start_buffer_ms": start_buffer_ms(times, adapter.fps),
                "wall_s": round(wall_s, 3), "cpu_pct": cpu_pct,
                "setup_ms": setup_ms,
            })
            remaining.pop(0)
        except SkipRun as e:
            barrier.abort()
            emit_rest("skipped", str(e))
            return
        except threading.BrokenBarrierError:
            emit_rest("error", "aborted")
            return
        except Exception as e:
            barrier.abort()
            emit_rest("error", f"{type(e).__name__}: {str(e)[:200]}")
            return


def stop_procs(procs):
    for p in procs:
        if p.is_alive():
            p.terminate()
    for p in procs:
        p.join(timeout=10)
    for p in procs:
        if p.is_alive():
            p.kill()


def read_uptime():
    try:
        with open("/proc/uptime") as f:
            return float(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def parse_args(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--variant", required=True)
    ap.add_argument("--mode", choices=("online", "offline"), default="online")
    ap.add_argument("--concurrency", type=int, choices=(1, 2, 3), default=1)
    ap.add_argument("--source")
    ap.add_argument("--out", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--clips")
    g.add_argument("--wav")
    g.add_argument("--cold-start", action="store_true")
    ap.add_argument("--render-out")
    a = ap.parse_args(argv)
    if not a.source:
        print("--source is required", file=sys.stderr)
        raise SystemExit(2)
    if a.render_out and a.concurrency != 1:
        print("--render-out needs --concurrency 1", file=sys.stderr)
        raise SystemExit(2)
    return a


def main(argv=None):
    a = parse_args(argv)
    clips = []
    if a.clips:
        for n in CLIP_NAMES:
            p = Path(a.clips) / f"{n}.wav"
            if not p.is_file():
                print(f"missing clip {n}.wav", file=sys.stderr)
                raise SystemExit(2)
            clips.append((n, str(p)))
    elif a.wav:
        clips.append((Path(a.wav).stem, a.wav))
    clip_s = {}
    for n, p in clips:
        try:
            clip_s[n] = wav_info(p)[2]
        except (ValueError, OSError, EOFError) as e:
            print(f"bad clip {p}: {e}", file=sys.stderr)
            raise SystemExit(2)
    out = out_dir(a.out)
    render_out = str(out_dir(a.render_out)) if a.render_out else None
    results = out / "results.jsonl"
    c = a.concurrency
    uptime = read_uptime()
    start = time.monotonic()
    run_id = (f"{a.model}-{a.variant}-{a.mode}-c{c}-"
              f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{os.getpid()}")
    append_jsonl(results, host_record())
    sampler = GpuSampler()
    sampler.start()

    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(c)
    queue = ctx.Queue()
    args = {"model": a.model, "variant": a.variant, "mode": a.mode,
            "source": a.source, "clips": clips, "render_out": render_out}
    procs = [ctx.Process(target=slot_main, args=(s, args, barrier, queue))
             for s in range(c)]
    for p in procs:
        p.start()

    if a.cold_start:
        expected = {(s, None) for s in range(c)}
        deadline = start + LOAD_TIMEOUT_S
    else:
        expected = {(s, n) for s in range(c) for n, _ in clips}
        deadline = start + LOAD_TIMEOUT_S + sum(
            clip_s[n] * 20 + 120 for n, _ in clips)
    ready, got, last_ready = {}, {}, None
    timed_out = False
    go_t, last_msg, killed = None, {}, set()
    while True:
        if cold_done(a, ready, got, expected):
            break
        if time.monotonic() > deadline:
            timed_out = True
            break
        if go_t is None and len(ready) == c:
            go_t = time.monotonic()
            last_msg = {s: go_t for s in range(c)}
        if not a.cold_start and go_t is not None:
            now = time.monotonic()
            for s, p in enumerate(procs):
                if s in killed:
                    continue
                pending = [n for n, _ in clips if (s, n) not in got]
                if not pending:
                    continue
                limit = max(WATCHDOG_MIN_S, WATCHDOG_CLIP_MULT * clip_s[pending[0]])
                if now - last_msg[s] > limit:
                    p.terminate()
                    killed.add(s)
                    for n in pending:
                        got[(s, n)] = {"type": "timeout", "slot": s,
                                       "clip": n, "error": "timeout"}
        try:
            m = queue.get(timeout=1)
        except queue_mod.Empty:
            if not any(p.is_alive() for p in procs):
                try:
                    m = queue.get(timeout=1)
                except queue_mod.Empty:
                    break
            else:
                continue
        if m["type"] == "ready":
            ready[m["slot"]] = m
            last_ready = time.monotonic()
        else:
            if m["slot"] in last_msg:
                last_msg[m["slot"]] = time.monotonic()
            got.setdefault((m["slot"], m["clip"]), m)
    stop_procs(procs)
    sampler.stop()

    if a.cold_start:
        err = next((m["error"] for m in got.values()), None)
        if err is None and len(ready) < c:
            err = "timeout" if timed_out else "exited"
        load_warm = (round(last_ready - start, 1)
                     if err is None and last_ready else None)
        append_jsonl(results, {
            "kind": "cold_start", "run_id": run_id, "model": a.model,
            "variant": a.variant, "concurrency": c,
            "status": "ok" if err is None else "error", "error": err,
            "uptime_at_start_s": uptime, "load_warm_s": load_warm,
            "total_s": (round(uptime + load_warm, 1)
                        if uptime is not None and load_warm is not None else None),
        })
        return 0 if err is None else 1

    mean, peak = sampler.util()
    ok_all = True
    for s, n in sorted(expected, key=lambda k: (k[1] is None, k[1] or "", k[0])):
        m = got.get((s, n))
        r = ready.get(s)
        rec = {
            "kind": "stream", "run_id": run_id, "model": a.model,
            "variant": a.variant, "mode": a.mode, "concurrency": c,
            "clip": n, "clip_s": round(clip_s[n], 3), "slot": s,
            "fps": None, "frames": None, "status": "error", "error": None,
            "first_frame_ms": None, "speed": None, "start_buffer_ms": None,
            "wall_s": None, "cpu_pct": None, "peak_vram_mib": None,
            "gpu_util_mean": mean, "gpu_util_peak": peak,
            "setup_ms": None,
            "load_s": r["load_s"] if r else None,
            "warm_s": r["warm_s"] if r else None,
        }
        if m is None:
            rec["error"] = "timeout" if timed_out else "exited"
        elif m["type"] == "stream":
            rec["status"] = "ok"
            for k in ("fps", "frames", "first_frame_ms", "speed",
                      "start_buffer_ms", "wall_s", "cpu_pct"):
                rec[k] = m[k]
            rec["setup_ms"] = m.get("setup_ms")
            rec["peak_vram_mib"] = sampler.peak_mib(m["pid"])
        elif m["type"] == "timeout":
            rec["status"] = "timeout"
            rec["error"] = "timeout"
        elif m["type"] == "skipped":
            rec["status"] = "skipped"
            rec["error"] = m["error"]
        else:
            rec["error"] = m["error"]
        if rec["status"] != "ok":
            ok_all = False
        append_jsonl(results, rec)
    return 0 if ok_all else 1


def cold_done(a, ready, got, expected):
    if a.cold_start:
        return len(ready) + len(got) >= len(expected)
    return all(k in got for k in expected)


if __name__ == "__main__":
    sys.exit(main())
