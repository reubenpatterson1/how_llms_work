import ast
import json
import re
import subprocess
import sys
import wave
from pathlib import Path

import pytest

import common
import evaluate
import feeder
import metrics
from common import REPO_ROOT

BENCH = Path(__file__).resolve().parents[1] / "tools" / "bench"

HOST_KEYS = {
    "kind", "python", "os", "cpu_count", "gpu", "driver", "compute_cap",
    "gpu_mem_mib", "gpu_count", "bench_commit", "ditto_commit",
    "flashhead_commit",
}


class FakeRun:
    def __init__(self, stdout="", returncode=0):
        self.stdout = stdout
        self.returncode = returncode


def smi_run(cmd, **kw):
    return FakeRun("NVIDIA L40S, 550.54.15, 8.9, 46068\n")


def test_out_dir_inside_repo_is_refused(tmp_path):
    link = tmp_path / "link"
    link.symlink_to(REPO_ROOT)
    for bad in (REPO_ROOT, REPO_ROOT / "ask-video" / "x", link):
        with pytest.raises(SystemExit) as e:
            common.out_dir(bad)
        assert e.value.code == 2
    got = common.out_dir(tmp_path / "o")
    assert got.is_dir()


def test_gitignore_covers_media():
    def ignored(p):
        return subprocess.run(
            ["git", "-C", str(REPO_ROOT), "check-ignore", "-q", p]
        ).returncode

    for p in ("a.png", "a.jpg", "a.jpeg", "a.mp4", "a.wav", "a.key", "a.pem",
              "a.engine", "identities/reuben/x.txt", "bench-out/r.jsonl"):
        assert ignored("ask-video/" + p) == 0, p
    assert ignored("ask-video/tools/bench/run.py") == 1


def test_jsonl_roundtrip_and_nan_refused(tmp_path):
    f = tmp_path / "r.jsonl"
    common.append_jsonl(f, {"kind": "a", "x": 1})
    common.append_jsonl(f, {"kind": "b", "x": 2})
    recs = common.read_jsonl([f])
    assert [r["kind"] for r in recs] == ["a", "b"]
    for r in recs:
        assert r["schema"] == 1
        assert r["ts"].endswith("Z")
    with pytest.raises(ValueError):
        common.append_jsonl(f, {"kind": "c", "x": float("nan")})
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"a": 1}\nnot json\n')
    with pytest.raises(ValueError) as e:
        common.read_jsonl([bad])
    assert ":2:" in str(e.value)


def _wav(path, rate, channels, seconds):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * channels * int(rate * seconds))


def test_wav_info(tmp_path):
    a = tmp_path / "a.wav"
    _wav(a, 24000, 1, 1.5)
    assert common.wav_info(a) == (24000, 36000, 1.5)
    b = tmp_path / "b.wav"
    _wav(b, 24000, 2, 0.5)
    with pytest.raises(ValueError):
        common.wav_info(b)


def test_nvidia_smi_parse_and_absent():
    assert common.nvidia_smi(["x"], run=smi_run) == [
        ["NVIDIA L40S", "550.54.15", "8.9", "46068"]
    ]

    def missing(cmd, **kw):
        raise FileNotFoundError

    def timeout(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 5)

    def nonzero(cmd, **kw):
        return FakeRun("", 1)

    for run in (missing, timeout, nonzero):
        assert common.nvidia_smi(["x"], run=run) is None


def test_host_record_has_no_hostname_or_ip(monkeypatch):
    import platform
    import socket

    monkeypatch.setattr(socket, "gethostname", lambda: "ip-10-1-2-3")
    monkeypatch.setattr(platform, "node", lambda: "ip-10-1-2-3")
    rec = common.host_record(run=smi_run, env={})
    assert set(rec) == HOST_KEYS
    text = json.dumps(rec)
    assert "ip-10-1-2-3" not in text
    assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", text)
    assert rec["kind"] == "host"
    assert rec["gpu"] == "NVIDIA L40S"
    assert rec["compute_cap"] == "8.9"
    assert rec["gpu_mem_mib"] == 46068
    assert rec["gpu_count"] == 1


def test_feeder_schedule():
    state = {"now": 100.0, "slept": []}

    def clock():
        return state["now"]

    def sleep(s):
        state["slept"].append(s)
        state["now"] += s

    f = feeder.Feeder(1.0, t0=100.0, clock=clock, sleep=sleep)
    assert f.available_s(99.9) == 0.0
    assert f.available_s(100.0) == 0.4
    assert f.available_s(100.125) == 0.8
    assert f.available_s(100.3) == 1.0
    f.wait_for(0.4)
    assert state["slept"] == []
    f.wait_for(0.41)
    assert state["now"] == pytest.approx(100.125)
    f.wait_for(5.0)
    assert state["now"] == pytest.approx(100.25)


def test_metrics_worked_examples():
    t = [0.5, 0.6, 1.0, 1.1, 1.9, 2.0]
    assert metrics.first_frame_ms(t) == 500
    assert metrics.speed(t, 2) == 1.667
    assert metrics.start_buffer_ms(t, 2) == 1000
    t2 = [0.5, 0.6, 1.0, 1.1, 3.4, 3.5]
    assert metrics.start_buffer_ms(t2, 2) == 3000
    assert metrics.speed([0.5], 2) is None
    assert metrics.first_frame_ms([]) is None
    assert metrics.speed([], 2) is None
    # batches of identical timestamps: only frames after the first timestamp count
    b = [1.0] * 28 + [2.0] * 28
    assert metrics.speed(b, 25) == 1.12
    assert metrics.speed(b, 25) < round((55 / 25) / 1.0, 3)
    assert metrics.start_buffer_ms([], 2) is None


def rec(**kw):
    base = dict(
        kind="stream", run_id="r1", model="ditto", variant="trt",
        mode="online", concurrency=1, clip="in_15", clip_s=15.0, slot=0,
        fps=25, frames=375, status="ok", error=None, first_frame_ms=500,
        speed=1.5, start_buffer_ms=1000, wall_s=10.0, cpu_pct=50.0,
        peak_vram_mib=1000, gpu_util_mean=50.0, gpu_util_peak=90.0,
        load_s=1.0, warm_s=1.0,
    )
    base.update(kw)
    return base


def run_set(key, c, run_id, **over):
    model, variant = key.split("/")
    return [
        rec(model=model, variant=variant, concurrency=c, run_id=run_id,
            clip=clip, slot=s, **over)
        for clip in evaluate.CLIPS
        for s in range(c)
    ]


def full(key="ditto/trt"):
    out = []
    for c in (1, 2, 3):
        out += run_set(key, c, f"r{c}")
    return out


def statuses(res, key, c):
    return [ch.status for ch in res[key]["checks"][c]]


def test_evaluate_all_pass_pending_then_pass():
    recs = full()
    res = evaluate.evaluate(recs, set())
    r = res["ditto/trt"]
    assert r["verdict"] == "PENDING"
    assert r["slots"] == 3
    assert "c3 speed>=1.0 PASS min=1.500 n=9" in evaluate.format_report(res).splitlines()
    res = evaluate.evaluate(recs, {"ditto/trt"})
    assert res["ditto/trt"]["verdict"] == "PASS"
    assert res["ditto/trt"]["look"].status == "PASS"


def test_evaluate_fails_when_a_slot_errored_or_a_clip_is_missing():
    key = "ditto/trt"
    base = run_set(key, 1, "r1") + run_set(key, 2, "r2")
    # (a)
    c3 = run_set(key, 3, "r3")
    for r in c3:
        if r["clip"] == "in_30" and r["slot"] == 2:
            r["status"] = "error"
            r["error"] = "boom"
    res = evaluate.evaluate(base + c3, set())
    assert [ch.detail for ch in res[key]["checks"][3]] == ["error"] * 3
    assert statuses(res, key, 3) == ["FAIL"] * 3
    assert res[key]["slots"] == 2
    assert res[key]["verdict"] == "PENDING"
    assert "slots 2 (third simultaneous learner gets audio-only)" in evaluate.format_report(res)
    # (b)
    c3 = [r for r in run_set(key, 3, "r3") if r["clip"] != "in_45"]
    res = evaluate.evaluate(base + c3, set())
    assert [ch.detail for ch in res[key]["checks"][3]] == ["missing"] * 3
    # (c)
    c3 = run_set(key, 3, "r3")
    c3 = [r for r in c3 if not (r["clip"] == "in_15" and r["slot"] == 2)]
    res = evaluate.evaluate(base + c3, set())
    assert statuses(res, key, 3) == ["FAIL"] * 3
    assert res[key]["checks"][3][0].detail == "missing"
    # (d)
    b2 = run_set(key, 2, "r2")
    b2[0]["status"] = "error"
    c3 = run_set(key, 3, "r3")
    c3[0]["status"] = "error"
    res = evaluate.evaluate(run_set(key, 1, "r1") + b2 + c3, set())
    assert res[key]["slots"] == 1
    assert res[key]["verdict"] == "FAIL"
    # (e)
    c3 = run_set(key, 3, "r3")
    c3[0]["status"] = "skipped"
    res = evaluate.evaluate(base + c3, set())
    assert [ch.detail for ch in res[key]["checks"][3]] == ["skipped"] * 3
    # (f)
    res = evaluate.evaluate(base, set())
    assert [ch.detail for ch in res[key]["checks"][3]] == ["missing"] * 3


def test_evaluate_boundaries_and_scope():
    key = "ditto/trt"

    def one(**over):
        return evaluate.evaluate(run_set(key, 1, "r1", **over), set())

    assert statuses(one(first_frame_ms=1000), key, 1) == ["PASS"] * 3
    assert statuses(one(first_frame_ms=1001), key, 1)[1] == "FAIL"
    # start_buffer only counts on in_45
    recs = run_set(key, 1, "r1")
    for r in recs:
        if r["clip"] == "in_15":
            r["start_buffer_ms"] = 3000
    assert statuses(evaluate.evaluate(recs, set()), key, 1) == ["PASS"] * 3
    for r in recs:
        if r["clip"] == "in_45":
            r["start_buffer_ms"] = 2001
    assert statuses(evaluate.evaluate(recs, set()), key, 1)[2] == "FAIL"
    res = one(speed=None)
    assert res[key]["checks"][1][0].status == "FAIL"
    assert res[key]["checks"][1][0].detail == "no measure"
    # offline records change nothing
    recs = run_set(key, 1, "r1") + run_set(key, 1, "ro", mode="offline", speed=0.1)
    assert statuses(evaluate.evaluate(recs, set()), key, 1) == ["PASS"] * 3
    # sorted keys
    recs = run_set("zeta/b", 1, "r1") + run_set("alpha/a", 1, "r2")
    text = evaluate.format_report(evaluate.evaluate(recs, set()))
    heads = [ln for ln in text.splitlines() if ln.startswith("== ")]
    assert heads == ["== alpha/a ==", "== zeta/b =="]


def test_evaluate_cli(tmp_path, capsys):
    f = tmp_path / "r.jsonl"
    for r in full():
        common.append_jsonl(f, r)
    assert evaluate.main([str(f), "--look-ok", "ditto/trt"]) == 0
    out = capsys.readouterr().out
    assert "== ditto/trt ==" in out
    assert "verdict PASS" in out
    bad = tmp_path / "bad.jsonl"
    bad.write_text("nope\n")
    assert evaluate.main([str(bad)]) == 2
    assert evaluate.main([str(tmp_path / "missing.jsonl")]) == 2


PROG = """
import sys, importlib.abc
BLOCK = {"numpy","librosa","torch","tensorrt","imageio","cv2","flash_head",
         "stream_pipeline_online","stream_pipeline_offline"}
class F(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name.split(".")[0] in BLOCK:
            raise ImportError(name)
sys.meta_path.insert(0, F())
import pathlib
for p in sorted(pathlib.Path(".").glob("*.py")):
    __import__(p.stem)
"""


def test_bench_sources_are_python_310_and_stdlib_at_import():
    for p in BENCH.glob("*.py"):
        src = p.read_text()
        ast.parse(src, feature_version=(3, 10))
        for bad in ("datetime.UTC", "import tomllib", "typing import Self", "except*"):
            assert bad not in src, (p.name, bad)
    r = subprocess.run([sys.executable, "-c", PROG], cwd=BENCH,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# ---- fix round 1 ----

def _set_last(recs, **over):
    recs[-1].update(over)
    return recs


def _all_fail(res, key, c):
    assert statuses(res, key, c) == ["FAIL"] * 3 or "FAIL" in statuses(res, key, c)


@pytest.mark.parametrize("field,idx", [("speed", 0), ("first_frame_ms", 1)])
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), "x", True])
@pytest.mark.parametrize("pos", ["first", "last"])
def test_non_finite_metrics_never_pass(field, idx, bad, pos):
    key = "ditto/trt"
    c3 = run_set(key, 3, "r3")
    c3[0 if pos == "first" else -1][field] = bad
    recs = run_set(key, 1, "r1") + run_set(key, 2, "r2") + c3
    res = evaluate.evaluate(recs, {key})
    assert res[key]["checks"][3][idx].status == "FAIL"
    assert res[key]["checks"][3][idx].detail == "no measure"
    assert res[key]["slots"] == 2


def test_non_finite_start_buffer_fails():
    key = "ditto/trt"
    recs = run_set(key, 1, "r1")
    for r in recs:
        if r["clip"] == "in_45":
            r["start_buffer_ms"] = float("nan")
    res = evaluate.evaluate(recs, set())
    assert res[key]["checks"][1][2].status == "FAIL"


def test_read_jsonl_rejects_nan_constants(tmp_path):
    f = tmp_path / "n.jsonl"
    f.write_text('{"speed": NaN}\n')
    with pytest.raises(ValueError) as e:
        common.read_jsonl([f])
    assert ":1:" in str(e.value)
    f.write_text('{"speed": Infinity}\n')
    with pytest.raises(ValueError):
        common.read_jsonl([f])
    assert evaluate.main([str(f)]) == 2


@pytest.mark.parametrize("status", ["timeout", "failed", None])
def test_only_ok_status_counts(status):
    key = "ditto/trt"
    recs = run_set(key, 1, "r1")
    if status is None:
        del recs[0]["status"]
    else:
        recs[0]["status"] = status
    res = evaluate.evaluate(recs, set())
    assert [c.status for c in res[key]["checks"][1]] == ["FAIL"] * 3
    assert [c.detail for c in res[key]["checks"][1]] == ["error"] * 3
    assert res[key]["slots"] == 0


@pytest.mark.parametrize(
    "missing",
    ["slot", "run_id", "clip", "concurrency", "model", "status", "variant", "mode"],
)
def test_cli_missing_required_key_exits_2(tmp_path, capsys, missing):
    f = tmp_path / "m.jsonl"
    recs = full()
    for r in recs:
        common.append_jsonl(f, r)
    lines = f.read_text().splitlines()
    d = json.loads(lines[1])
    del d[missing]
    lines[1] = json.dumps(d)
    f.write_text("\n".join(lines) + "\n")
    assert evaluate.main([str(f)]) == 2
    err = capsys.readouterr().err
    assert ":2:" in err and missing in err
    assert "Traceback" not in err


def test_boundaries_exact():
    key = "ditto/trt"

    def st(**over):
        return statuses(evaluate.evaluate(run_set(key, 1, "r1", **over), set()), key, 1)

    assert st(speed=1.0)[0] == "PASS"
    assert st(speed=0.999)[0] == "FAIL"
    assert st(first_frame_ms=1000)[1] == "PASS"
    assert st(first_frame_ms=1001)[1] == "FAIL"
    assert st(start_buffer_ms=2000)[2] == "PASS"
    assert st(start_buffer_ms=2001)[2] == "FAIL"
    res = evaluate.evaluate(run_set(key, 1, "r1", speed=0.995), set())
    assert res[key]["checks"][1][0].detail == "min=0.995 n=3"


@pytest.mark.parametrize("out", ["[N/A], [N/A], [N/A], [N/A]\n", "NVIDIA L40S, 550\n", "NVIDIA L40S, 550.54, 8.9, [N/A]\n"])
def test_host_record_tolerates_bad_smi(out):
    rec = common.host_record(run=lambda cmd, **kw: FakeRun(out), env={})
    assert set(rec) == HOST_KEYS
    assert rec["gpu_mem_mib"] is None
    assert rec["gpu_count"] == 1


def test_short_ok_record_fails_and_full_passes():
    key = "ditto/trt"
    res = evaluate.evaluate(run_set(key, 1, "r1", frames=373), set())
    assert [ch.detail for ch in res[key]["checks"][1]] == ["short"] * 3
    assert statuses(res, key, 1) == ["FAIL"] * 3
    res = evaluate.evaluate(run_set(key, 1, "r1", frames=374), set())
    assert statuses(res, key, 1) == ["PASS"] * 3
    res = evaluate.evaluate(run_set(key, 1, "r1"), set())
    assert statuses(res, key, 1) == ["PASS"] * 3


def test_report_prints_setup_ms_next_to_first_frame():
    key = "ditto/trt"
    recs = run_set(key, 1, "r1")
    for r, v in zip(recs, (100, 300, 200)):
        r["setup_ms"] = v
    lines = evaluate.format_report(evaluate.evaluate(recs, set())).splitlines()
    i = [n for n, ln in enumerate(lines) if ln.startswith("c1 first_frame")][0]
    assert lines[i + 1] == "c1 setup_ms median=200 max=300 (informational)"
