import base64
import collections
import hashlib
import json
import threading
import time
from pathlib import Path

import pytest
from flask import Flask, jsonify, request
from werkzeug.serving import make_server

import video_probe

INVITES = ["inv-secret-aaa", "inv-secret-bbb", "inv-secret-ccc", "inv-secret-ddd"]
SPEECH_ID = "0123456789abcdef0123456789abcdef"


class Fake:
    def __init__(self, ticks=1, delay=0.0, ready_tick=1, range_delay=0.0, answer_delay=0.0):
        self.questions = []
        self.ports = []
        self.inflight = 0
        self.max_inflight = 0
        self.lock = threading.Lock()
        self.polls = collections.Counter()
        self.bodies = []
        self.counter = 0
        self.by_invite = collections.defaultdict(list)
        self.in_answer = collections.Counter()
        self.overlaps = 0
        app = Flask(__name__)

        @app.post("/api/ask/answer")
        def answer():
            data = request.get_json()
            self.bodies.append(data)
            self.questions.append(data["question"])
            self.counter += 1
            who = request.headers.get("X-Ask-Invite")
            self.by_invite[who].append(data["question"])
            with self.lock:
                self.in_answer[who] += 1
                others = sum(v for k, v in self.in_answer.items() if k != who)
                if others and (who == INVITES[3] or self.in_answer[INVITES[3]]):
                    self.overlaps += 1
            time.sleep(answer_delay)
            with self.lock:
                self.in_answer[who] -= 1
            return jsonify({"id": "row-%d" % self.counter, "answer": "secret answer text",
                            "speech_id": SPEECH_ID, "video": bool(data["video"])})

        @app.before_request
        def enter():
            with self.lock:
                self.ports.append(request.environ.get("REMOTE_PORT"))
                self.inflight += 1
                self.max_inflight = max(self.max_inflight, self.inflight)

        @app.teardown_request
        def leave(exc):
            with self.lock:
                self.inflight -= 1

        @app.get("/api/ask/speech")
        def speech():
            time.sleep(delay)
            with self.lock:
                self.polls["speech"] += 1
                n = self.polls["speech"]
            return jsonify({"state": "ready" if n >= ticks else "pending", "done": n >= ticks})

        @app.get("/api/ask/video")
        def video():
            if request.args.get("from") is not None:
                time.sleep(range_delay if request.args.get("from") == "0" else 0)
                return b"xxxx"
            time.sleep(delay)
            with self.lock:
                self.polls["video"] += 1
                n = self.polls["video"]
            if n < ready_tick:
                return jsonify({"state": "pending", "chunks": 0, "done": False})
            return jsonify({"state": "ready", "chunks": 4, "done": n >= ticks})

        self.server = make_server("localhost", 0, app, threaded=True)
        self.base = f"http://localhost:{self.server.server_port}/api/ask"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(video_probe, "POLL_S", 0.01)
    monkeypatch.setattr(video_probe, "ROUND_GAP_S", 0)
    f = Fake()
    yield f
    f.close()


def write_questions(tmp_path, n=12):
    items = [{"id": "in-%02d" % i, "cat": "in-scope", "module": "part4", "q": "Q%d" % i} for i in range(n)]
    items.append({"id": "out-1", "cat": "out-of-scope", "module": "part4", "q": "OUT"})
    items.append({"id": "in-x", "cat": "in-scope", "module": "part1", "q": "OTHER"})
    p = tmp_path / "questions.json"
    p.write_text(json.dumps({"questions": items}))
    return p


def run(fake, tmp_path, monkeypatch, *extra, invites=INVITES, nq=12):
    monkeypatch.setenv("ASK_PROBE_INVITES", ",".join(invites))
    out = tmp_path / "out"
    argv = ["--base", fake.base, "--module", "part4", "--questions", str(write_questions(tmp_path, nq)),
            "--out", str(out), "--gap-s", "0", *extra]
    rc = video_probe.main(argv, allow_http=True)
    recs = []
    if (out / "records.jsonl").exists():
        recs = [json.loads(line) for line in (out / "records.jsonl").read_text().splitlines()]
    return rc, recs, out


def test_refuses_http_repo_out_and_missing_invites(tmp_path, monkeypatch, fake):
    q = write_questions(tmp_path)
    monkeypatch.setenv("ASK_PROBE_INVITES", ",".join(INVITES))
    https = "https://example.invalid/api/ask"
    base = ["--module", "part4", "--questions", str(q), "--mode", "latency", "--n", "1"]
    # http without allow_http
    assert video_probe.main(["--base", fake.base, *base, "--out", str(tmp_path / "o1")]) == 2
    # wrong suffix
    assert video_probe.main(["--base", "https://example.invalid/api", *base, "--out", str(tmp_path / "o2")]) == 2
    # out inside the repository
    inside = Path(video_probe.__file__).resolve().parent / "probe-out-x"
    assert video_probe.main(["--base", https, *base, "--out", str(inside)]) == 2
    assert not inside.exists()
    # records.jsonl already there
    held = tmp_path / "o3"
    held.mkdir()
    (held / "records.jsonl").write_text("")
    assert video_probe.main(["--base", https, *base, "--out", str(held)]) == 2
    # missing invites
    monkeypatch.delenv("ASK_PROBE_INVITES")
    assert video_probe.main(["--base", https, *base, "--out", str(tmp_path / "o4")]) == 2
    # save dir inside the repository
    monkeypatch.setenv("ASK_PROBE_INVITES", "a")
    assert video_probe.main(["--base", https, "--module", "part4", "--questions", str(q), "--mode", "save",
                             "--n", "1", "--out", str(tmp_path / "o5"), "--save", str(inside)]) == 2


def test_latency_records_and_no_secrets(tmp_path, monkeypatch, fake):
    rc, recs, out = run(fake, tmp_path, monkeypatch, "--mode", "latency", "--n", "2", "--video", "on")
    assert rc == 0 and len(recs) == 2
    keys = {"kind", "mode", "round", "invite", "tag", "video_requested", "video_flag", "ms_answer",
            "ms_speech_ready", "ms_video_ready", "ms_play_start", "chunks", "arrivals_ms", "video_final",
            "max_status", "underrun_free", "reqs", "t_start", "gate_wait_ms"}
    for r in recs:
        assert set(r) == keys
        assert r["kind"] == "answer" and r["mode"] == "latency" and r["invite"] == "a"
        assert r["video_requested"] is True and r["video_flag"] is True
        assert r["chunks"] == 3 and len(r["arrivals_ms"]) == 3 and r["video_final"] == "ready"
        assert r["max_status"] == 200
    assert recs[0]["tag"] == hashlib.sha256(b"row-1").hexdigest()[:8]
    text = (out / "records.jsonl").read_text()
    for secret in INVITES + [SPEECH_ID, fake.base, "secret answer text", "row-1", "localhost"]:
        assert secret not in text
    assert fake.bodies[0] == {"module": "part4", "question": "Q0", "source": "typed", "voice": True,
                              "video": True}


GATE_SENTINEL = "gateuser:SENTINEL_NOT_A_REAL_KEY_000"


def capture_requests(monkeypatch):
    seen = []
    real = video_probe.Probe._open

    def spy(self, method, url, headers, data):
        seen.append(headers)
        return real(self, method, url, headers, data)

    monkeypatch.setattr(video_probe.Probe, "_open", spy)
    return seen


def test_gate_header_absent_when_unset(tmp_path, monkeypatch, fake):
    monkeypatch.delenv("ASK_PROBE_GATE", raising=False)
    seen = capture_requests(monkeypatch)
    rc, recs, out = run(fake, tmp_path, monkeypatch, "--mode", "latency", "--n", "1", "--video", "on")
    assert rc == 0 and seen
    assert all("Authorization" not in h for h in seen)


def test_gate_header_sent_when_set(tmp_path, monkeypatch, fake):
    monkeypatch.setenv("ASK_PROBE_GATE", GATE_SENTINEL)
    seen = capture_requests(monkeypatch)
    rc, recs, out = run(fake, tmp_path, monkeypatch, "--mode", "latency", "--n", "1", "--video", "on")
    assert rc == 0 and seen
    expected = "Basic " + base64.b64encode(GATE_SENTINEL.encode()).decode()
    assert all(h.get("Authorization") == expected for h in seen)


def test_gate_secret_not_in_records(tmp_path, monkeypatch, fake):
    monkeypatch.setenv("ASK_PROBE_GATE", GATE_SENTINEL)
    rc, recs, out = run(fake, tmp_path, monkeypatch, "--mode", "latency", "--n", "1", "--video", "on")
    assert rc == 0 and recs
    text = (out / "records.jsonl").read_text()
    encoded = base64.b64encode(GATE_SENTINEL.encode()).decode()
    assert "SENTINEL_NOT_A_REAL_KEY_000" not in text and encoded not in text


def test_f2_start_is_play_start_not_status_ready():
    # status ready at 1000, first range fetch lands at 2300 (1.3 s), later fragments on schedule
    arrivals = [2300, 2300, 3300, 4300]
    assert video_probe.underrun_free(2300, arrivals) is True
    assert video_probe.underrun_free(1000, arrivals) is False


def test_play_start_after_first_ready_fetch(tmp_path, monkeypatch):
    monkeypatch.setattr(video_probe, "POLL_S", 0.01)
    f = Fake(ticks=3, ready_tick=2, range_delay=0.3)
    try:
        rc, recs, _ = run(f, tmp_path, monkeypatch, "--mode", "latency", "--n", "1", "--video", "on")
    finally:
        f.close()
    r = recs[0]
    assert r["ms_play_start"] is not None and r["ms_video_ready"] is not None
    assert r["ms_play_start"] >= r["ms_video_ready"] + 250
    assert r["ms_play_start"] >= max(r["arrivals_ms"])
    assert r["underrun_free"] is True


def test_speech_and_video_polled_concurrently(tmp_path, monkeypatch):
    monkeypatch.setattr(video_probe, "POLL_S", 0.01)
    f = Fake(ticks=4, delay=0.05)
    try:
        run(f, tmp_path, monkeypatch, "--mode", "latency", "--n", "1", "--video", "on")
        assert f.max_inflight >= 2
    finally:
        f.close()


def test_keep_alive_reuses_connections(tmp_path, monkeypatch):
    # werkzeug always answers Connection: close, so use a plain HTTP/1.1 keep-alive server here
    import http.server
    ports, polls = [], collections.Counter()

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def reply(self, body):
            ports.append(self.client_address[1])
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.reply(json.dumps({"id": "r", "speech_id": SPEECH_ID, "video": True}).encode())

        def do_GET(self):
            kind = "speech" if "/speech" in self.path else "video"
            if "from=" in self.path:
                return self.reply(b"xxxx")
            polls[kind] += 1
            done = polls[kind] >= 4
            self.reply(json.dumps({"state": "ready", "chunks": 4, "done": done}).encode())

    srv = http.server.ThreadingHTTPServer(("localhost", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(video_probe, "POLL_S", 0.01)
    monkeypatch.setenv("ASK_PROBE_INVITES", ",".join(INVITES))
    try:
        probe = video_probe.Probe("http://localhost:%d/api/ask" % srv.server_port, "part4", ["Q"], INVITES,
                                  "latency", tmp_path / "r.jsonl")
        probe.answer("a", "latency", 0)
    finally:
        srv.shutdown()
    assert len(ports) > 6
    # main thread, speech thread and video thread: one connection each
    assert len(set(ports)) == 3


def test_reqs_shape_and_privacy(tmp_path, monkeypatch, fake):
    monkeypatch.setenv("ASK_PROBE_GATE", GATE_SENTINEL)
    rc, recs, out = run(fake, tmp_path, monkeypatch, "--mode", "latency", "--n", "1", "--video", "on")
    reqs = recs[0]["reqs"]
    assert reqs
    kinds = {q["k"] for q in reqs}
    assert {"answer", "speech", "video", "video-range"} <= kinds
    for q in reqs:
        assert set(q) == {"k", "s", "bytes", "ms", "t", "tw"}
        for v in q.values():
            if isinstance(v, str):
                assert "http" not in v and "id=" not in v
    assert next(q for q in reqs if q["k"] == "video-range")["bytes"] == 4


def test_latency_video_off(tmp_path, monkeypatch, fake):
    rc, recs, _ = run(fake, tmp_path, monkeypatch, "--mode", "latency", "--n", "1", "--video", "off")
    assert recs[0]["video_requested"] is False and recs[0]["video_flag"] is False
    assert recs[0]["ms_video_ready"] is None and recs[0]["underrun_free"] is None
    assert recs[0]["ms_speech_ready"] is not None


def test_underrun_calc():
    f = video_probe.underrun_free
    assert f(4000, [3000, 3800, 4300, 5600, 6400]) is True
    assert f(4000, [3000, 3800, 4300, 6600, 7000]) is False
    assert f(None, [3000, 3800]) is None
    # k=2: arrival + 500 == ready + 2000 passes, one ms later fails
    assert f(4000, [3000, 3800, 5500]) is True
    assert f(4000, [3000, 3800, 5501]) is False


def test_summarize_boundaries_extra(tmp_path, capsys):
    vids = [rec(tag="u%d" % i, underrun_free=(i >= 3)) for i in range(50)]
    assert line_of(summarize(tmp_path, vids, [], capsys), "F2").startswith("F2 FAIL share=0.94")
    vids[2]["underrun_free"] = True
    assert line_of(summarize(tmp_path, vids, [], capsys), "F2").startswith("F2 PASS share=0.96")

    def f8(b_slow):
        rs = [rec(mode="f8", phase="A", invite="d", ms_answer=1000) for _ in range(10)]
        rs += [rec(mode="f8", phase="B", invite="d", ms_answer=1000) for _ in range(10 - 2)]
        rs += [rec(mode="f8", phase="B", invite="d", ms_answer=b_slow) for _ in range(2)]
        return rs
    assert line_of(summarize(tmp_path, f8(1100), [], capsys), "F8").startswith("F8 PASS")
    l = line_of(summarize(tmp_path, f8(1111), [], capsys), "F8")
    assert l.startswith("F8 FAIL") and "p50 B/A=1.00" in l and "p90 B/A=1.11" in l


def test_burst_needs_three_and_f8_needs_four(tmp_path, monkeypatch, fake):
    (tmp_path / "a").mkdir()
    rc, recs, _ = run(fake, tmp_path / "a", monkeypatch, "--mode", "burst", "--n", "1", invites=INVITES[:2])
    assert rc == 2 and recs == []
    (tmp_path / "b").mkdir()
    rc, recs, _ = run(fake, tmp_path / "b", monkeypatch, "--mode", "f8", "--n", "1", invites=INVITES[:3])
    assert rc == 2 and recs == []
    (tmp_path / "c").mkdir()
    rc, recs, _ = run(fake, tmp_path / "c", monkeypatch, "--mode", "burst", "--n", "1", invites=INVITES[:3])
    assert rc == 0 and len(recs) == 3 and {r["invite"] for r in recs} == {"a", "b", "c"}


def test_question_cycling(tmp_path, monkeypatch, fake):
    rc, recs, _ = run(fake, tmp_path, monkeypatch, "--mode", "burst", "--n", "5")
    assert rc == 0 and len(recs) == 20
    assert collections.Counter(r["round"] for r in recs) == {0: 4, 1: 4, 2: 4, 3: 4, 4: 4}
    got = [int(q[1:]) for q in fake.questions]
    for r in range(5):
        assert sorted(got[4 * r:4 * r + 4]) == sorted((4 * r + j) % 12 for j in range(4))
    assert collections.Counter(got) == collections.Counter(list(range(12)) + list(range(8)))


def test_f8_phases(tmp_path, monkeypatch, fake):
    rc, recs, _ = run(fake, tmp_path, monkeypatch, "--mode", "f8", "--n", "2")
    assert rc == 0
    a = [r for r in recs if r["phase"] == "A"]
    b_d = [r for r in recs if r["phase"] == "B" and r["invite"] == "d"]
    assert len(a) == 2 and len(b_d) == 2 and all(r["invite"] == "d" for r in a)
    assert all(r["video_requested"] is False for r in a + b_d)
    assert any(r["phase"] == "B" and r["invite"] in "abc" and r["video_requested"] for r in recs)
    c_d = [r for r in recs if r["phase"] == "C" and r["invite"] == "d"]
    assert len(c_d) == 2 and all(r["video_requested"] is False for r in c_d)
    c_load = [r for r in recs if r["phase"] == "C" and r["invite"] in "abc"]
    assert c_load and all(r["video_requested"] is False for r in c_load)
    assert all(r["video_requested"] for r in recs if r["phase"] == "B" and r["invite"] in "abc")
    assert {(b["voice"], b["video"]) for b in fake.bodies} >= {(True, True), (True, False), (False, False)}
    assert [r["phase"] for r in recs if r["invite"] == "d"] == ["A", "A", "B", "B", "C", "C"]


def test_f8_d_questions_identical_across_phases(tmp_path, monkeypatch):
    monkeypatch.setattr(video_probe, "POLL_S", 0.01)
    f = Fake(answer_delay=0.005)
    try:
        rc, recs, _ = run(f, tmp_path, monkeypatch, "--mode", "f8", "--n", "3")
    finally:
        f.close()
    assert rc == 0
    d = f.by_invite[INVITES[3]]
    assert len(d) == 9
    assert d[0:3] == d[3:6] == d[6:9] == ["Q0", "Q1", "Q2"]


def test_f8_gate_d_never_overlaps_loaders(tmp_path, monkeypatch):
    monkeypatch.setattr(video_probe, "POLL_S", 0.01)
    f = Fake(answer_delay=0.02)
    try:
        rc, recs, _ = run(f, tmp_path, monkeypatch, "--mode", "f8", "--n", "3")
    finally:
        f.close()
    assert rc == 0
    assert len(f.by_invite[INVITES[0]]) > 0
    assert f.overlaps == 0


def test_gated_answer_measured_from_post_start(tmp_path, monkeypatch):
    monkeypatch.setattr(video_probe, "POLL_S", 0.01)
    f = Fake(answer_delay=0.02)
    try:
        probe = video_probe.Probe(f.base, "part4", ["Q"], INVITES, "f8", tmp_path / "r.jsonl")
        with probe.gate:
            probe.loaders_in_answer += 1

        def release():
            time.sleep(0.1)
            with probe.gate:
                probe.loaders_in_answer -= 1
                probe.gate.notify_all()
        threading.Thread(target=release).start()
        probe.answer("d", "f8", 0, voice=False, video=False, phase="B")
        probe.answer("d", "f8", 0, voice=False, video=False)
    finally:
        f.close()
    recs = [json.loads(l) for l in (tmp_path / "r.jsonl").read_text().splitlines()]
    gated = [r for r in recs if r.get("phase") == "B"][0]
    ungated = [r for r in recs if "phase" not in r][0]
    assert gated["ms_answer"] < 80 and gated["gate_wait_ms"] >= 60
    assert ungated["gate_wait_ms"] == 0


def test_burst_does_not_use_gate(tmp_path, monkeypatch):
    monkeypatch.setattr(video_probe, "POLL_S", 0.01)
    monkeypatch.setattr(video_probe, "ROUND_GAP_S", 0)
    f = Fake(answer_delay=0.02)
    try:
        run(f, tmp_path, monkeypatch, "--mode", "burst", "--n", "1")
    finally:
        f.close()
    assert f.overlaps > 0


def test_records_carry_absolute_times(tmp_path, monkeypatch, fake):
    before = time.time()
    rc, recs, _ = run(fake, tmp_path, monkeypatch, "--mode", "latency", "--n", "1", "--video", "on")
    assert isinstance(recs[0]["t_start"], float) and before - 1 <= recs[0]["t_start"] <= time.time() + 1
    assert recs[0]["reqs"] and all(isinstance(q["tw"], float) for q in recs[0]["reqs"])


def test_latency_uses_take_index(tmp_path, monkeypatch, fake):
    monkeypatch.setattr(video_probe.Probe, "take_index", lambda self: 5)
    rc, recs, _ = run(fake, tmp_path, monkeypatch, "--mode", "latency", "--n", "2", "--video", "off")
    assert fake.questions == ["Q5", "Q5"]


def test_save_writes_clips(tmp_path, monkeypatch, fake):
    save = tmp_path / "clips"
    rc, recs, _ = run(fake, tmp_path, monkeypatch, "--mode", "save", "--n", "2", "--save", str(save))
    assert rc == 0 and len(recs) == 2
    assert (save / "0.mp4").read_bytes() == b"xxxx" and (save / "1.mp4").exists()


def rec(**kw):
    base = {"kind": "answer", "mode": "latency", "round": 0, "invite": "a", "tag": "t0", "video_requested": True,
            "video_flag": True, "ms_answer": 1000, "ms_speech_ready": 1100, "ms_video_ready": 5500,
            "chunks": 3, "arrivals_ms": [], "video_final": "ready", "max_status": 200, "underrun_free": True}
    base.update(kw)
    return base


def summarize(tmp_path, recs, server_lines=None, capsys=None):
    f = tmp_path / "r.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in recs))
    argv = ["--summarize", str(f)]
    if server_lines is not None:
        s = tmp_path / "server.log"
        s.write_text("\n".join(server_lines))
        argv += ["--server-log", str(s)]
    assert video_probe.main(argv) == 0
    return capsys.readouterr().out.splitlines()


def sline(tag, status="ok", first=4500, ready=5000, ufree="1"):
    return ("2026-12-20 INFO ask_service.video: video job tag=%s status=%s chunks=5 first_ms=%s "
            "start_to_ready_ms=%s speed=1.00 underrun_free=%s" % (tag, status, first, ready, ufree))


def f1_set(ready_after, first, speech_on=1100, speech_off=1000, n=20):
    recs, lines = [], []
    for i in range(n):
        recs.append(rec(tag="v%d" % i, ms_video_ready=1000 + ready_after))
        lines.append(sline("v%d" % i, first=first))
        recs.append(rec(tag="o%d" % i, video_requested=False, video_flag=False, ms_video_ready=None,
                        underrun_free=None, ms_speech_ready=1000 + speech_off))
    for r in recs:
        if r["video_requested"]:
            r["ms_speech_ready"] = 1000 + speech_on - 100
    return recs, lines


def line_of(out, gate):
    return [x for x in out if x.startswith(gate)][0]


def test_summarize_thresholds(tmp_path, capsys):
    # speech on = 1000 vs off = 1000 -> ratio 1.00; p50 and p95 of ready-after-answer at the boundaries
    recs, lines = [], []
    for i in range(20):
        ra = 6000 if i == 19 else 4500
        recs.append(rec(tag="v%d" % i, ms_video_ready=1000 + ra, ms_speech_ready=1100))
        lines.append(sline("v%d" % i, first=4500))
        recs.append(rec(tag="o%d" % i, video_requested=False, video_flag=False, ms_video_ready=None,
                        underrun_free=None, ms_speech_ready=1100))
    out = summarize(tmp_path, recs, lines, capsys)
    l = line_of(out, "F1")
    assert l.startswith("F1 PASS") and "p50=4500" in l and "p95=" in l
    # speech on/off 1.10 passes, 1.11 fails (on = 110 ms after answer, off = 100 ms)
    for r in recs:
        if r["video_requested"]:
            r["ms_speech_ready"] = 1110
    assert line_of(summarize(tmp_path, recs, lines, capsys), "F1").startswith("F1 PASS")
    for r in recs:
        if r["video_requested"]:
            r["ms_speech_ready"] = 1111
    assert line_of(summarize(tmp_path, recs, lines, capsys), "F1").startswith("F1 FAIL")
    for r in recs:
        if r["video_requested"]:
            r["ms_speech_ready"] = 1100
    # p50 one more fails
    for r in recs:
        if r["video_requested"]:
            r["ms_video_ready"] = 1000 + 4501
    assert line_of(summarize(tmp_path, recs, lines, capsys), "F1").startswith("F1 FAIL")
    # p95 6000 passes, 6001 fails
    for r in recs:
        if r["video_requested"]:
            r["ms_video_ready"] = 1000 + 4500
    recs[2 * 18]["ms_video_ready"] = 1000 + 6001
    recs[2 * 19]["ms_video_ready"] = 1000 + 6001
    assert line_of(summarize(tmp_path, recs, lines, capsys), "F1").startswith("F1 FAIL")
    recs[2 * 18]["ms_video_ready"] = 1000 + 6000
    recs[2 * 19]["ms_video_ready"] = 1000 + 6000
    assert line_of(summarize(tmp_path, recs, lines, capsys), "F1").startswith("F1 PASS")
    # server first_ms p95 4500 passes (above), 4501 fails
    lines2 = [sline("v%d" % i, first=4501) for i in range(20)]
    assert line_of(summarize(tmp_path, recs, lines2, capsys), "F1").startswith("F1 FAIL")
    # unknown tags in the server log are ignored
    assert line_of(summarize(tmp_path, recs, lines + [sline("zzzz", first=99999)], capsys), "F1").startswith("F1 PASS")

    # F2: share 0.95 passes, one fewer fails
    vids = [rec(tag="u%d" % i, underrun_free=(i >= 1)) for i in range(20)]
    assert line_of(summarize(tmp_path, vids, [], capsys), "F2") == "F2 PASS share=0.95"
    vids[1]["underrun_free"] = False
    assert line_of(summarize(tmp_path, vids, [], capsys), "F2").startswith("F2 FAIL share=0.90")

    # F8: B/A with p50 and p90 at 1.10 passes, above fails
    def f8(b):
        rs = [rec(mode="f8", phase="A", invite="d", video_requested=False, ms_answer=1000) for _ in range(10)]
        rs += [rec(mode="f8", phase="B", invite="d", video_requested=False, ms_answer=b) for _ in range(10)]
        rs += [rec(mode="f8", phase="B", invite="a", ms_answer=99999) for _ in range(3)]
        return rs
    l = line_of(summarize(tmp_path, f8(1100), [], capsys), "F8")
    assert l == "F8 PASS p50 B/A=1.10 p90 B/A=1.10"
    assert line_of(summarize(tmp_path, f8(1101), [], capsys), "F8").startswith("F8 FAIL")


def _f8_recs(a=1000, b=1000, c=1000, with_c=True):
    rs = [rec(mode="f8", phase="A", invite="d", video_requested=False, ms_answer=a) for _ in range(10)]
    rs += [rec(mode="f8", phase="B", invite="d", video_requested=False, ms_answer=b) for _ in range(10)]
    if with_c:
        rs += [rec(mode="f8", phase="C", invite="d", video_requested=False, ms_answer=c) for _ in range(10)]
        rs += [rec(mode="f8", phase="C", invite="a", video_requested=False, ms_answer=99999) for _ in range(3)]
    return rs


def test_f8_control_pass_fail_na():
    assert video_probe._f8_control(_f8_recs(b=1100)) == "F8-video-effect PASS p50 B/C=1.10 p90 B/C=1.10"
    l = video_probe._f8_control(_f8_recs(b=1101))
    assert l.startswith("F8-video-effect FAIL") and "p50 B/C=1.10" in l
    assert video_probe._f8_control(_f8_recs(with_c=False)) == "F8-video-effect n/a (no control phase)"
    assert video_probe._f8(_f8_recs(with_c=False)) == "F8 PASS p50 B/A=1.00 p90 B/A=1.00"


def test_summarize_lines_in_order(tmp_path, capsys):
    out = summarize(tmp_path, _f8_recs(b=1100), [], capsys)
    assert [x.split()[0] for x in out] == ["F1", "F2", "F4", "F8", "F8-video-effect"]
    assert out[3] == "F8 PASS p50 B/A=1.10 p90 B/A=1.10"
    assert out[4] == "F8-video-effect PASS p50 B/C=1.10 p90 B/C=1.10"


def test_summarize_f4_rounds(tmp_path, capsys):
    def burst(statuses, extra=None):
        recs, lines = [], []
        for i, st in enumerate(statuses):
            tag = "b%d" % i
            if st == "ok":
                recs.append(rec(mode="burst", tag=tag, invite="abcd"[i]))
                lines.append(sline(tag, "ok", ready=7000))
            else:
                recs.append(rec(mode="burst", tag=tag, invite="abcd"[i], video_flag=False, video_final="off",
                                ms_video_ready=None, underrun_free=None))
                lines.append(sline(tag, st, first="-", ready="-", ufree="-"))
        if extra:
            extra(recs, lines)
        return recs, lines

    r, l = burst(["ok", "ok", "ok", "no_voice"])
    l.append(sline("unknown1", "ok"))
    assert line_of(summarize(tmp_path, r, l, capsys), "F4").startswith("F4 PASS")
    r, l = burst(["ok", "ok", "ok", "ok"])
    assert line_of(summarize(tmp_path, r, l, capsys), "F4").startswith("F4 FAIL")
    r, l = burst(["ok", "ok", "ok", "busy"])
    r[3]["max_status"] = 502
    assert line_of(summarize(tmp_path, r, l, capsys), "F4").startswith("F4 FAIL")
    # an ok job over 7000 ms to ready fails
    r, l = burst(["ok", "ok", "ok", "busy"])
    l[0] = sline("b0", "ok", ready=7001)
    assert line_of(summarize(tmp_path, r, l, capsys), "F4").startswith("F4 FAIL")
    # an ok job with underrun_free=0 fails
    r, l = burst(["ok", "ok", "ok", "busy"])
    l[1] = sline("b1", "ok", ready=5000, ufree="0")
    assert line_of(summarize(tmp_path, r, l, capsys), "F4").startswith("F4 FAIL")
    # a non-ok job whose server status is not no_voice/busy fails
    r, l = burst(["ok", "ok", "ok", "busy"])
    l[3] = sline("b3", "error", first="-", ready="-", ufree="-")
    assert line_of(summarize(tmp_path, r, l, capsys), "F4").startswith("F4 FAIL")

    # a failed answer POST (null tag, 429) must not count as an implicit busy
    r, l = burst(["ok", "ok", "ok", "busy"])
    r[3].update(tag=None, max_status=429)
    assert line_of(summarize(tmp_path, r, l, capsys), "F4").startswith("F4 FAIL")
    r, l = burst(["ok", "ok", "ok", "busy"])
    r[3].update(video_flag=False, tag="nolog")
    assert line_of(summarize(tmp_path, r, l, capsys), "F4").startswith("F4 PASS")
