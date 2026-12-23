import hashlib, io, itertools, logging, struct, threading, time
from types import SimpleNamespace
import pytest, requests
from ask_service import video as V
from ask_service.config import Settings
from ask_service.invites import Invite
from ask_service.logdb import LogDB
from ask_service.voice import PcmView, VoiceService
from ask_service.video import VideoClient, VideoError, VideoService, build_video
from conftest import FakeGemma
from test_voice import FakeSpeech, GOOD, SL, Sess, framed

KEY = "SENTINEL_VIDEO_KEY_00000000000000000000"
MIME = 'video/mp4; codecs="avc1.4D401F, mp4a.40.2"'
ANA, BO = Invite("A" * 20, "Ana", "tester"), Invite("B" * 20, "Bo", "tester")
OWN = Invite("O" * 20, "Owner", "owner")
ROW, SID = "row-id-0001", "0123456789abcdef0123456789abcdef"


class Clock:
    def __init__(self): self.t = 1000.0
    def __call__(self): return self.t


class MemLog:
    def __init__(self): self.calls, self.fail = [], False
    def update_video(self, row_id, **f):
        if self.fail: raise RuntimeError("db down")
        self.calls.append((row_id, f)); return True
    def statuses(self, row_id=None): return [f["video_status"] for r, f in self.calls if "video_status" in f and row_id in (None, r)]


class FakeFrames:
    def __init__(self, items, abort_exc=None):
        self.it, self.aborts, self.closes, self.abort_exc = iter(items), 0, 0, abort_exc
    def __iter__(self): return self
    def __next__(self): return next(self.it)
    def abort(self):
        self.aborts += 1
        if self.abort_exc: raise self.abort_exc
    def close(self): self.closes += 1


def pv(audio_ms=20000, done=True, body_words=None, ready_at=None, samples=0, created=1000.0):
    return PcmView(b"", 24000, samples, done, audio_ms, body_words, ready_at, created)


class FakeVoice:
    def __init__(self): self.views, self.calls, self.avail, self.listener, self.svc = {}, [], True, None, None
    def available_for(self, invite): return self.avail
    def view(self, sid, start=0):
        self.calls.append((sid, start, self.svc._lock.locked()))
        v = self.views.get(sid)
        return v(start) if callable(v) else v


class FakeClient:
    def __init__(self): self.ok, self.script, self.streams, self.idle_calls, self.idle_r = True, None, [], 0, [None]
    def healthy(self): return self.ok
    def stream(self, sid):
        self.streams.append(sid)
        r = self.script(sid) if self.script else (MIME, FakeFrames([b"init"]))
        if isinstance(r, Exception): raise r
        return r
    def idle(self):
        self.idle_calls += 1
        return self.idle_r.pop(0) if len(self.idle_r) > 1 else self.idle_r[0]


def mk(mode="1"):
    clk, vo, cl, lg, pend = Clock(), FakeVoice(), FakeClient(), MemLog(), []
    s = VideoService(mode, cl, vo, lg, KEY, clock=clk, schedule=pend.append); vo.svc = s
    return s, clk, vo, cl, lg, pend


def gen(clk, items, gap=0.0, exc=None, hook=None):
    """Yield items; the clock advances by `gap` (a number or a per-frame list) before every frame after the first."""
    def g():
        for i, it in enumerate(items):
            if hook: hook(i)
            if i: clk.t += gap[i - 1] if isinstance(gap, list) else gap
            yield it
        if hook: hook(len(items))
        if exc: raise exc
    return g()


def start(s, sid=SID, row=ROW, inv=ANA, created=990.0):
    assert s.plan(inv, row, sid)
    s.render_started(sid, created)
    return s._jobs[sid]


def run(s, cl, pend, items, sid=SID, row=ROW, inv=ANA, gap=0.0, exc=None, hook=None, created=990.0):
    cl.script = lambda _sid: (MIME, FakeFrames(gen(s.clock, items, gap, exc, hook)))
    job = start(s, sid, row, inv, created)
    pend.pop(0)()
    return job


def frag(i=0, n=10): return bytes([i % 250]) * n


# ---- eligibility and planning ----

def expected(mode, role, req, vs, healthy):
    if not (mode == "1" or (mode == "owner" and role == "owner")): return "off_setting"
    if not req: return "not_requested"
    if vs is not None: return "no_voice"
    return None if healthy else "unhealthy"

@pytest.mark.parametrize("mode,role,req,vs,healthy", list(itertools.product(("0", "owner", "1"), ("tester", "owner"), (False, True), (None, "busy"), (False, True))))
def test_eligibility_matrix(mode, role, req, vs, healthy):
    s, _, vo, cl, _, _ = mk(mode); cl.ok = healthy; inv = Invite("Z" * 20, "Zed", role)
    assert s.decide(inv, req, vs) == expected(mode, role, req, vs, healthy)
    en = mode == "1" or (mode == "owner" and role == "owner")
    assert s.enabled_for(inv) is en and s.available_for(inv) is (en and healthy)
    vo.avail = False; assert s.available_for(inv) is False

def test_decide_busy_when_store_full_without_final_job():
    s, *_ = mk()
    for i in range(V.STORE_MAX): assert s.plan(Invite("Z" * 20, f"n{i}", "tester"), f"r{i}", f"s{i}")
    assert s.decide(ANA, True, None) == "busy"
    s._jobs["s3"].state = "final"; assert s.decide(ANA, True, None) is None

def test_plan_supersedes_same_invite_only():
    s, clk, vo, cl, lg, pend = mk()
    assert s.plan(ANA, "r1", "s1") and s.plan(BO, "rb", "sb")
    fr = FakeFrames([]); s._jobs["s1"].frames = fr; s._jobs["s1"].state = "streaming"
    assert s.plan(ANA, "r2", "s2")
    assert (s._jobs["s1"].state, s._jobs["s1"].status, fr.aborts, fr.closes) == ("final", "superseded", 1, 0)
    assert s._jobs["sb"].state == "planned" and s._jobs["s2"].state == "planned"
    assert lg.statuses("r1") == ["superseded"] and lg.statuses("rb") == []
    assert s.plan(ANA, "r3", "s3") and lg.statuses("r2") == ["superseded"] and lg.statuses("r1") == ["superseded"]

def test_plan_full_store_evicts_final_or_refuses():
    s, *_ = mk()
    for i in range(V.STORE_MAX): assert s.plan(Invite("Z" * 20, f"n{i}", "tester"), f"r{i}", f"s{i}")
    assert s.plan(ANA, "rx", "sx") is False and "sx" not in s._jobs
    s._jobs["s2"].state = "final"; assert s.plan(ANA, "rx", "sx") is True and "s2" not in s._jobs and len(s._jobs) == V.STORE_MAX

def test_store_ttl_purges_old_jobs():
    s, clk, *_ = mk(); s.plan(ANA, "r1", "s1"); clk.t += V.STORE_TTL + 1
    assert s.status("s1", "Ana") is None


# ---- start rule ----

def ready_trace(gap, n, L=20000, done=True, body_words=None):
    """trace[i] is job.ready when frame i is requested, i.e. after i - 1 media fragments (trace[0], trace[1]: none)."""
    s, clk, vo, cl, lg, pend = mk(); vo.views[SID] = pv(audio_ms=L, done=done, body_words=body_words); trace = []
    cl.script = lambda _sid: (MIME, FakeFrames(gen(clk, [b"init"] + [frag(i) for i in range(n)], gap, hook=lambda i: trace.append(job.ready))))
    job = start(s); pend.pop(0)()
    return job, trace

def test_start_rule_fake_clock():
    job, trace = ready_trace(1.25, 7)                       # s = 0.8, L = 20 s: need ceil(4000) + 1000 = 5000 ms
    assert trace[5] is False and trace[6] is True and job.status == "ok"
    ready_at = job.ready_at; assert ready_at == 1000.0 + 1.25 * 5
    job, trace = ready_trace(0.5, 4)                        # s = 2: floor of 3000 ms
    assert trace[3] is False and trace[4] is True
    job, trace = ready_trace(0.0, 4)                        # same timestamps: s = 1.0, no ZeroDivisionError, floor 3000 ms
    assert trace[3] is False and trace[4] is True and job.status == "ok"
    job, trace = ready_trace(1.25, 4)                       # 4 media fragments: not ready until the stream ends with media
    assert trace[-1] is False and job.ready is True and job.status == "ok"

def test_start_rule_exact_counts():
    s, clk, vo, cl, lg, pend = mk(); job = start(s)
    for n in range(2, 7):
        job.chunks = [b"init"] + [frag()] * n; job.frag_at = [1000.0 + 1.25 * i for i in range(n)]
        job.ready = False; s._eval_ready_locked(job, pv(20000, True))
        assert job.ready is (n >= 5), n

def test_speed_non_positive_span_is_one():
    s, *_ = mk(); job = start(s)
    for ats, want in [([1000.0, 1000.0], 1.0), ([1000.0, 999.0], 1.0), ([1000.0], 1.0), ([], 1.0), ([1000.0, 1001.0, 1002.0], 1.0), ([1000.0, 1002.0, 1004.0], 0.5)]:
        job.frag_at = ats; assert s._speed(job) == want

def test_start_rule_body_words_before_done_and_floor():
    s, *_ = mk(); job = start(s)
    job.chunks = [b"i"] + [frag()] * 3; job.frag_at = [1000.0, 1002.0, 1004.0]       # s = 0.5, media 3000 ms
    s._eval_ready_locked(job, pv(audio_ms=100, done=False, body_words=10))          # L = 4200: ceil(2100) + 1000 = 3100 > 3000
    assert job.ready is False
    s._eval_ready_locked(job, pv(audio_ms=100, done=True, body_words=10)); assert job.ready is True   # L = 100 once done: floor 3000
    job2 = start(s, "s2", "r2", BO); job2.chunks = [b"i", frag()]; job2.frag_at = [1000.0]
    s._eval_ready_locked(job2, pv(100, True)); assert job2.ready is False             # 1000 ms < 3000 floor
    s._eval_ready_locked(job2, None); assert job2.ready is False                       # no view: L = 0, still the floor

def test_start_min_ms_is_3000_and_floors_the_start_rule():
    assert V.START_MIN_MS == 3000
    s, *_ = mk(); job = start(s)
    job.frag_at = [1000.0, 1000.5, 1001.0]; assert s._speed(job) == 2.0         # s >= 1: computed term ceil(100 * -1) + 1000 = 900 < 3000
    job.chunks = [b"i"] + [frag()] * 2; job.ready = False; s._eval_ready_locked(job, pv(100, True)); assert job.ready is False     # 2000 ms held
    job.chunks = [b"i"] + [frag()] * 3; job.frag_at = [1000.0, 1000.5, 1001.0, 1001.5]; s._eval_ready_locked(job, pv(100, True)); assert job.ready is True   # exactly 3000 ms


# ---- reader outcomes ----

def test_read_ok_path_and_view_offsets_never_zero_after_first():
    s, clk, vo, cl, lg, pend = mk(); vo.views[SID] = lambda start: pv(audio_ms=20000, done=True, samples=start + 24000)
    job = run(s, cl, pend, [b"init"] + [frag(i) for i in range(3)], gap=1.0)
    assert [c[1] for c in vo.calls] == [0, 24000, 48000] and not any(c[2] for c in vo.calls)   # one view per media fragment, no lock held
    assert (job.status, job.state, job.ready, job.chunks[0]) == ("ok", "final", True, b"init")
    assert job.mime == MIME and s._active == 0 and len(job.frag_at) == 3
    assert lg.calls == [(ROW, {"video_status": "ok", "ms_first_frame": 11000, "video_chunks": 3})]

def test_partial_render_failed_and_busy():
    s, clk, vo, cl, lg, pend = mk(); vo.views[SID] = pv()
    job = run(s, cl, pend, [b"init", frag(), frag()], gap=1.0, exc=VideoError("stream"))
    assert (job.status, len(job.chunks)) == ("partial", 3)
    s, clk, vo, cl, lg, pend = mk(); vo.views[SID] = pv()
    job = run(s, cl, pend, [], exc=VideoError("truncated"))                         # fails before any frame
    assert (job.status, job.chunks) == ("render_failed", [])
    job = run(s, cl, pend, [b"init"], exc=VideoError("stream"), sid="s2", row="r2", inv=BO)   # init only is not media
    assert job.status == "render_failed" and len(job.chunks) == 1
    for i, (exc, want) in enumerate([(VideoError("busy"), "busy"), (VideoError("request"), "render_failed"),
                                     (VideoError("bad_response"), "render_failed"), (RuntimeError("x"), "render_failed")]):
        sid = f"e{i}"; cl.script = lambda _sid, e=exc: e
        job = start(s, sid, f"re{i}", Invite("E" * 20, f"E{i}", "tester")); pend.pop(0)()
        assert (job.status, s._active) == (want, 0)
    job = run(s, cl, pend, [b"init"], sid="s9", row="r9", inv=Invite("F" * 20, "F", "tester"))   # ends with an end marker but no media
    assert job.status == "render_failed"
    job = run(s, cl, pend, [b"init"], exc=RuntimeError("boom"), sid="s8", row="r8", inv=Invite("G" * 20, "G", "tester"))
    assert job.status == "render_failed" and s._active == 0

def test_size_cap_partial():
    s, clk, vo, cl, lg, pend = mk(); vo.views[SID] = pv()
    big = b"x" * V.MAX_FRAME
    job = run(s, cl, pend, [b"init"] + [big] * 5, gap=0.1)
    assert job.status == "partial" and len(job.chunks) == 4 and job.size == 4 + 3 * V.MAX_FRAME <= V.MAX_JOB_BYTES
    assert lg.calls[-1][1]["video_chunks"] == 3

def test_final_status_never_overwritten():
    s, clk, vo, cl, lg, pend = mk(); vo.views[SID] = pv()
    job = run(s, cl, pend, [b"init", frag(), frag()], gap=1.0, exc=VideoError("stream"))
    assert job.status == "partial"; clk.t += 100; s.sweep()
    assert job.status == "partial" and lg.statuses() == ["partial"]
    s2, clk2, vo2, cl2, lg2, pend2 = mk(); vo2.views[SID] = pv()
    def hook(i):
        if i == 4: assert s2.plan(ANA, "r-new", "s-new")                   # supersedes after the last fragment
    job = run(s2, cl2, pend2, [b"init", frag(), frag(), frag()], gap=1.0, hook=hook)   # then the end marker arrives late
    assert job.status == "superseded" and lg2.statuses(ROW) == ["superseded"] and len(job.chunks) == 4

def test_reader_exits_when_job_already_final():
    s, clk, vo, cl, lg, pend = mk(); job = start(s)
    s.plan(ANA, "r2", "s2"); assert job.status == "superseded"
    pend.pop(0)(); assert cl.streams == [] and s._active == 0                 # final before the reader ran: never opens a stream
    fr = FakeFrames([b"init"]); s2, _, _, cl2, _, pend2 = mk(); job2 = start(s2)
    def late(_sid): s2.plan(ANA, "r3", "s3"); return (MIME, fr)               # superseded while the request was in flight
    cl2.script = late; pend2.pop(0)()
    assert fr.closes == 1 and job2.status == "superseded"

def test_read_unexpected_exception_leaves_active_zero():
    s, clk, vo, cl, lg, pend = mk(); vo.views[SID] = pv(); lg.fail = True
    job = run(s, cl, pend, [b"init", frag(), frag()], gap=1.0)
    assert job.status == "ok" and s._active == 0                              # log-write failure is swallowed

def test_finalize_swallows_close_errors(caplog):
    s, clk, vo, cl, lg, pend = mk(); job = start(s)
    job.frames = FakeFrames([], abort_exc=RuntimeError("boom"))
    with caplog.at_level(logging.WARNING, logger="ask_service"): s.plan(ANA, "r2", "s2")
    assert job.status == "superseded" and lg.statuses(ROW) == ["superseded"] and job.frames.aborts == 1

def test_log_write_failure_warns(caplog):
    s, clk, vo, cl, lg, pend = mk(); job = start(s); lg.fail = True
    with caplog.at_level(logging.WARNING, logger="ask_service"): s.voice_final(SID, False)
    assert job.status == "no_voice" and "video log write failed: RuntimeError" in caplog.text and "db down" not in caplog.text

def test_ms_first_frame_from_speech_created():
    s, clk, vo, cl, lg, pend = mk(); vo.views[SID] = pv()
    job = run(s, cl, pend, [b"init", frag()], gap=1.0, created=990.5)
    assert job.first_at == 1001.0 and lg.calls == [(ROW, {"video_status": "ok", "ms_first_frame": 10500, "video_chunks": 1})]
    s.plan(BO, "rb", "sb"); s.voice_final("sb", False)
    assert lg.calls[-1] == ("rb", {"video_status": "no_voice", "ms_first_frame": None, "video_chunks": 0})


# ---- listener and executor behaviour ----

def test_render_started_defers_and_never_calls_voice():
    s, clk, vo, cl, lg, pend = mk(); s.plan(ANA, ROW, SID); s.render_started(SID, 990.0)
    job = s._jobs[SID]
    assert (job.state, job.started_at, job.speech_created, len(pend), cl.streams, vo.calls, s._active) == ("streaming", 1000.0, 990.0, 1, [], [], 1)
    s.render_started("unknown", 1.0); s.render_started(SID, 2.0); assert len(pend) == 1 and job.speech_created == 990.0

def test_reader_threads_capped_busy():
    s, clk, vo, cl, lg, pend = mk(); vo.views[SID] = pv()
    invs = [Invite("Z" * 20, f"n{i}", "tester") for i in range(6)]
    for i in range(4): s.plan(invs[i], f"r{i}", f"s{i}"); s.render_started(f"s{i}", 990.0)
    assert len(pend) == 4 and s._active == 4
    s.plan(invs[4], "r4", "s4"); s.render_started("s4", 990.0)
    assert (s._jobs["s4"].status, len(pend), s._active, lg.statuses("r4")) == ("busy", 4, 4, ["busy"])
    pend.pop(0)(); assert s._active == 3                                          # one reader ran to completion
    s.plan(invs[5], "r5", "s5"); s.render_started("s5", 990.0)
    assert s._jobs["s5"].status is None and len(pend) == 4 and s._active == 4

def test_schedule_failure_ends_render_failed_and_frees_slot():
    s, clk, vo, cl, lg, pend = mk()
    def bad(fn): raise RuntimeError("pool down")
    s.schedule = bad; job = start(s)
    assert (job.status, s._active, lg.statuses()) == ("render_failed", 0, ["render_failed"])

def test_no_voice_when_speech_ends_without_audio():
    s, clk, vo, cl, lg, pend = mk()
    s.plan(ANA, "r1", "s1"); s.voice_final("s1", False)
    assert s._jobs["s1"].status == "no_voice" and lg.statuses("r1") == ["no_voice"]
    start(s, "s2", "r2", BO); s.voice_final("s2", False); assert s._jobs["s2"].status == "no_voice"
    start(s, "s3", "r3", Invite("C" * 20, "Cy", "tester")); s.voice_final("s3", True); assert s._jobs["s3"].status is None
    j = start(s, "s4", "r4", Invite("D" * 20, "Di", "tester")); j.chunks = [b"i", frag()]
    s.voice_final("s4", False); assert j.status is None                      # holds a media fragment
    s.voice_final("nope", False)

def test_slow_start_and_timeout_by_sweep():
    s, clk, vo, cl, lg, pend = mk(); job = start(s); fr = FakeFrames([]); job.frames = fr
    s.sweep(); assert job.status is None                                      # no ready_at yet
    vo.views[SID] = pv(ready_at=1000.0); clk.t = 1004.9; s.sweep(); assert job.status is None
    clk.t = 1005.0; s.sweep()
    assert (job.status, fr.aborts, fr.closes, lg.statuses()) == ("slow_start", 1, 0, ["slow_start"])
    assert vo.calls and not any(c[2] for c in vo.calls)                       # views fetched outside the video lock
    s2, clk2, vo2, cl2, lg2, pend2 = mk(); j2 = start(s2); j2.chunks = [b"init", frag()]; j2.frag_at = [1001.0]
    vo2.views[SID] = pv(ready_at=900.0); clk2.t = 1200.0; s2.sweep()          # has media: not slow_start, but past 90 s: timeout
    assert (j2.status, len(j2.chunks)) == ("timeout", 2) and s2.status(SID, "Ana")["state"] == "ready"
    s3, clk3, *_ = mk(); s3.plan(ANA, "r", "x"); j3 = s3._jobs["x"]            # planned job
    clk3.t = 1089.9; s3.sweep(); assert j3.status is None
    clk3.t = 1090.0; s3.sweep(); assert j3.status == "timeout"

def test_pcm_only_for_streaming_jobs():
    s, clk, vo, cl, lg, pend = mk(); vo.views[SID] = pv(samples=5)
    assert s.pcm(SID, 0) is None and s.pcm("nope", 0) is None
    s.plan(ANA, ROW, SID); assert s.pcm(SID, 0) is None                       # planned
    s.render_started(SID, 990.0); assert s.pcm(SID, 3) == pv(samples=5) and vo.calls == [(SID, 3, False)]
    s.voice_final(SID, False); assert s.pcm(SID, 0) is None                   # final


# ---- API for routes ----

def test_status_chunks_bounds_and_first_wins():
    s, clk, vo, cl, lg, pend = mk(); job = start(s)
    assert s.status(SID, "Ana") == {"state": "pending", "chunks": 0, "chunk_ms": 1000, "mime": None, "done": False}
    job.chunks, job.mime = [b"i", b"a", b"b"], MIME
    assert s.status(SID, "Ana", played=1)["state"] == "pending"
    s.status(SID, "Ana", played=2); s.status(SID, "Ana", played=0); s.status(SID, "Ana", played=3)
    s.status(SID, "Ana", fb="wait"); s.status(SID, "Ana", fb="media_error"); s.status(SID, "Ana", fb="junk")
    assert [f for r, f in lg.calls] == [{"video_played": 1}, {"video_fallback": "wait"}]
    assert s.status(SID, "Bo") is None and s.status("nope", "Ana") is None
    job.ready = True; assert s.status(SID, "Ana") == {"state": "ready", "chunks": 3, "chunk_ms": 1000, "mime": MIME, "done": False}
    s.voice_final(SID, False)  # holds media: untouched
    s._finalize_locked(job, "ok"); assert s.status(SID, "Ana")["done"] is True
    assert s.chunks(SID, "Ana", 0, 3) == b"iab" and s.chunks(SID, "Ana", 1, 2) == b"a" and s.chunks(SID, "Ana", 2, 3) == b"b"
    for k, n in [(3, 3), (0, 4), (-1, 2), (2, 1), (1, 1)]: assert s.chunks(SID, "Ana", k, n) is None
    assert s.chunks(SID, "Bo", 0, 1) is None and s.chunks("nope", "Ana", 0, 1) is None
    j2 = start(s, "s2", "r2", BO); s._finalize_locked(j2, "no_voice"); assert s.status("s2", "Bo")["state"] == "off"
    j3 = start(s, "s3", "r3", OWN); j3.chunks = [b"i", b"a"]; s._finalize_locked(j3, "partial")
    assert s.status("s3", "Owner")["state"] == "ready"

def test_log_line_has_no_ids(caplog):
    s, clk, vo, cl, lg, pend = mk(); vo.views[SID] = pv(audio_ms=20000, done=True)
    with caplog.at_level(logging.INFO, logger="ask_service"):
        run(s, cl, pend, [b"init"] + [frag(i) for i in range(6)], gap=1.25)
    line = [r.getMessage() for r in caplog.records if r.getMessage().startswith("video job ")]
    tag = hashlib.sha256(ROW.encode()).hexdigest()[:8]
    assert line == [f"video job tag={tag} status=ok chunks=6 first_ms=11250 start_to_ready_ms=6250 speed=0.80 underrun_free=1"]
    assert SID not in caplog.text and ROW not in caplog.text and KEY not in caplog.text

def test_log_line_dashes_and_underrun(caplog):
    s, clk, vo, cl, lg, pend = mk(); vo.views[SID] = pv(audio_ms=1000, done=True)
    with caplog.at_level(logging.INFO, logger="ask_service"):
        run(s, cl, pend, [b"init"] + [frag(i) for i in range(4)], gap=[0.5, 0.5, 0.5, 3.0])     # ready at 1001.5; k=3 at 1004.5 is late
        s.plan(BO, "rb", "sb"); s.voice_final("sb", False)
        run(s, cl, pend, [b"init", frag()], gap=1.0, sid="s3", row="r3", inv=Invite("C" * 20, "Cy", "tester"))
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("video job ")]
    tag = lambda r: hashlib.sha256(r.encode()).hexdigest()[:8]
    assert lines[0] == f"video job tag={tag(ROW)} status=ok chunks=4 first_ms=10500 start_to_ready_ms=1500 speed=0.75 underrun_free=0"
    assert lines[1] == f"video job tag={tag('rb')} status=no_voice chunks=0 first_ms=- start_to_ready_ms=- speed=- underrun_free=-"
    assert lines[2] == f"video job tag={tag('r3')} status=ok chunks=1 first_ms=15500 start_to_ready_ms=1000 speed=- underrun_free=1"


# ---- idle loop ----

def test_idle_cache_and_retry_interval():
    s, clk, vo, cl, lg, pend = mk("owner"); cl.idle_r = [None, b"MP4DATA"]
    assert s.idle_for(ANA) is None and cl.idle_calls == 0                     # not enabled for a tester
    assert s.idle_for(OWN) is None and cl.idle_calls == 1
    clk.t += 29.9; assert s.idle_for(OWN) is None and cl.idle_calls == 1
    clk.t += 0.1; assert s.idle_for(OWN) == b"MP4DATA" and cl.idle_calls == 2
    clk.t += 1000; assert s.idle_for(OWN) == b"MP4DATA" and cl.idle_calls == 2 and s.idle_for(ANA) is None


# ---- spoken intros ----

def test_load_intros_consecutive_from_one(tmp_path, caplog):
    assert V.load_intros(tmp_path / "none") == []
    for name, data in [("1.mp4", b"one"), ("2.mp4", b"two"), ("4.mp4", b"four"), ("notes.txt", b"x")]: (tmp_path / name).write_bytes(data)
    assert V.load_intros(tmp_path) == [b"one", b"two"]                        # 3 is missing: 4 is not reached
    (tmp_path / "3.mp4").write_bytes(b"x" * V.IDLE_MAX); assert len(V.load_intros(tmp_path)) == 4
    with caplog.at_level(logging.WARNING, logger="ask_service"):
        (tmp_path / "3.mp4").write_bytes(b"x" * (V.IDLE_MAX + 1)); assert V.load_intros(tmp_path) == [b"one", b"two"]
        (tmp_path / "2.mp4").write_bytes(b""); assert V.load_intros(tmp_path) == [b"one"]
        (tmp_path / "1.mp4").unlink(); (tmp_path / "1.mp4").mkdir(); assert V.load_intros(tmp_path) == []
    assert [r.getMessage() for r in caplog.records] == ["intro clip 3.mp4 is empty or over 1048576 bytes",
        "intro clip 2.mp4 is empty or over 1048576 bytes", "intro clip 1.mp4 unreadable: IsADirectoryError"]

def test_intros_follow_enabled_for():
    s, _, vo, cl, _, _ = mk("owner"); assert s.intro_count(OWN) == 0 and s.intro_for(OWN, 1) is None
    s.intros = [b"one", b"two"]; cl.ok = vo.avail = False                     # health does not matter
    assert (s.intro_count(OWN), s.intro_count(ANA)) == (2, 0)
    assert [s.intro_for(OWN, n) for n in (0, 1, 2, 3, -1)] == [None, b"one", b"two", None, None]
    assert s.intro_for(ANA, 1) is None


# ---- worker client ----

def vresp(body=b"", status=200, ctype="application/octet-stream", fmt="fmp4_framed", mime=MIME):
    closed = []; h = {"Content-Type": ctype}
    if fmt is not None: h["X-Video-Format"] = fmt
    if mime is not None: h["X-Video-Mime"] = mime
    return SimpleNamespace(status_code=status, headers=h, raw=io.BytesIO(body), content=body, close=lambda: closed.append(1), closed=closed)

class Seq(Sess):
    def __init__(self, rs): super().__init__(); self.rs = list(rs)
    def post(self, url, **kw):
        self.posts.append((url, kw)); r = self.rs.pop(0)
        if isinstance(r, Exception): raise r
        return r

def vclient(tmp_path, sess, slept=None, spawned=None):
    return VideoClient("https://video.test:8460", KEY, tmp_path / "cert.pem", session=sess, clock=Clock(),
                       spawn=(spawned.append if spawned is not None else (lambda f: f())), sleep=(slept.append if slept is not None else (lambda s: None)))

def test_client_stream_retry_and_framing(tmp_path):
    busy, ok, slept = vresp(b'{"error":"busy"}', 503, "application/json", fmt=None, mime=None), vresp(framed(b"init", b"abc", b"x" * 7)), []
    s = Seq([busy, ok]); mime, frames = vclient(tmp_path, s, slept).stream(SID)
    assert mime == MIME and list(frames) == [b"init", b"abc", b"x" * 7] and frames.complete is True
    assert (slept, busy.closed, ok.closed, len(s.posts)) == ([0.3], [1], [1], 2)
    for url, kw in s.posts:
        assert url == "https://video.test:8460/v1/stream"
        assert kw == {"json": {"speech_id": SID, "identity": "reuben"}, "headers": {"X-Video-Key": KEY},
                      "timeout": (2, 10), "verify": str(tmp_path / "cert.pem"), "stream": True, "allow_redirects": False}
    assert V.STREAM_TIMEOUT == (2, 10)

def test_client_frame_errors_are_video_errors(tmp_path):
    for body, why in [(framed(b"init", end=False), "truncated"), (struct.pack("<I", 2 * 1024 * 1024 + 1) + b"x", "bad_frame")]:
        _, frames = vclient(tmp_path, Seq([vresp(body)])).stream(SID); got = []
        with pytest.raises(VideoError) as e:
            for f in frames: got.append(f)
        assert str(e.value) == why
    r = vresp(framed(b"x" * (2 * 1024 * 1024))); _, frames = vclient(tmp_path, Seq([r])).stream(SID); assert len(list(frames)[0]) == 2 * 1024 * 1024

def test_client_stream_failures(tmp_path):
    b = lambda: vresp(b"", 503, "application/json")
    s = Seq([b(), b()]);
    with pytest.raises(VideoError) as e: vclient(tmp_path, s).stream(SID)
    assert str(e.value) == "busy" and len(s.posts) == 2
    for r in [vresp(status=500), vresp(ctype="text/html"), vresp(fmt=None), vresp(fmt="other"), vresp(status=404, ctype="application/json")]:
        with pytest.raises(VideoError) as e: vclient(tmp_path, Seq([r])).stream(SID)
        assert str(e.value) == "bad_response" and r.closed == [1]
    for exc in [requests.ReadTimeout("slow"), requests.ConnectionError("no"), OSError("cert " + KEY + " " + SID)]:
        with pytest.raises(VideoError) as e: vclient(tmp_path, Seq([exc])).stream(SID)
        assert str(e.value) == "request" and KEY not in str(e.value) and SID not in str(e.value)

class IdleResp:
    def __init__(self, body=b"", status=200):
        self.status_code, self.headers, self.reads, self.closed = status, {}, [], []
        self.raw = SimpleNamespace(read=lambda n: (self.reads.append(n), body[:n])[1])
    def close(self): self.closed.append(1)

def test_client_health_and_idle(tmp_path):
    ok = IdleResp(b"MP4")
    g = Sess(get=ok); c = vclient(tmp_path, g)
    g.get_r = SimpleNamespace(status_code=200, content=b"ok", headers={})
    assert c.refresh() is True and g.gets[0] == ("https://video.test:8460/healthz", {"timeout": 2, "verify": str(tmp_path / "cert.pem")})
    g.get_r = ok; assert c.idle() == b"MP4" and ok.closed == [1]
    url, kw = g.gets[1]; assert url == "https://video.test:8460/v1/idle?identity=reuben" and kw["headers"] == {"X-Video-Key": KEY}
    assert kw["verify"] == str(tmp_path / "cert.pem") and kw["stream"] is True and kw["timeout"] == (2, 10) and kw["allow_redirects"] is False
    big = IdleResp(b"x" * (V.IDLE_MAX + 50))                                  # bounded read: never more than IDLE_MAX + 1 bytes
    assert vclient(tmp_path, Sess(get=big)).idle() is None and big.reads == [V.IDLE_MAX + 1] and big.closed == [1]
    for r in [IdleResp(b"x", 404), requests.ConnectionError("no"), OSError("x")]:
        assert vclient(tmp_path, Sess(get=r)).idle() is None
    exact = IdleResp(b"x" * V.IDLE_MAX); assert vclient(tmp_path, Sess(get=exact)).idle() == b"x" * V.IDLE_MAX

class RedirectAdapter(requests.adapters.BaseAdapter):
    def __init__(self): super().__init__(); self.sent = []
    def send(self, request, **kw):
        self.sent.append((request.method, request.url))
        r = requests.Response(); r.status_code = 307; r.reason = "Temporary Redirect"
        r.headers["Location"] = "http://elsewhere.test/steal"; r.url = request.url; r.request = request; r.raw = io.BytesIO(b"")
        return r
    def close(self): pass

def test_client_never_follows_redirects(tmp_path):
    ad = RedirectAdapter(); sess = requests.Session(); sess.mount("https://", ad); sess.mount("http://", ad)
    c = vclient(tmp_path, sess)
    with pytest.raises(VideoError) as e: c.stream(SID)
    assert str(e.value) == "bad_response"
    assert c.idle() is None
    assert ad.sent == [("POST", "https://video.test:8460/v1/stream"), ("GET", "https://video.test:8460/v1/idle?identity=reuben")]


def test_abort_does_not_wait_for_blocked_socket_read():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from ask_service.voice import _Frames
    release, first = threading.Event(), threading.Event()
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def log_message(self, *a): pass
        def do_POST(self):
            self.send_response(200); self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Transfer-Encoding", "chunked"); self.end_headers()
            body = struct.pack("<I", 3) + b"abc"
            self.wfile.write(b"%x\r\n" % len(body) + body + b"\r\n"); self.wfile.flush()
            release.wait(10)                                                   # stall mid-body
    srv = ThreadingHTTPServer(("localhost", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        resp = requests.post(f"http://localhost:{srv.server_address[1]}/", stream=True, timeout=(2, 10))
        fr = _Frames(resp, max_frame=1 << 20, even=False, error=VideoError); out = []
        def reader():
            try:
                for f in fr:
                    out.append(f); first.set()
            except Exception as exc: out.append(exc)
        t = threading.Thread(target=reader, daemon=True); t.start()
        assert first.wait(5)
        done = threading.Event(); took = []
        def do_abort():
            t0 = time.monotonic(); fr.abort(); took.append(time.monotonic() - t0); done.set()
        a = threading.Thread(target=do_abort, daemon=True)
        a.start(); assert done.wait(2)                                         # returns while the reader is blocked in read
        a.join(2); t.join(5)
        assert took[0] < 0.5 and not t.is_alive()
        assert out[0] == b"abc" and isinstance(out[1], VideoError) and len(out) == 2
    finally:
        release.set(); srv.shutdown(); srv.server_close()


# ---- build_video ----

def test_build_video_refusals(tmp_path, caplog):
    d = tmp_path / "d"; (d / "video").mkdir(parents=True)
    base = dict(data_dir=d, gemma_url="u", gemma_model="m", widget_version="1", second_image=True, stt="off")
    vo, db = FakeVoice(), LogDB(tmp_path / "l.db")
    with caplog.at_level(logging.ERROR, logger="ask_service"):
        assert build_video(Settings(**base), vo, db) is None and caplog.text == ""
        good = Settings(**base, video="1", video_url="https://video.test:8460")
        assert build_video(good, None, db) is None
        assert build_video(Settings(**base, video="1", video_url="http://video.test:8460"), vo, db) is None
        assert build_video(Settings(**base, video="1", video_url=""), vo, db) is None
        assert build_video(good, vo, db) is None
        (d / "video.key").write_text("tiny-key"); assert build_video(good, vo, db) is None
        (d / "video.key").write_text(KEY); assert build_video(good, vo, db) is None
    msgs = [r.getMessage() for r in caplog.records]
    assert msgs == ["video disabled: voice is off", "video disabled: video_url must start with https://",
                    "video disabled: video_url must start with https://", "video disabled: key file video.key is missing",
                    "video disabled: key file video.key is too short", "video disabled: cert file cert.pem is missing"]
    assert "tiny-key" not in caplog.text and KEY not in caplog.text and vo.listener is None
    (d / "video" / "cert.pem").write_text("CERT")
    svc = build_video(good, vo, db)
    assert isinstance(svc, VideoService) and vo.listener is svc and svc.mode == "1" and svc.key == KEY
    assert isinstance(svc.client, VideoClient) and svc.client.base == "https://video.test:8460"
    assert svc.client.cert_path == d / "video" / "cert.pem" and svc.intros == []
    (d / "video" / "intro").mkdir(); (d / "video" / "intro" / "1.mp4").write_bytes(b"one")
    assert build_video(good, vo, db).intros == [b"one"]


def test_build_video_unreadable_key_is_a_clear_refusal(tmp_path, caplog, monkeypatch):
    d = tmp_path / "d"; (d / "video").mkdir(parents=True); (d / "video" / "cert.pem").write_text("CERT")
    base = dict(data_dir=d, gemma_url="u", gemma_model="m", widget_version="1", second_image=True, stt="off")
    good = Settings(**base, video="1", video_url="https://video.test:8460")
    vo, db = FakeVoice(), LogDB(tmp_path / "l.db")
    (d / "video.key").write_bytes(b"\xff\xfe" * 40)
    with caplog.at_level(logging.ERROR, logger="ask_service"):
        assert build_video(good, vo, db) is None
        (d / "video.key").write_text(KEY)
        def denied(self, *a, **k): raise PermissionError(13, "denied " + KEY)
        monkeypatch.setattr(V.Path, "read_text", denied)
        assert build_video(good, vo, db) is None
    assert [r.getMessage() for r in caplog.records] == ["video disabled: key file video.key is unreadable"] * 2
    assert KEY not in caplog.text and vo.listener is None


# ---- real voice integration ----

class SlowGemma(FakeGemma):
    def chat(self, body, timeout=None): time.sleep(0.3); return super().chat(body, timeout)


def test_real_voice_integration_no_deadlock(runtime, tmp_path):
    db = LogDB(tmp_path / "l.db"); speech = FakeSpeech(); speech.on_pull = lambda i: time.sleep(0.15)
    voice = VoiceService("1", SlowGemma([GOOD] * 3), speech, runtime, db, "gemma4")
    holder = {}
    def pcm_thread(sid):                                  # the PCM poll runs on its own thread, like the Flask /video-pcm handler
        box = []; t = threading.Thread(target=lambda: box.append(holder["svc"].pcm(sid, 0))); t.start(); t.join(5)
        assert not t.is_alive()
        return box[0]
    class Live(FakeClient):
        def stream(self, sid):
            def g():
                yield b"init"
                for k in range(1, 4):
                    end = time.monotonic() + 8
                    while True:
                        p = pcm_thread(sid)
                        if p is not None and p.samples >= 24000 * k: break
                        if time.monotonic() > end: raise VideoError("stall")
                        time.sleep(0.02)
                    yield frag(k)
            return MIME, FakeFrames(g())
    svc = VideoService("1", Live(), voice, db, KEY); holder["svc"] = svc; voice.listener = svc
    voice.start(); svc.start()
    assert svc._thread.is_alive()
    done, errors = threading.Event(), []
    invs = [ANA, BO, OWN]; rows = [db.add(invite_name=i.name, module="part4") for i in invs]
    def poll():
        try:
            while not done.is_set():
                for i, sid in zip(invs, sids): svc.status(sid, i.name)
                time.sleep(0.005)
        except Exception as exc: errors.append(exc)
    try:
        sids = [voice.submit(i, r, SL) for i, r in zip(invs, rows)]
        assert all(sids) and all(svc.plan(i, r, sid) for i, r, sid in zip(invs, rows, sids))
        t = threading.Thread(target=poll); t.start()
        end = time.monotonic() + 10
        while time.monotonic() < end and not all(r["video_status"] == "ok" for r in db.recent()): time.sleep(0.05)
        done.set(); t.join(5)
        got = {r["id"]: r for r in db.recent()}
        assert errors == [] and not t.is_alive()
        for r, sid, i in zip(rows, sids, invs):
            assert got[r]["video_status"] == "ok" and got[r]["video_chunks"] == 3 and got[r]["voice_status"] == "ok"
            st = svc.status(sid, i.name); assert (st["state"], st["chunks"], st["done"]) == ("ready", 4, True)
    finally:
        done.set(); voice.stop(); assert svc.stop() is True and not svc._thread.is_alive()


def test_stop_ends_watchdog_thread():
    s, *_ = mk(); s.schedule = lambda fn: None
    assert s.stop() is True                                                    # never started: nothing to join
    s2, *_ = mk(); s2.start(); assert s2._thread.is_alive()
    assert s2.stop() is True and not s2._thread.is_alive()

def test_reader_exception_outside_stream_try_is_logged_and_finalized(caplog):
    s, clk, vo, cl, lg, pend = mk(); vo.views[SID] = pv(); job = start(s)
    class BadClose(FakeFrames):
        def close(self): raise RuntimeError("secret detail")
    fr = BadClose([b"init"])
    def late(_sid): s.plan(ANA, "r3", "s3"); return (MIME, fr)             # supersede while the request is in flight
    cl.script = late
    with caplog.at_level(logging.WARNING, logger="ask_service"): pend.pop(0)()
    assert job.status == "superseded" and s._active == 0 and "video reader failed: RuntimeError" in caplog.text and "secret detail" not in caplog.text
    s2, clk2, vo2, cl2, lg2, pend2 = mk(); job2 = start(s2)
    cl2.script = lambda _sid: (MIME, SimpleNamespace(close=lambda: None, abort=lambda: None, __iter__=None))   # not iterable: error inside the stream try
    pend2.pop(0)(); assert job2.status == "render_failed" and s2._active == 0
