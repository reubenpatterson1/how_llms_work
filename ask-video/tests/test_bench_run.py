import hashlib
import json
import os
import struct
import subprocess
import sys
import wave
from pathlib import Path

import pytest

import adapters
import common
import evaluate
import gpu

BENCH = Path(__file__).resolve().parents[1] / "tools" / "bench"

STREAM_KEYS = {
    "kind", "run_id", "model", "variant", "mode", "concurrency", "clip",
    "clip_s", "slot", "fps", "frames", "status", "error", "first_frame_ms",
    "speed", "start_buffer_ms", "wall_s", "cpu_pct", "peak_vram_mib",
    "gpu_util_mean", "gpu_util_peak", "load_s", "warm_s", "setup_ms",
    "schema", "ts",
}


def write_wav(path, seconds, rate=24000, channels=1):
    path.parent.mkdir(parents=True, exist_ok=True)
    n = round(seconds * rate)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack("<h", 0) * (n * channels))


def make_clips(d):
    for name, s in (("in_15", 0.6), ("in_30", 0.8), ("in_45", 1.0)):
        write_wav(d / f"{name}.wav", s)


def fake_bin(tmp_path):
    b = tmp_path / "fakebin"
    b.mkdir()
    exe = b / "nvidia-smi"
    exe.write_text(
        "#!/bin/sh\n"
        'case "$*" in\n'
        '  *compute-apps*) ;;\n'
        '  *utilization*) echo 50 ;;\n'
        '  *) echo "Fake GPU, 1.0, 8.9, 1000" ;;\n'
        "esac\n"
    )
    exe.chmod(0o755)
    return b


def run_bench(tmp_path, args, extra_env=None):
    env = {
        **os.environ,
        "BENCH_FAKE_SPEED": "50",
        "PATH": f"{fake_bin(tmp_path) if not (tmp_path / 'fakebin').exists() else tmp_path / 'fakebin'}:{os.environ['PATH']}",
    }
    env.update(extra_env or {})
    return subprocess.run(
        [sys.executable, str(BENCH / "run.py"), *args],
        env=env, capture_output=True, text=True, timeout=120,
    )


def base_args(tmp_path, c, mode="online", model="fake", variant="fake"):
    clips = tmp_path / "clips"
    if not clips.exists():
        make_clips(clips)
    src = tmp_path / "src.png"
    src.write_bytes(b"x")
    return ["--model", model, "--variant", variant, "--mode", mode,
            "--concurrency", str(c), "--source", str(src),
            "--out", str(tmp_path / "out"), "--clips", str(clips)]


def records(tmp_path):
    return common.read_jsonl([tmp_path / "out" / "results.jsonl"])


class SmiRun:
    def __init__(self, stdout="", returncode=0):
        self.stdout = stdout
        self.returncode = returncode


def test_gpu_sampler_peaks_and_absent():
    apps = iter(["12345, 2400\n", "12345, 2600\n"])
    utils = iter(["80\n", "90\n"])

    def run(cmd, **kw):
        if any("compute-apps" in a for a in cmd):
            return SmiRun(next(apps))
        return SmiRun(next(utils))

    s = gpu.GpuSampler(run=run)
    s.tick()
    s.tick()
    assert s.available
    assert s.peak_mib(12345) == 2600
    assert s.peak_any_mib() == 2600
    assert s.util() == (85.0, 90)

    def boom(cmd, **kw):
        raise FileNotFoundError

    s2 = gpu.GpuSampler(run=boom)
    s2.tick()
    assert s2.available is False
    assert s2.peak_mib(1) is None
    assert s2.peak_any_mib() is None
    assert s2.util() == (None, None)


def test_fake_adapter_respects_gate(tmp_path):
    w = tmp_path / "a.wav"
    write_wav(w, 0.2)
    gates, frames = [], []
    a = adapters.FakeAdapter(0, speed=1.0, fail="", sleep=lambda s: None)
    n = a.render(str(w), "src", gates.append, lambda: frames.append(1), None)
    assert n == 5 and len(frames) == 5
    assert gates == pytest.approx([0.04, 0.08, 0.12, 0.16, 0.2])


def test_make_adapter_pairs():
    assert adapters.make_adapter("fake", "fake", "online", 0).fps == 25
    with pytest.raises(adapters.SkipRun):
        adapters.make_adapter("ditto", "trt", "online", 0)
    with pytest.raises(ValueError):
        adapters.make_adapter("nope", "x", "online", 0)


def test_run_online_c2_writes_complete_records(tmp_path):
    for c in (2, 1, 3):
        r = run_bench(tmp_path, base_args(tmp_path, c))
        assert r.returncode == 0, r.stderr
    recs = records(tmp_path)
    assert sum(x["kind"] == "host" for x in recs) == 3
    c2 = [x for x in recs if x["kind"] == "stream" and x["concurrency"] == 2]
    assert len(c2) == 6
    assert len({x["run_id"] for x in c2}) == 1
    for clip in ("in_15", "in_30", "in_45"):
        assert {x["slot"] for x in c2 if x["clip"] == clip} == {0, 1}
    for x in c2:
        assert set(x) == STREAM_KEYS
        assert x["status"] == "ok"
        assert x["setup_ms"] is not None and x["setup_ms"] >= 0
        assert 0 < x["first_frame_ms"] < 1000
        assert x["speed"] > 1
        assert x["start_buffer_ms"] == 1000
    res = evaluate.evaluate(recs, set())
    for c in (1, 2, 3):
        assert [ch.status for ch in res["fake/fake"]["checks"][c]] == ["PASS"] * 3


def test_failure_in_one_slot_never_hangs(tmp_path):
    r = run_bench(tmp_path, base_args(tmp_path, 2),
                  {"BENCH_FAKE_FAIL": "render:1"})
    assert r.returncode == 1
    s = [x for x in records(tmp_path) if x["kind"] == "stream"]
    assert len(s) == 6
    for x in s:
        if x["slot"] == 1:
            assert x["status"] == "error" and x["error"].startswith("RuntimeError")
    for x in s:
        if x["slot"] == 0 and x["clip"] in ("in_30", "in_45"):
            assert x["status"] == "error" and "aborted" in x["error"]


def test_load_failure_all_error(tmp_path):
    r = run_bench(tmp_path, base_args(tmp_path, 2), {"BENCH_FAKE_FAIL": "load"})
    assert r.returncode == 1
    s = [x for x in records(tmp_path) if x["kind"] == "stream"]
    assert len(s) == 6
    assert all(x["status"] == "error" for x in s)


def test_offline_and_wav_and_cold_start(tmp_path):
    write_wav(tmp_path / "x" / "pilot.wav", 0.5)
    src = tmp_path / "src.png"
    src.write_bytes(b"x")
    r = run_bench(tmp_path, ["--model", "fake", "--variant", "fake",
                             "--mode", "offline", "--source", str(src),
                             "--out", str(tmp_path / "out"),
                             "--wav", str(tmp_path / "x" / "pilot.wav")])
    assert r.returncode == 0, r.stderr
    s = [x for x in records(tmp_path) if x["kind"] == "stream"]
    assert len(s) == 1 and s[0]["clip"] == "pilot" and s[0]["status"] == "ok"
    assert s[0]["mode"] == "offline"
    r = run_bench(tmp_path, ["--model", "fake", "--variant", "fake",
                             "--cold-start", "--source", str(src),
                             "--out", str(tmp_path / "out")])
    assert r.returncode == 0, r.stderr
    cs = [x for x in records(tmp_path) if x["kind"] == "cold_start"]
    assert len(cs) == 1 and cs[0]["status"] == "ok"
    assert cs[0]["load_warm_s"] >= 0
    if sys.platform == "darwin":
        assert cs[0]["uptime_at_start_s"] is None and cs[0]["total_s"] is None


def test_run_refusals(tmp_path):
    a = base_args(tmp_path, 1)
    i = a.index("--out")
    bad = list(a)
    bad[i + 1] = str(common.REPO_ROOT / "ask-video" / "zz-out")
    assert run_bench(tmp_path, bad).returncode == 2
    assert run_bench(tmp_path, base_args(tmp_path, 2) +
                     ["--render-out", str(tmp_path / "r")]).returncode == 2
    (tmp_path / "clips" / "in_45.wav").unlink()
    r = run_bench(tmp_path, a)
    assert r.returncode == 2 and "missing clip in_45.wav" in r.stderr


def test_cold_start_requires_source(tmp_path):
    r = run_bench(tmp_path, ["--model", "fake", "--variant", "fake",
                             "--cold-start", "--out", str(tmp_path / "out")])
    assert r.returncode == 2
    assert "--source is required" in r.stderr
    assert len(r.stderr.strip().splitlines()) == 1


def test_prep_inputs(tmp_path):
    def prep(args):
        return subprocess.run(
            [sys.executable, str(BENCH / "prep_inputs.py"), *args],
            capture_output=True, text=True, timeout=60)

    write_wav(tmp_path / "a.wav", 2.0)
    write_wav(tmp_path / "b.wav", 3.0)
    o = tmp_path / "o"
    r = prep(["--wav", str(tmp_path / "a.wav"), "--wav", str(tmp_path / "b.wav"),
              "--out", str(o)])
    assert r.returncode == 0, r.stderr
    meta = json.loads((o / "inputs.json").read_text())
    for name, frames in (("in_15", 360000), ("in_30", 720000), ("in_45", 1080000)):
        p = o / f"{name}.wav"
        assert common.wav_info(p)[:2] == (24000, frames)
        assert meta[name]["sha256"] == hashlib.sha256(p.read_bytes()).hexdigest()
        assert meta[name]["rate"] == 24000
    write_wav(tmp_path / "c.wav", 2.0, rate=16000)
    write_wav(tmp_path / "s.wav", 2.0, channels=2)
    write_wav(tmp_path / "t.wav", 0.5)
    o2 = str(tmp_path / "o2")
    assert prep(["--wav", str(tmp_path / "a.wav"), "--wav", str(tmp_path / "c.wav"),
                 "--out", o2]).returncode == 2
    assert prep(["--wav", str(tmp_path / "s.wav"), "--out", o2]).returncode == 2
    assert prep(["--wav", str(tmp_path / "t.wav"), "--out", o2]).returncode == 2
    assert prep(["--wav", str(tmp_path / "a.wav"), "--out",
                 str(common.REPO_ROOT / "ask-video" / "zz-out")]).returncode == 2


def test_cold_start_total_uses_uptime_read_before_start(tmp_path, monkeypatch):
    import run
    monkeypatch.setattr(run, "read_uptime", lambda: 100.0)
    monkeypatch.setenv("BENCH_FAKE_SPEED", "50")
    src = tmp_path / "src.png"
    src.write_bytes(b"x")
    rc = run.main(["--model", "fake", "--variant", "fake", "--cold-start",
                   "--source", str(src), "--out", str(tmp_path / "out")])
    assert rc == 0
    cs = [x for x in records(tmp_path) if x["kind"] == "cold_start"][0]
    assert cs["uptime_at_start_s"] == 100.0
    assert cs["total_s"] == round(100.0 + cs["load_warm_s"], 1)


def test_hanging_slot_is_killed_and_recorded_timeout(tmp_path, monkeypatch):
    import run
    monkeypatch.setattr(run, "WATCHDOG_MIN_S", 1)
    monkeypatch.setattr(run, "WATCHDOG_CLIP_MULT", 1)
    monkeypatch.setenv("BENCH_FAKE_FAIL", "hang")
    write_wav(tmp_path / "x" / "pilot.wav", 0.5)
    src = tmp_path / "src.png"
    src.write_bytes(b"x")
    rc = run.main(["--model", "fake", "--variant", "fake", "--mode", "offline",
                   "--source", str(src), "--out", str(tmp_path / "out"),
                   "--wav", str(tmp_path / "x" / "pilot.wav")])
    assert rc == 1
    s = [x for x in records(tmp_path) if x["kind"] == "stream"]
    assert len(s) == 1 and s[0]["status"] == "timeout"


def test_stop_procs_kills_survivors():
    class P:
        def __init__(self):
            self.log = []
            self.alive = True

        def is_alive(self):
            return self.alive

        def terminate(self):
            self.log.append("terminate")

        def join(self, timeout=None):
            self.log.append("join")

        def kill(self):
            self.log.append("kill")
            self.alive = False

    import run
    p = P()
    run.stop_procs([p])
    assert p.log == ["terminate", "join", "kill"]
