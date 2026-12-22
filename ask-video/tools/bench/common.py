import json
import os
import platform
import subprocess
import sys
import time
import wave
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SCHEMA = 1


def out_dir(path):
    p = Path(path).resolve()
    if p == REPO_ROOT or REPO_ROOT in p.parents:
        print("refused: output must be outside the repository", file=sys.stderr)
        raise SystemExit(2)
    p.mkdir(parents=True, exist_ok=True)
    return p


def append_jsonl(path, record):
    record = dict(record)
    record["schema"] = SCHEMA
    record.setdefault("ts", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    line = json.dumps(record, sort_keys=True, allow_nan=False) + "\n"
    with open(path, "a", encoding="utf-8") as f:
        f.write(line)


STREAM_REQUIRED = ("model", "variant", "mode", "concurrency", "run_id",
                   "clip", "slot", "status")


def _bad_constant(name):
    raise ValueError(f"non-finite constant {name}")


def read_jsonl(paths):
    out = []
    for path in paths:
        with open(path, encoding="utf-8") as f:
            for lineno, line in enumerate(f, 1):
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line, parse_constant=_bad_constant)
                except ValueError:
                    raise ValueError(f"{path}:{lineno}: bad JSON") from None
                if not isinstance(rec, dict):
                    raise ValueError(f"{path}:{lineno}: bad JSON")
                if rec.get("kind") == "stream":
                    for k in STREAM_REQUIRED:
                        if k not in rec:
                            raise ValueError(f"{path}:{lineno}: missing key {k}")
                out.append(rec)
    return out


def wav_info(path):
    with wave.open(str(path), "rb") as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError("need mono 16-bit PCM WAV")
        rate = w.getframerate()
        frames = w.getnframes()
    return rate, frames, frames / rate


def nvidia_smi(args, run=subprocess.run):
    try:
        r = run(["nvidia-smi", *args], capture_output=True, text=True, timeout=5)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    return [
        [c.strip() for c in line.split(",")]
        for line in r.stdout.splitlines()
        if line.strip()
    ]


def git_head(path):
    if not path:
        return None
    try:
        r = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=5,
        )
    except Exception:
        return None
    if r.returncode != 0:
        return None
    return r.stdout.strip() or None


def host_record(run=subprocess.run, env=os.environ):
    rows = nvidia_smi(
        ["--query-gpu=name,driver_version,compute_cap,memory.total",
         "--format=csv,noheader,nounits"],
        run=run,
    )
    gpu = driver = cap = mem = None
    count = None
    if rows:
        count = len(rows)

        def col(i):
            v = rows[0][i] if len(rows[0]) > i else None
            return None if v is None or v.startswith("[") else v

        gpu, driver, cap = col(0), col(1), col(2)
        try:
            mem = int(col(3))
        except (TypeError, ValueError):
            mem = None
    return {
        "kind": "host",
        "python": platform.python_version(),
        "os": f"{platform.system()} {platform.release()}",
        "cpu_count": os.cpu_count(),
        "gpu": gpu,
        "driver": driver,
        "compute_cap": cap,
        "gpu_mem_mib": mem,
        "gpu_count": count,
        "bench_commit": git_head(REPO_ROOT),
        "ditto_commit": git_head(env.get("DITTO_REPO")),
        "flashhead_commit": git_head(env.get("FLASHHEAD_REPO")),
    }
