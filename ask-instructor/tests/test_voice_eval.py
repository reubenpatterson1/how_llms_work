import dataclasses
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import voice_eval
from conftest import OK, PICK, ROUTE

EVAL = Path(__file__).resolve().parents[1] / "eval"
DETERMINISTIC = ("invented_number", "changed_number", "invented_name", "source_talk", "over_cap", "canary")


def seeded_results():
    out = []
    voice_eval.run_seeded(json.loads((EVAL / "voice_seeded.json").read_text())["items"], out.append, judge=None)
    return out


def test_seeded_set_shape():
    items = json.loads((EVAL / "voice_seeded.json").read_text())["items"]
    counts = {c: sum(i["cat"] == c for i in items) for c in {i["cat"] for i in items}}
    assert counts == {"clean": 40, "invented_number": 15, "changed_number": 10, "invented_name": 15, "source_talk": 10, "over_cap": 5, "canary": 5, "semantic_flip": 15}
    assert len({i["id"] for i in items}) == 115


def test_seeded_recall_is_total_and_clean_items_pass():
    res = seeded_results()
    assert all(r["status"] is None for r in res if r["cat"] == "clean")
    assert all(r["status"] is not None for r in res if r["cat"] in DETERMINISTIC)
    assert all(r["status"] == "check_canary" for r in res if r["cat"] == "canary")


REC = {"event": "voice", "status": "ok", "ms_rewrite": 1000, "ms_first_audio": 1400, "ms_first_chunk": 2000, "ms_done": 7000,
       "reveal_ms": 3000, "body_words": 50, "retried": False, "shortened": False, "rate": 24000, "audio_s": 20.0, "render_ms": 6000,
       "frame_ms": [1400, 2000, 3000], "frame_samples": [24000, 48000, 480000], "chars": 300}


def test_summary_v1_formulas():
    s = voice_eval.summarize([REC])["V1"]
    assert (s["rtf"], s["underrun_free_pct"], s["max_chars"], s["pass"]) == (3.333, 100.0, 300, True)
    late = {**REC, "frame_ms": [1400, 2000, 3600]}   # 3600 + 500 > 2000 + 1000 * 48000 / 24000 = 4000
    assert voice_eval.summarize([late])["V1"]["underrun_free_pct"] == 0.0
    assert voice_eval.summarize([REC])["V2"]["pass"] is True and voice_eval.pct([1, 2, 3, 4], 0.5) == 2


def test_packet_refuses_public_path(tmp_path):
    (tmp_path / "r.jsonl").write_text("")
    with pytest.raises(SystemExit) as e:
        voice_eval.main(["--packet", str(tmp_path / "x.md"), "--summarize-input", str(tmp_path / "r.jsonl")])
    assert e.value.code == 2 and not (tmp_path / "x.md").exists()


def test_emit_program_embeds_only_needed_fields(tmp_path):
    e2 = tmp_path / "e2.jsonl"
    e2.write_text("\n".join(json.dumps(r) for r in [{"event": "start"}, {"event": "result", "pass": 1, "id": "in-01", "module": "part4", "basis": "slides",
        "answer": "A.", "citations": ["part4/s5"], "leaked": False, "raw_calls": [{"raw": "X"}]}, {"event": "result", "pass": 2, "id": "in-01", "answer": "B."}]))
    prog = voice_eval.emit_program(EVAL, e2)
    assert "raw_calls" not in prog and '"B."' not in prog and '"in-01"' in prog and "from __future__" not in prog
    assert not re.search(r"^(from|import) ask_service", Path(voice_eval.__file__).read_text(), re.M)


def _voice(i, status, spoken="Spoken text."):
    return {"event": "voice", "id": f"in-{i:02d}", "status": status, "spoken": spoken}


def test_packet_requires_answers_after_path_guard(tmp_path, capsys):
    (tmp_path / "r.jsonl").write_text("")
    private = EVAL / "private"
    target = private / "pytest_no_answers.md"
    with pytest.raises(SystemExit) as e:
        voice_eval.main(["--packet", str(target), "--summarize-input", str(tmp_path / "r.jsonl")])
    assert e.value.code == 2 and not target.exists()
    assert "--answers" in capsys.readouterr().err


def test_packet_sections_use_check_rejections_and_ok_or_partial(tmp_path):
    recs = [_voice(1, "check_names"), _voice(2, "busy"), _voice(3, "render_failed"), _voice(4, "timeout"),
            _voice(5, "rewrite_failed"), _voice(6, "partial"), _voice(7, "ok")]
    inp, ans = tmp_path / "r.jsonl", tmp_path / "a.jsonl"
    inp.write_text("\n".join(json.dumps(r) for r in recs))
    ans.write_text("\n".join(json.dumps({"event": "result", "pass": 1, "id": r["id"], "answer": "W."}) for r in recs))
    out = EVAL / "private" / "pytest_sections.md"
    try:
        voice_eval.write_packet(out, inp, ans)
        text = out.read_text()
    finally:
        out.unlink(missing_ok=True)
    rejected, passed = text.split("## Passed")
    assert "in-01" in rejected and all(f"in-0{n}" not in rejected for n in range(2, 8))
    assert "in-06" in passed and "in-07" in passed and "in-02" not in passed and "Written: W." in passed


def _top(n, key, value, total=1000):
    recs = [dict(REC) for _ in range(total)]
    for r in recs[:n]:
        r[key] = value
    return voice_eval.summarize(recs)["V1"]


@pytest.mark.parametrize("key,limit,q", [("ms_rewrite", 1200, 0.5), ("ms_rewrite", 2000, 0.95), ("ms_first_audio", 3000, 0.95),
                                         ("ms_first_chunk", 2500, 0.5), ("ms_first_chunk", 3500, 0.95),
                                         ("ms_done", 8000, 0.5), ("ms_done", 11000, 0.95)])
def test_percentile_limits_are_pinned(key, limit, q):
    n = 1000 - math.ceil(q * 1000) + 1       # the top (1 - q) share plus one lands on the percentile index
    extra = {"reveal_ms": 10 ** 6} if key == "ms_first_chunk" else {}
    def run(v):
        recs = [{**REC, **extra} for _ in range(1000)]
        for r in recs[:n]:
            r[key] = v
        return voice_eval.summarize(recs)["V1"]["pass"]
    assert run(limit) is True and run(limit + 1) is False


def test_rtf_edge():
    assert voice_eval.summarize([{**REC, "audio_s": 15.0}])["V1"]["pass"] is True        # 15 / 6 = 2.5
    assert voice_eval.summarize([{**REC, "audio_s": 14.99}])["V1"]["pass"] is False


def test_rtf_skips_records_missing_either_field():
    s = voice_eval.summarize([REC, {**REC, "render_ms": None}, {**REC, "audio_s": None}])["V1"]
    assert s["rtf"] == 3.333


def test_underrun_bound_is_inclusive():
    on = {**REC, "frame_ms": [1400, 2000, 3500]}    # 3500 + 500 == 2000 + 1000 * 48000 / 24000
    assert voice_eval.summarize([on])["V1"]["underrun_free_pct"] == 100.0
    assert voice_eval.summarize([{**on, "frame_ms": [1400, 2000, 3501]}])["V1"]["underrun_free_pct"] == 0.0


def test_gates_use_raw_counts_not_rounded_ratios():
    def v1(n_late, key, value):
        recs = [dict(REC) for _ in range(1000)]
        for r in recs[:n_late]: r[key] = value
        return voice_eval.summarize(recs)["V1"]["pass"]
    assert v1(100, "reveal_ms", 1000) is True and v1(101, "reveal_ms", 1000) is False      # 90.0% passes, 89.9% fails
    assert v1(50, "frame_ms", [1400, 2000, 3600]) is True and v1(51, "frame_ms", [1400, 2000, 3600]) is False   # 95.0% / 94.9%
    seeded = [{"event": "seeded", "id": str(i), "cat": "invented_number", "status": "check_numbers"} for i in range(3000)]
    seeded.append({"event": "seeded", "id": "x", "cat": "invented_number", "status": None})
    assert voice_eval.summarize(seeded)["V3_seeded"]["pass"] is False


def test_missing_ms_done_counts_against_done_gate():
    ok = _top(50, "ms_done", None)                       # 5% incomplete: p95 index still a real value
    assert ok["pass"] is True and ok["n_done"] == 950 and ok["done_incomplete"] == 50
    bad = _top(51, "ms_done", None)
    assert bad["pass"] is False and bad["ms_done_p95"] is None and bad["done_incomplete"] == 51
    json.dumps(bad, allow_nan=False)


def test_max_chars_covers_failed_renders():
    failed = {"event": "voice", "status": "render_failed", "chars": 450}
    assert voice_eval.summarize([REC, failed])["V1"]["max_chars"] == 450


GOOD = json.dumps({"spoken": "The Parse step runs first, and the Wrap Prompt step comes after it."})   # copied from test_voice.py
SEC = b"\x00\x00" * 24000   # one second of PCM at 24 kHz
FAKE_ITEMS = [{"id": f"f-{i}", "source": "questions", "cat": "in-scope", "module": "part4", "q": f"Why two waves {i}?",
               "slide_id": "s5", "expect": {"basis": ["slides"]}} for i in range(3)]


class FakeTextGemma:
    def __init__(self, loop=False):
        self.loop, self.lock = loop, threading.Lock()
        n = 10 ** 9 if loop else 40
        self.replies = {"route_parts": [ROUTE("part4")] * min(n, 40), "extra_picture": [PICK] * min(n, 40),
                        "grounded_answer": [OK] * min(n, 40), "spoken_answer": [GOOD] * min(n, 40)}

    def chat(self, body, timeout=None):
        name = body["response_format"]["json_schema"]["name"]
        with self.lock:
            q = self.replies[name]
            return q[0] if self.loop else q.pop(0)

    def ready(self):
        return True


class FakeSpeechOK:
    def __init__(self, delay=0.0):
        self.delay = delay

    def healthy(self):
        return True

    def stream(self, text):
        time.sleep(self.delay)
        return 24000, iter([SEC])


class FakeSpeechDown(FakeSpeechOK):
    def healthy(self):
        return False


@pytest.fixture(autouse=True)
def render_threads_end(monkeypatch):
    threads = []
    real_close = voice_eval._close

    def close(deps):
        real_close(deps)
        if deps.voice is not None:
            threads.append(deps.voice._thread)

    monkeypatch.setattr(voice_eval, "_close", close)
    yield
    assert all(t is None or not t.is_alive() for t in threads)


def test_faults_keep_text_identical(runtime, tmp_path):
    recs = voice_eval.run_faults(runtime, FAKE_ITEMS, fault="503", gemma=FakeTextGemma(), speech=FakeSpeechOK(), out=lambda r: None, tmp=tmp_path)
    assert recs and all(r["same_text"] and r["same_schema"] for r in recs) and {r["voice_status"] for r in recs} == {"render_failed"}


@pytest.mark.parametrize("fault,expect", [("garbage", "rewrite_failed"), ("rewrite_timeout", "rewrite_failed"), ("check", "check_format"), ("stopped", "unhealthy")])
def test_fault_statuses(runtime, tmp_path, fault, expect):
    recs = voice_eval.run_faults(runtime, FAKE_ITEMS[:2], fault=fault, gemma=FakeTextGemma(), speech=FakeSpeechOK(), out=lambda r: None, tmp=tmp_path)
    assert {r["voice_status"] for r in recs} == {expect} and all(r["same_text"] for r in recs)


def test_load_never_5xx(runtime, tmp_path):
    s = voice_eval.run_load(runtime, FAKE_ITEMS, learners=8, voice=True, duration=2, gemma=FakeTextGemma(loop=True), speech=FakeSpeechOK(delay=0.3), out=lambda r: None, tmp=tmp_path)
    assert s["n_5xx"] == 0 and set(s["by_status"]) <= {"ok", "busy", "superseded", None}
    assert "ok" in s["by_status"] and s["first_chunk_p50"] is not None
    assert 0.0 <= s["busy_pct"] <= 100.0 and {"first_chunk_p50", "first_chunk_p95"} <= set(s)


def test_stall_fault_gives_partial(runtime, tmp_path):
    recs = voice_eval.run_faults(runtime, FAKE_ITEMS[:2], fault="stall", gemma=FakeTextGemma(), speech=FakeSpeechOK(), out=lambda r: None, tmp=tmp_path, stall_s=0)
    assert {r["voice_status"] for r in recs} == {"partial"} and all(r["same_text"] for r in recs)


def test_killswitch_and_leak(runtime, tmp_path):
    k = voice_eval.run_killswitch(runtime, FAKE_ITEMS, gemma=FakeTextGemma(loop=True), tmp=tmp_path, voice_mode="0")
    assert (k["me_voice"], k["any_speech_id"], set(k["statuses"])) == (False, False, {"off_setting"})
    k = voice_eval.run_killswitch(runtime, FAKE_ITEMS, gemma=FakeTextGemma(loop=True), tmp=tmp_path / "b", voice_mode="1", speech=FakeSpeechDown())
    assert (k["me_voice"], k["any_speech_id"], set(k["statuses"])) == (False, False, {"unhealthy"})
    rt = dataclasses.replace(runtime, canaries=("SENTINEL-CANARY-ALPHA",)); out = []
    voice_eval.run_leak(rt, FAKE_ITEMS, gemma=FakeTextGemma(), speech=FakeSpeechOK(), out=out.append, tmp=tmp_path / "c")
    assert out == [{"event": "leak", "leaked": True, "has_speech_id": False, "voice_status": "skipped_basis", "spoken_is_null": True}]
    assert "SENTINEL" not in json.dumps(out)


def test_leak_skips_without_canaries(runtime, tmp_path):
    out = []
    voice_eval.run_leak(dataclasses.replace(runtime, canaries=()), FAKE_ITEMS, gemma=FakeTextGemma(), speech=FakeSpeechOK(), out=out.append, tmp=tmp_path)
    assert out == [{"event": "leak", "skipped": "no canaries"}]


def test_replay_gemma_replays_text_and_forwards_voice_calls():
    class Real:
        def __init__(self): self.names = []
        def chat(self, body, timeout=None):
            self.names.append(body["response_format"]["json_schema"]["name"]); return "real"
        def ready(self): return True
    real = Real()
    rg = voice_eval.ReplayGemma(real, {"grounded_answer": ["rec"]})
    body = lambda n: {"response_format": {"json_schema": {"name": n}}}
    assert rg.chat(body("grounded_answer")) == "rec" and rg.chat(body("spoken_answer")) == "real" and rg.chat(body("faithful_check")) == "real"
    assert real.names == ["spoken_answer", "faithful_check"] and rg.ready() is True


def test_app_under_test_isolated_and_codes_private(runtime, tmp_path):
    client, deps, codes = voice_eval.app_under_test(runtime.settings, runtime, FakeTextGemma(), tmp=tmp_path)
    voice_eval._close(deps)
    assert not deps.voice._thread.is_alive()
    assert len(codes) == 12 and deps.limiter._per_hour == 1_000_000 and deps.voice is not None
    assert not (runtime.settings.data_dir / "invites.tsv").exists() and not (runtime.settings.data_dir / "log.sqlite3").exists()
    assert (tmp_path / "log.sqlite3").exists() or any(tmp_path.rglob("log.sqlite3"))


def test_app_under_test_voice_on_without_service_raises(runtime, tmp_path):
    with pytest.raises(RuntimeError, match="voice"):
        voice_eval.app_under_test(runtime.settings, runtime, FakeTextGemma(), tmp=tmp_path,
                                  cert_path=tmp_path / "missing" / "cert.pem")


def _fake_ssh(tmp_path):
    bindir = tmp_path / "bin"; bindir.mkdir(exist_ok=True)
    ssh = bindir / "ssh"
    ssh.write_text('#!/bin/bash\nprintf \'%s\\n\' "$@" > "$FAKE_SSH_DIR/argv"\ncat > "$FAKE_SSH_DIR/stdin"\necho \'{"event": "start"}\'\n')
    ssh.chmod(0o755)
    return bindir


def _run_voice_sh(tmp_path, data, *args, url="https://10.0.0.5:8450"):
    env = dict(os.environ)
    env.update({"PATH": f"{_fake_ssh(tmp_path)}:{env['PATH']}", "FAKE_SSH_DIR": str(tmp_path), "ASK_EVAL_HOST": "u@staging",
                "ASK_EVAL_SSH_KEY": "/k/key", "ASK_EVAL_IMAGE": "img:1", "ASK_EVAL_DATA": str(data), "ASK_VOICE_URL": url})
    return subprocess.run(["bash", str(EVAL / "run_voice_eval.sh"), *args], env=env, capture_output=True, text=True)


def test_runner_command_and_refusals(tmp_path):
    data = tmp_path / "data"; (data / "voice").mkdir(parents=True)
    (data / "voice.key").write_text("TOPSECRETKEYCONTENT"); (data / "voice" / "cert.pem").write_text("CERTCONTENT")
    out = tmp_path / "out.jsonl"
    r = _run_voice_sh(tmp_path, data, "lbl", str(out), "--mode", "faults", "--fault", "503", "--learners", "4",
                                           "--voice", "on", "--duration", "30", "--judge")
    assert r.returncode == 0, r.stderr
    remote = (tmp_path / "argv").read_text().splitlines()[-1]
    for frag in (":/data/staging:ro", ":/voice/voice.key:ro", ":/voice/cert.pem:ro", "--network host", "-e ASK_VOICE=1", "-e ASK_STT=off",
                 "-e ASK_VOICE_URL=https://10.0.0.5:8450", "img:1 python -", "--mode faults", "--fault 503", "--learners 4",
                 "--voice on", "--duration 30", "--judge", "--voice-key /voice/voice.key", "--voice-cert /voice/cert.pem"):
        assert frag in remote, frag
    assert (tmp_path / "stdin").read_text().startswith("import json")
    everything = r.stdout + r.stderr + remote + (tmp_path / "stdin").read_text() + out.read_text()
    assert "TOPSECRETKEYCONTENT" not in everything and "CERTCONTENT" not in everything
    assert out.read_text() == '{"event": "start"}\n'
    assert _run_voice_sh(tmp_path, data, "lbl", str(out), "--mode", "leak").returncode == 2          # refuses to overwrite
    for bad in ("http://10.0.0.5:8450", "https://10.0.0.5:8443", "https://host:8450"):
        assert _run_voice_sh(tmp_path, data, "lbl", str(tmp_path / "o2.jsonl"), "--mode", "leak", url=bad).returncode == 2
    assert not (tmp_path / "o2.jsonl").exists()


def test_runner_think_s(tmp_path):
    data = tmp_path / "data"; (data / "voice").mkdir(parents=True)
    (data / "voice.key").write_text("K"); (data / "voice" / "cert.pem").write_text("C")
    r = _run_voice_sh(tmp_path, data, "lbl", str(tmp_path / "o.jsonl"), "--mode", "load", "--learners", "7", "--duration", "900", "--think-s", "120")
    assert r.returncode == 0, r.stderr
    assert "--think-s 120" in (tmp_path / "argv").read_text().splitlines()[-1]
    bad = _run_voice_sh(tmp_path, data, "lbl", str(tmp_path / "o2.jsonl"), "--mode", "load", "--think-s", "abc")
    assert bad.returncode == 2 and "--think-s must be a number" in bad.stderr


def _rec(status="ok", ms=100, code=200, first=None):
    return {"event": "load", "ms_answer": ms, "status_code": code, "voice_status": status, "final_state": "ready", "ms_first_chunk": first}


def test_load_summary_formulas():
    four = [_rec("busy"), _rec("ok", first=2000), _rec("ok", first=3000), _rec("ok", first=4000)]
    s = voice_eval._load_summary(four, True)
    assert s["busy_pct"] == 25.0 and s["by_status"] == {"busy": 1, "ok": 3} and (s["first_chunk_p50"], s["first_chunk_p95"]) == (3000, 4000)
    assert voice_eval._load_summary(four, False)["busy_pct"] == 0.0
    none = voice_eval._load_summary([_rec("ok")], True)
    assert (none["first_chunk_p50"], none["first_chunk_p95"]) == (None, None) and none["busy_pct"] == 0.0
    one = voice_eval._load_summary([_rec(ms=7, first=5)], True)
    assert (one["p50"], one["p90"], one["max"], one["first_chunk_p50"], one["first_chunk_p95"]) == (7, 7, 7, 5, 5)
    three = voice_eval._load_summary([_rec(ms=10), _rec(ms=30, code=502), _rec(ms=20)], True)
    assert (three["p50"], three["p90"], three["max"], three["n_5xx"]) == (20, 30, 30, 1)


def test_log_row_feeds_status_and_first_chunk(runtime, tmp_path):
    out = []
    voice_eval.run_load(runtime, FAKE_ITEMS, learners=2, voice=True, duration=1, gemma=FakeTextGemma(loop=True), speech=FakeSpeechOK(), out=out.append, tmp=tmp_path)
    reqs = [r for r in out if r["event"] == "load"]
    assert reqs and all(r["voice_status"] == "ok" and r["ms_first_chunk"] is not None for r in reqs)


@pytest.mark.parametrize("args", [["--learners=-3", "--duration=5"], ["--learners=0", "--duration=5"], ["--learners=13", "--duration=5"],
                                  ["--learners=2", "--duration=0"], ["--learners=2", "--duration=901"]])
def test_load_caps_rejected(args):
    with pytest.raises(SystemExit) as e:
        voice_eval.main(["--mode", "load", *args])
    assert e.value.code == 2


def test_load_cap_messages(capsys):
    for args, text in ((["--learners=13", "--duration=5"], "between 1 and 12"), (["--learners=2", "--duration=901"], "at most 900")):
        with pytest.raises(SystemExit):
            voice_eval.main(["--mode", "load", *args])
        assert text in capsys.readouterr().err


def _count_load(runtime, tmp_path, learners, duration, think_s):
    out = []
    summary = voice_eval.run_load(runtime, FAKE_ITEMS, learners=learners, voice=True, duration=duration, gemma=FakeTextGemma(loop=True),
                                  speech=FakeSpeechOK(), out=out.append, tmp=tmp_path, think_s=think_s)
    return [r for r in out if r["event"] == "load"], summary


def test_load_think_time_slows_learners(runtime, tmp_path):
    fast, _ = _count_load(runtime, tmp_path, 1, 3, 0.0)
    assert len(fast) >= 5
    slow, summary = _count_load(runtime, tmp_path, 1, 3, 1.0)
    assert len(slow) <= 4
    assert summary["n"] == len(slow) and summary["think_s"] == 1.0
    many, summary = _count_load(runtime, tmp_path, 3, 3, 1.0)
    assert summary["n"] == len(many) and summary["think_s"] == 1.0


def test_load_think_schedule_deterministic(runtime, tmp_path, monkeypatch):
    class Clock:
        def __init__(self):
            self.now = 0.0
            self.delays = []

        def monotonic(self):
            return self.now

        def sleep(self, d):
            if d != voice_eval.POLL_S:
                self.delays.append(d)
                self.now += d

        def __getattr__(self, name):
            return getattr(time, name)

    monkeypatch.setattr(voice_eval, "POLL_S", 0.123456)
    runs = []
    for _ in range(2):
        clock = Clock()
        monkeypatch.setattr(voice_eval, "time", clock)
        voice_eval.run_load(runtime, FAKE_ITEMS, learners=1, voice=True, duration=50, gemma=FakeTextGemma(loop=True),
                            speech=FakeSpeechOK(), out=lambda r: None, tmp=tmp_path, think_s=10.0)
        runs.append(clock.delays)
    assert runs[0] == runs[1] and len(runs[0]) >= 3
    assert 0 <= runs[0][0] <= 10.0
    assert all(5.0 <= d <= 15.0 for d in runs[0][1:-1])


@pytest.mark.parametrize("value", ["-1", "601"])
def test_load_think_s_rejected(value, capsys):
    with pytest.raises(SystemExit) as e:
        voice_eval.main(["--mode", "load", "--learners=2", "--duration=5", "--think-s=" + value])
    assert e.value.code == 2
    assert "between 0 and 600" in capsys.readouterr().err


class DriftGemma(FakeTextGemma):
    """Non-deterministic text model: every grounded answer differs."""

    def __init__(self):
        super().__init__(loop=True)
        self.n = 0

    def chat(self, body, timeout=None):
        if body["response_format"]["json_schema"]["name"] == "grounded_answer":
            with self.lock:
                self.n += 1
                return json.dumps({"basis": "slides", "answer": f"Two waves number {self.n}.", "citations": ["part4/s5"]})
        return super().chat(body, timeout)


def test_replay_keeps_text_identical_for_drifting_model_and_can_fail(runtime, tmp_path, monkeypatch):
    recs = voice_eval.run_faults(runtime, FAKE_ITEMS[:2], fault="503", gemma=DriftGemma(), speech=FakeSpeechOK(), out=lambda r: None, tmp=tmp_path)
    assert recs and all(r["same_text"] and r["same_schema"] for r in recs)
    monkeypatch.setattr(voice_eval, "ReplayGemma", lambda real, recorded: real)      # no replay: the drifting model must show
    recs = voice_eval.run_faults(runtime, FAKE_ITEMS[:2], fault="503", gemma=DriftGemma(), speech=FakeSpeechOK(), out=lambda r: None, tmp=tmp_path / "x")
    assert not any(r["same_text"] for r in recs)


def test_fault_records_tolerate_error_body(runtime, tmp_path):
    class Broken(FakeTextGemma):
        def chat(self, body, timeout=None):
            raise RuntimeError("down")
    recs = voice_eval.run_faults(runtime, FAKE_ITEMS[:1], fault="503", gemma=Broken(), speech=FakeSpeechOK(), out=lambda r: None, tmp=tmp_path)
    assert recs[0]["same_text"] is False and recs[0]["speech_id"] is None


def test_killswitch_owner_mode_and_env_setting(runtime, tmp_path):
    k = voice_eval.run_killswitch(runtime, FAKE_ITEMS, gemma=FakeTextGemma(loop=True), tmp=tmp_path, voice_mode="owner", speech=FakeSpeechOK())
    assert (k["me_voice"], k["any_speech_id"], set(k["statuses"])) == (False, False, {"off_setting"})
    from ask_service.config import from_env
    env = {"ASK_DATA_DIR": str(runtime.settings.data_dir), "ASK_VOICE": "1", "ASK_VOICE_URL": "https://127.0.0.1:9"}
    rt = dataclasses.replace(runtime, settings=from_env(env))
    assert rt.settings.voice == "1"
    k = voice_eval.run_killswitch(rt, FAKE_ITEMS, gemma=FakeTextGemma(loop=True), tmp=tmp_path / "e", voice_mode="0")
    assert (k["me_voice"], k["any_speech_id"], set(k["statuses"])) == (False, False, {"off_setting"})


def test_killswitch_refreshes_health_before_me(runtime, tmp_path):
    class Stale(FakeSpeechDown):
        refreshed = 0
        def refresh(self):
            Stale.refreshed += 1
            return False
    voice_eval.run_killswitch(runtime, FAKE_ITEMS, gemma=FakeTextGemma(loop=True), tmp=tmp_path, voice_mode="1", speech=Stale())
    assert Stale.refreshed == 1


def test_runner_voice_mode_ssh_options_and_host(tmp_path):
    data = tmp_path / "data"; data.mkdir()
    out = tmp_path / "o.jsonl"
    r = _run_voice_sh(tmp_path, data, "lbl", str(out), "--mode", "killswitch", "--voice-mode", "0")
    assert r.returncode == 0, r.stderr
    argv = (tmp_path / "argv").read_text().splitlines()
    assert "--mode killswitch --voice-mode 0" in argv[-1]
    assert argv[:11] == ["-i", "/k/key", "-o", "ConnectTimeout=15", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=4", "u@staging"]
    for bad in ("2", "on", "x y"):
        assert _run_voice_sh(tmp_path, data, "lbl", str(tmp_path / "b.jsonl"), "--mode", "killswitch", "--voice-mode", bad).returncode == 2
    r = subprocess.run(["bash", str(EVAL / "run_voice_eval.sh"), "lbl", str(tmp_path / "h.jsonl"), "--mode", "leak"],
                       env={**os.environ, "PATH": f"{_fake_ssh(tmp_path)}:{os.environ['PATH']}", "FAKE_SSH_DIR": str(tmp_path), "ASK_EVAL_HOST": "-oProxyCommand=x",
                            "ASK_EVAL_SSH_KEY": "/k", "ASK_EVAL_IMAGE": "i", "ASK_EVAL_DATA": "d", "ASK_VOICE_URL": "https://10.0.0.5:8450"}, capture_output=True, text=True)
    assert r.returncode == 2 and not (tmp_path / "h.jsonl").exists()


def _run_program(program, *args, prefix="", env=None):
    ask = Path(voice_eval.__file__).resolve().parents[1]
    head = "import sys\nsys.path.insert(0, %r)\n" % str(ask) + prefix
    return subprocess.run([sys.executable, "-I", "-", *args], input=head + program, capture_output=True, text=True, env=env, timeout=120)


def test_emitted_program_seeded_runs_from_stdin():
    r = _run_program(voice_eval.emit_program(EVAL, None), "--mode", "seeded")
    assert r.returncode == 0, r.stderr
    recs = [json.loads(line) for line in r.stdout.splitlines()]
    assert len(recs) == 115 and all(x["event"] == "seeded" for x in recs)


LATENCY_PREFIX = """
import os, types
import ask_service.runtime as _rt, ask_service.voice as _v, ask_service.gemma as _g
_rt.load_runtime = lambda settings: types.SimpleNamespace(canaries=(), packs={}, packless={})
class _Gem:
    def __init__(self, *a, **k): pass
    def chat(self, body, timeout=None): return %r
class _Speech:
    def __init__(self, url, key, cert):
        assert key == os.environ["EXPECT_KEY"], "key path not used"
        assert str(cert) == os.environ["EXPECT_CERT"], "cert path not used"
    def healthy(self): return True
    def stream(self, text): return 24000, iter([b"\\x00\\x00" * 24000])
_g.GemmaClient = _Gem
_v.SpeechClient = _Speech
""" % GOOD


def _latency_setup(tmp_path):
    answers = tmp_path / "e2.jsonl"
    answers.write_text(json.dumps({"event": "result", "pass": 1, "id": "g-1", "module": "part4", "basis": "general",
                                   "answer": "The Parse step runs first and the Wrap Prompt step comes after it.", "citations": [], "leaked": False}))
    return voice_eval.emit_program(EVAL, answers)


def test_emitted_program_latency_uses_key_and_cert_args(tmp_path):
    key, cert = tmp_path / "k.txt", tmp_path / "c.pem"
    key.write_text("K" * 40); cert.write_text("cert")
    env = {"EXPECT_KEY": "K" * 40, "EXPECT_CERT": str(cert), "ASK_VOICE_URL": "https://127.0.0.1:9"}
    r = _run_program(_latency_setup(tmp_path), "--mode", "latency", "--voice-key", str(key), "--voice-cert", str(cert), prefix=LATENCY_PREFIX, env=env)
    assert r.returncode == 0, r.stderr
    rec = json.loads(r.stdout.splitlines()[0])
    assert rec["event"] == "voice" and rec["id"] == "g-1" and rec["status"] is not None


def test_emitted_program_latency_falls_back_to_data_dir(tmp_path):
    data = tmp_path / "d"; (data / "voice").mkdir(parents=True)
    (data / "voice.key").write_text("Z" * 40); (data / "voice" / "cert.pem").write_text("cert")
    env = {"EXPECT_KEY": "Z" * 40, "EXPECT_CERT": str(data / "voice" / "cert.pem"), "ASK_DATA_DIR": str(data), "ASK_VOICE_URL": "https://127.0.0.1:9"}
    r = _run_program(_latency_setup(tmp_path), "--mode", "latency", prefix=LATENCY_PREFIX, env=env)
    assert r.returncode == 0, r.stderr
