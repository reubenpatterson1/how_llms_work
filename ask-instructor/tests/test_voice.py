import io, struct
from types import SimpleNamespace
import pytest, requests
from ask_service.voice import Job, JobStore, SpeechClient, SpeechError

VK = "SENTINEL_VOICE_KEY_0000000000000000000000"

class Clock:
    def __init__(self): self.t = 1000.0
    def __call__(self): return self.t

class Sess:
    def __init__(self, get=None, post=None): self.get_r, self.post_r, self.gets, self.posts = get, post, [], []
    def get(self, url, **kw):
        self.gets.append((url, kw))
        if isinstance(self.get_r, Exception): raise self.get_r
        return self.get_r
    def post(self, url, **kw):
        self.posts.append((url, kw))
        if isinstance(self.post_r, Exception): raise self.post_r
        return self.post_r

def resp(status, body=b"", ctype="text/plain"):
    return SimpleNamespace(status_code=status, content=body, headers={"Content-Type": ctype})

def framed(*parts, end=True):
    return b"".join(struct.pack("<I", len(p)) + p for p in parts) + (b"\x00\x00\x00\x00" if end else b"")

def sresp(body, status=200, ctype="application/octet-stream", rate="24000"):
    closed = []
    h = {"Content-Type": ctype} | ({"X-Sample-Rate": rate} if rate is not None else {})
    return SimpleNamespace(status_code=status, headers=h, raw=io.BytesIO(body), close=lambda: closed.append(1), closed=closed)

def client(tmp_path, sess, clk=None, spawned=None, slept=None):
    return SpeechClient("https://10.0.0.5:8450", VK, tmp_path / "cert.pem", session=sess, clock=clk or Clock(),
                        spawn=(spawned.append if spawned is not None else (lambda f: f())),
                        sleep=(slept.append if slept is not None else (lambda s: None)))

def test_healthy_never_blocks_caller(tmp_path):
    clk, spawned, s = Clock(), [], Sess(get=resp(200, b"ok"))
    c = client(tmp_path, s, clk, spawned)
    assert c.healthy() is False and len(spawned) == 1 and s.gets == []
    spawned.pop()(); assert c.healthy() is True and spawned == []
    clk.t += 5.1; assert c.healthy() is True and len(spawned) == 1
    assert c.healthy() is True and len(spawned) == 1

def test_refresh(tmp_path):
    s = Sess(get=resp(200, b"ok")); c = client(tmp_path, s)
    assert c.refresh() is True and s.gets[0] == ("https://10.0.0.5:8450/healthz", {"timeout": 2, "verify": str(tmp_path / "cert.pem")})
    for bad in [resp(503), requests.ConnectTimeout("x")]:
        assert client(tmp_path, Sess(get=bad)).refresh() is False

def test_stream_ok(tmp_path):
    r = sresp(framed(b"\x01\x00" * 3, b"\x02\x00" * 2)); s = Sess(post=r)
    rate, frames = client(tmp_path, s).stream("Hello there.")
    assert (rate, list(frames), r.closed) == (24000, [b"\x01\x00" * 3, b"\x02\x00" * 2], [1])
    url, kw = s.posts[0]
    assert url == "https://10.0.0.5:8450/v1/stream"
    assert kw == {"json": {"text": "Hello there.", "voice": "reuben", "style": "teacher_warm"}, "headers": {"X-Voice-Key": VK},
                  "timeout": (2, 15), "verify": str(tmp_path / "cert.pem"), "stream": True}

@pytest.mark.parametrize("body,reason,good", [
    (framed(b"\x01\x00" * 3, end=False), "truncated", 1),
    (framed(b"\x01\x00" * 3)[:-2], "truncated", 1),
    (framed(b"\x01\x00\x02"), "bad_frame", 0),
    (struct.pack("<I", 4 * 1024 * 1024 + 2) + b"\x00" * 8, "bad_frame", 0),
    (struct.pack("<I", 6) + b"\x01\x00", "truncated", 0)])
def test_stream_truncated_or_bad_frame_raises_after_good_frames(tmp_path, body, reason, good):
    r = sresp(body)
    rate, frames = client(tmp_path, Sess(post=r)).stream("Hello there.")
    got = []
    with pytest.raises(SpeechError) as e:
        for f in frames: got.append(f)
    assert str(e.value) == reason and len(got) == good and r.closed == [1]

@pytest.mark.parametrize("r", [sresp(b'{"error":"busy"}', 503, "application/json"), sresp(b"<html>", 200, "text/html"),
                               sresp(b"", rate=None), sresp(b"", rate="abc"), sresp(b"", rate="96000"),
                               sresp(b"", rate="0"), sresp(b"", rate="7999"), sresp(b"", rate="48001"),
                               requests.ReadTimeout("slow"), requests.ConnectionError("no")])
def test_stream_bad_responses(tmp_path, r):
    s = Sess(post=r)
    with pytest.raises(SpeechError) as e: client(tmp_path, s).stream("Hello there.")
    assert VK not in str(e.value) and "Hello" not in str(e.value)
    if not isinstance(r, Exception): assert r.closed == [1] * len(s.posts)

def test_stream_retries_one_503_after_300ms(tmp_path):
    busy, ok, slept = sresp(b'{"error":"busy"}', 503, "application/json"), sresp(framed(b"\x01\x00")), []
    class Seq(Sess):
        def post(self, url, **kw): self.posts.append((url, kw)); return [busy, ok][len(self.posts) - 1]
    s = Seq(); rate, frames = client(tmp_path, s, slept=slept).stream("Hello there.")
    assert (list(frames), slept, len(s.posts), busy.closed) == ([b"\x01\x00"], [0.3], 2, [1])
    s2 = Sess(post=sresp(b'{"error":"busy"}', 503, "application/json"))
    with pytest.raises(SpeechError): client(tmp_path, s2).stream("Hello there.")
    assert len(s2.posts) == 2 and s2.post_r.closed == [1, 1]

def test_stream_oserror_becomes_speech_error(tmp_path):
    s = Sess(post=OSError("Could not find the TLS certificate file " + VK + " Hello"))
    with pytest.raises(SpeechError) as e: client(tmp_path, s).stream("Hello there.")
    assert str(e.value) == "request" and VK not in str(e.value) and "Hello" not in str(e.value)

def test_frames_close_before_read_closes_response(tmp_path):
    r = sresp(framed(b"\x01\x00")); rate, frames = client(tmp_path, Sess(post=r)).stream("Hello there.")
    frames.close(); frames.close()
    assert r.closed == [1] and list(frames) == []

def test_spawn_failure_clears_in_flight(tmp_path):
    calls = []
    def boom(f): calls.append(f); raise RuntimeError("nope")
    s = Sess(get=resp(200, b"ok"))
    c = SpeechClient("https://10.0.0.5:8450", VK, tmp_path / "cert.pem", session=s, clock=Clock(), spawn=boom)
    with pytest.raises(RuntimeError): c.healthy()
    with pytest.raises(RuntimeError): c.healthy()
    assert len(calls) == 2

def test_refresh_oserror_is_false(tmp_path):
    assert client(tmp_path, Sess(get=OSError("x"))).refresh() is False

def test_stream_refuses_text_over_600_chars_without_request(tmp_path):
    s = Sess(post=sresp(framed()))
    with pytest.raises(SpeechError): client(tmp_path, s).stream("x" * 601)
    assert s.posts == []
    client(tmp_path, s).stream("x" * 600); assert len(s.posts) == 1

def job(i, clk): return Job(f"id{i}", "Ana", f"row{i}", "slides", "W.", "W.", created=clk())

def test_job_audio_properties():
    j = job(0, Clock()); assert (j.samples, j.audio_ms) == (0, 0)
    j.pcm.extend(b"\x00\x00" * 36000); j.rate = 24000; assert (j.samples, j.audio_ms) == (36000, 1500)

def test_store_ttl_and_eviction():
    clk = Clock(); st = JobStore(clk)
    for i in range(32): assert st.add(job(i, clk))
    assert st.has_room() is False and st.add(job(99, clk)) is False
    st.get("id5").done = True; st.get("id7").state = "off"
    assert st.add(job(100, clk)) and st.get("id5") is None and st.get("id7") is not None
    clk.t += 600.1; assert st.get("id0") is None and st.jobs() == []

def test_has_room_true_when_full_but_final_job_exists():
    clk = Clock(); st = JobStore(clk, cap=2)
    st.add(job(0, clk)); st.add(job(1, clk)); assert st.has_room() is False
    st.get("id1").done = True; assert st.has_room() is True


import dataclasses, json, logging
from ask_service.checks import Checked
from ask_service.config import Settings
from ask_service.invites import Invite
from ask_service.logdb import LogDB
from ask_service.voice import VoiceService, build_voice
from conftest import FakeGemma

ANA, BO, OWN = Invite("A" * 20, "Ana", "tester"), Invite("B" * 20, "Bo", "tester"), Invite("O" * 20, "Owner", "owner")
SL = Checked("slides", "The Parse step runs first. Then the build runs.", ("part4/s5",), False)
GOOD = json.dumps({"spoken": "The Parse step runs first, and the Wrap Prompt step comes after it."})   # "Wrap Prompt" is only in s5's stage-2 text
SEC = b"\x00\x00" * 24000   # one second of PCM at 24 kHz

class _Gen:
    def __init__(self, sp, gen): self.sp, self.gen = sp, gen
    def __iter__(self): return self
    def __next__(self): return next(self.gen)
    def close(self): self.sp.closed += 1; self.gen.close()

class FakeSpeech:
    def __init__(self, clk=None):
        self.ok, self.texts, self.frames, self.fail_first, self.fail_at, self.advance, self.clk, self.on_pull = True, [], [SEC] * 3, False, None, 0.0, clk, None
        self.closed, self.exc = 0, SpeechError
    def healthy(self): return self.ok
    def stream(self, text):
        self.texts.append(text)
        if self.fail_first: raise SpeechError("x")
        def gen():
            for i, f in enumerate(self.frames):
                if self.on_pull: self.on_pull(i)
                if self.fail_at == i: raise self.exc("drop")
                if self.clk: self.clk.t += self.advance
                yield f
        return 24000, _Gen(self, gen())

def svc(runtime, tmp_path, replies=(GOOD,), mode="1", judge=False, clk=None, pending=None):
    clk = clk or Clock(); db = LogDB(tmp_path / "l.db"); sp = FakeSpeech(clk)
    v = VoiceService(mode, FakeGemma(list(replies)), sp, runtime, db, "gemma4", judge=judge, clock=clk,
                     schedule=(pending.append if pending is not None else (lambda f: f())))
    return v, sp, db, clk

def row(db): return db.add(invite_name="Ana", module="part4")

@pytest.mark.parametrize("mode,inv,req,basis,leaked,ok,expect", [
    ("0", OWN, True, "slides", False, True, "off_setting"), ("owner", ANA, True, "slides", False, True, "off_setting"),
    ("owner", OWN, True, "slides", False, True, None), ("1", ANA, False, "slides", False, True, "not_requested"),
    ("1", ANA, True, "none", False, True, "skipped_basis"), ("1", ANA, True, "none", True, True, "skipped_basis"),
    ("1", ANA, True, "general", False, False, "unhealthy"), ("1", ANA, True, "general", False, True, None)])
def test_eligibility_matrix(runtime, tmp_path, mode, inv, req, basis, leaked, ok, expect):
    v, sp, _, _ = svc(runtime, tmp_path, mode=mode); sp.ok = ok
    assert v.decide(inv, req, Checked(basis, "A b.", (), leaked)) == expect

def test_ok_path_streams_once_and_logs(runtime, tmp_path):
    v, sp, db, clk = svc(runtime, tmp_path); r = row(db)
    sid = v.submit(ANA, r, SL); assert len(sid) == 32
    clk.t += 0.5; assert v.render_next() is True
    assert v.status(sid, "Ana") == {"state": "ready", "samples": 72000, "rate": 24000, "audio_ms": 3000, "done": True}
    got = db.recent()[0]
    assert (got["voice_status"], got["voice_retried"], got["voice_shortened"], got["voice_played"], got["ms_first_chunk"]) == ("ok", False, False, None, 500)
    assert len(sp.texts) == 1 and got["spoken"] == sp.texts[0]   # the whole checked text, one generation
    j = v._store.get(sid); assert (j.frame_samples, j.ms_first_audio, j.ms_done) == ([24000, 48000, 72000], 500, 500)

def test_ready_only_after_2000ms_and_status_answers_mid_stream(runtime, tmp_path):
    v, sp, db, _ = svc(runtime, tmp_path); sid = v.submit(ANA, row(db), SL); seen = []
    sp.on_pull = lambda i: seen.append((v.status(sid, "Ana")["state"], v.status(sid, "Ana")["audio_ms"], v.slice(sid, "Ana", 0)))
    v.render_next()
    assert [(s, ms, len(b)) for s, ms, b in seen] == [("pending", 0, 0), ("pending", 1000, 48000), ("ready", 2000, 96000)]

def test_short_clip_is_ready_at_end(runtime, tmp_path):
    v, sp, db, _ = svc(runtime, tmp_path); sp.frames = [SEC[:24000]]   # 500 ms
    sid = v.submit(ANA, row(db), SL); v.render_next()
    assert v.status(sid, "Ana") == {"state": "ready", "samples": 12000, "rate": 24000, "audio_ms": 500, "done": True}
    assert db.recent()[0]["ms_first_chunk"] is not None

def test_slices(runtime, tmp_path):
    v, _, db, _ = svc(runtime, tmp_path); sid = v.submit(ANA, row(db), SL); v.render_next()
    assert (len(v.slice(sid, "Ana", 0)), len(v.slice(sid, "Ana", 24000)), v.slice(sid, "Ana", 72000)) == (144000, 96000, b"")
    assert v.slice(sid, "Ana", 72001) is None and v.slice(sid, "Bo", 0) is None and v.status(sid, "Bo") is None

def test_first_play_marks_once_with_how(runtime, tmp_path):
    v, _, db, _ = svc(runtime, tmp_path, replies=[GOOD, GOOD])
    a = v.submit(ANA, row(db), SL); v.render_next()
    v.status(a, "Ana"); v.slice(a, "Ana", 0); assert db.recent()[0]["voice_played"] is None
    v.status(a, "Ana", 1); v.status(a, "Ana", 2); assert db.recent()[0]["voice_played"] == 1
    b = v.submit(BO, row(db), SL); v.render_next(); v.status(b, "Bo", 2); v.status(b, "Bo", 1)
    assert db.recent()[0]["voice_played"] == 2 and v.status(b, "Ana", 1) is None

def test_supersede_spares_rendering_job_and_other_invites(runtime, tmp_path):
    pending = []; v, sp, db, _ = svc(runtime, tmp_path, replies=[GOOD] * 4, pending=pending)
    a1 = v.submit(ANA, row(db), SL); b1 = v.submit(BO, row(db), SL); pending.pop(0)(); pending.pop(0)()
    v._store.get(a1).rendering = True                    # a1 is mid-stream
    a2 = v.submit(ANA, row(db), SL); a3 = v.submit(ANA, row(db), SL)
    assert v.status(a2, "Ana")["state"] == "off" and v._store.get(a2).reason == "superseded"
    assert v._store.get(a1).reason is None and v._store.get(b1).reason is None and v.status(a3, "Ana")["state"] == "pending"

def test_queue_cap_and_busy(runtime, tmp_path):
    v, _, db, _ = svc(runtime, tmp_path, replies=[GOOD] * 3)
    for inv in (ANA, BO, OWN): v.submit(inv, row(db), SL)
    assert v.decide(Invite("C" * 20, "Cy", "tester"), True, SL) == "busy"

def test_wait_over_8s_is_busy(runtime, tmp_path):
    v, sp, db, clk = svc(runtime, tmp_path); sid = v.submit(ANA, row(db), SL)
    clk.t += 8.1; v.render_next()
    assert (v.status(sid, "Ana")["state"], v._store.get(sid).reason, sp.texts) == ("off", "busy", [])

def test_job_older_than_15s_at_render_start_is_busy(runtime, tmp_path):
    pending = []; v, sp, db, clk = svc(runtime, tmp_path, pending=pending); sid = v.submit(ANA, row(db), SL)
    clk.t += 10.0; pending.pop(0)()          # rewrite finishes 10 s after creation; enqueued now
    clk.t += 5.1; v.render_next()           # waited 5.1 s (< 8 s) but 15.1 s old (> 15 s)
    assert (v._store.get(sid).reason, sp.texts) == ("busy", [])

def test_final_job_is_never_overwritten(runtime, tmp_path):
    pending = []; v, sp, db, _ = svc(runtime, tmp_path, replies=[GOOD, '{"faithful": false}'], judge=True, pending=pending)
    r1 = row(db); a1 = v.submit(ANA, r1, SL); real, calls = v.gemma.chat, []
    def chat(body, timeout=None):
        calls.append(1)
        if len(calls) == 2: v.submit(ANA, row(db), SL)   # supersedes a1 while its judge call runs
        return real(body, timeout)
    v.gemma.chat = chat; pending.pop(0)()
    j = v._store.get(a1); assert (j.reason, j.state, sp.texts) == ("superseded", "off", [])
    assert [r["voice_status"] for r in db.recent() if r["id"] == r1] == ["superseded"]

def test_whole_stream_before_next_job(runtime, tmp_path):
    v, sp, db, _ = svc(runtime, tmp_path, replies=[GOOD, GOOD])
    a = v.submit(ANA, row(db), SL); b = v.submit(BO, row(db), SL)
    v.render_next()
    assert v._store.get(a).done and v._store.get(b).samples == 0 and len(sp.texts) == 1

def test_partial_and_render_failed(runtime, tmp_path):
    v, sp, db, _ = svc(runtime, tmp_path, replies=[GOOD, GOOD]); sp.fail_at = 1
    a = v.submit(ANA, row(db), SL); v.render_next()
    assert (v.status(a, "Ana"), v._store.get(a).reason) == ({"state": "ready", "samples": 24000, "rate": 24000, "audio_ms": 1000, "done": True}, "partial")
    sp.fail_at = None; sp.fail_first = True; b = v.submit(BO, row(db), SL); v.render_next()
    assert (v.status(b, "Bo")["state"], v._store.get(b).reason) == ("off", "render_failed")

def test_long_text_ends_render_failed_without_request(runtime, tmp_path):
    long = json.dumps({"spoken": " ".join(["rebuilding"] * 59) + " Parse."})   # one sentence, 60 words, 655 characters (> 600)
    real = SpeechClient("https://10.0.0.5:8450", VK, tmp_path / "c.pem", session=Sess(post=sresp(framed())))
    v, _, db, _ = svc(runtime, tmp_path, replies=[long]); v.speech = real
    sid = v.submit(ANA, row(db), SL); v.render_next()
    assert v._store.get(sid).reason == "render_failed" and real.session.posts == []

def test_deadline_45s_closes_stream_and_keeps_audio(runtime, tmp_path):
    v, sp, db, clk = svc(runtime, tmp_path); sp.advance = 30.0   # frame 1 arrives at +30 s, frame 2 at +60 s
    sid = v.submit(ANA, row(db), SL); v.render_next()
    j = v._store.get(sid); assert (j.reason, j.state, j.done, j.samples) == ("timeout", "ready", True, 48000)
    assert sp.closed == 1

def test_rewrite_failed(runtime, tmp_path):
    v, _, db, _ = svc(runtime, tmp_path, replies=["bad", "bad"]); v.submit(ANA, row(db), SL)
    assert (db.recent()[0]["voice_status"], db.recent()[0]["spoken"]) == ("rewrite_failed", None)

def test_canary_on_spoken_text_stores_null(runtime, tmp_path):
    rt = dataclasses.replace(runtime, canaries=("SENTINEL-CANARY-ALPHA",))
    leak = json.dumps({"spoken": "The Parse step runs first, near the sentinel-canary-alpha thing."})
    v, sp, db, _ = svc(rt, tmp_path, replies=[leak]); v.submit(ANA, row(db), SL)
    assert (db.recent()[0]["voice_status"], db.recent()[0]["spoken"], sp.texts) == ("check_canary", None, [])

def test_over_600_chars_rejected_before_enqueue(runtime, tmp_path):
    long = json.dumps({"spoken": " ".join(["abcdefghijklmnopqrstuvwxyz"] * 25)})   # 25 words, 674 chars
    v, sp, db, _ = svc(runtime, tmp_path, replies=[long]); v.submit(ANA, row(db), SL)
    assert (db.recent()[0]["voice_status"], len(v._queue), sp.texts) == ("render_failed", 0, [])

@pytest.mark.parametrize("judge_reply,expect", [('{"faithful": true}', "ok"), ('{"faithful": false}', "check_judge"), (TimeoutError("t"), "check_judge")])
def test_judge_fails_closed(runtime, tmp_path, judge_reply, expect):
    v, _, db, _ = svc(runtime, tmp_path, replies=[GOOD, judge_reply], judge=True); v.submit(ANA, row(db), SL); v.render_next()
    got = db.recent()[0]
    assert got["voice_status"] == expect and got["spoken"] is not None

def test_judge_off_makes_one_call(runtime, tmp_path):
    v, _, db, _ = svc(runtime, tmp_path); v.submit(ANA, row(db), SL); assert len(v.gemma.bodies) == 1

def test_build_voice(tmp_path, runtime, caplog):
    d = tmp_path / "d"; (d / "voice").mkdir(parents=True)
    base = dict(data_dir=d, gemma_url="u", gemma_model="m", widget_version="1", second_image=True, stt="off")
    db = LogDB(tmp_path / "l.db")
    assert build_voice(Settings(**base), runtime, FakeGemma([]), db) is None
    (d / "voice.key").write_text(VK); (d / "voice" / "cert.pem").write_text("CERT")
    for s in [Settings(**base, voice="1", voice_url="http://10.0.0.5:8450"), Settings(**base, voice="1", voice_url="")]:
        assert build_voice(s, runtime, FakeGemma([]), db) is None
    good = Settings(**base, voice="1", voice_url="https://10.0.0.5:8450")
    assert isinstance(build_voice(good, runtime, FakeGemma([]), db), VoiceService)
    (d / "voice.key").write_text("tiny-key"); assert build_voice(good, runtime, FakeGemma([]), db) is None
    assert "tiny-key" not in caplog.text and VK not in caplog.text and "voice disabled" in caplog.text

def test_unexpected_stream_exception_finalizes_job_and_does_not_escape(runtime, tmp_path, caplog):
    v, sp, db, _ = svc(runtime, tmp_path, replies=[GOOD, GOOD])
    def boom(text): raise RuntimeError("secret detail")
    sp.stream = boom; a = v.submit(ANA, row(db), SL)
    assert v.render_next() is True and v._store.get(a).reason == "render_failed"
    assert "secret detail" not in caplog.text and "RuntimeError" in caplog.text
    sp.stream = FakeSpeech.stream.__get__(sp); sp.frames = [SEC]; b = v.submit(BO, row(db), SL)
    assert v.render_next() is True and v._store.get(b).reason == "ok"


SHORT = json.dumps({"spoken": "The Parse step runs first, and the Wrap Prompt step comes after it. " + " ".join(["rebuilding"] * 59) + " Parse."})
SHORT_NUM = json.dumps({"spoken": "The Parse step runs first and the build runs 42 times. " + " ".join(["rebuilding"] * 59) + " Parse."})

def test_judge_failure_stores_spoken_and_shortened(runtime, tmp_path):
    v, _, db, _ = svc(runtime, tmp_path, replies=[SHORT, SHORT, '{"faithful": false}'], judge=True); v.submit(ANA, row(db), SL)
    got = db.recent()[0]
    assert (got["voice_status"], got["voice_shortened"]) == ("check_judge", True) and "The Parse step" in got["spoken"]

def test_check_failure_logs_spoken_and_shortened(runtime, tmp_path):
    v, sp, db, _ = svc(runtime, tmp_path, replies=[SHORT_NUM, SHORT_NUM]); v.submit(ANA, row(db), SL)
    got = db.recent()[0]
    assert (got["voice_status"], got["voice_shortened"], sp.texts) == ("check_numbers", True, []) and "42" in got["spoken"]

def test_exception_in_rewrite_phase_finalizes_rewrite_failed(runtime, tmp_path, monkeypatch, caplog):
    from ask_service import voice as voice_mod
    def boom(*a, **k): raise RuntimeError("secret")
    monkeypatch.setattr(voice_mod, "prepare", boom)
    v, _, db, _ = svc(runtime, tmp_path); sid = v.submit(ANA, row(db), SL)
    j = v._store.get(sid)
    assert (db.recent()[0]["voice_status"], j.final, j.reason) == ("rewrite_failed", True, "rewrite_failed")
    assert "secret" not in caplog.text and "RuntimeError" in caplog.text

def test_negative_start_is_rejected(runtime, tmp_path):
    v, _, db, _ = svc(runtime, tmp_path); sid = v.submit(ANA, row(db), SL); v.render_next()
    assert v.slice(sid, "Ana", -1) is None

def test_submit_before_start_raises_and_stores_nothing(runtime, tmp_path):
    v = VoiceService("1", FakeGemma([GOOD]), FakeSpeech(), runtime, LogDB(tmp_path / "l.db"), "gemma4")
    with pytest.raises(RuntimeError, match="voice service not started"): v.submit(ANA, "r", SL)
    assert v._store.jobs() == []

def test_pcm_cap_ends_partial_and_closes(runtime, tmp_path):
    v, sp, db, _ = svc(runtime, tmp_path); sp.frames = [SEC] * 70
    sid = v.submit(ANA, row(db), SL); v.render_next()
    j = v._store.get(sid); assert (j.reason, j.samples, sp.closed) == ("partial", 61 * 24000, 1)

def test_queue_cap_busy_in_run_rewrite(runtime, tmp_path):
    pending = []; v, _, db, _ = svc(runtime, tmp_path, replies=[GOOD] * 4, pending=pending)
    ids = [v.submit(i, row(db), SL) for i in (ANA, BO, OWN, Invite("C" * 20, "Cy", "tester"))]
    for f in pending: f()
    assert [v._store.get(s).reason for s in ids] == [None, None, None, "busy"] and len(v._queue) == 3

def test_decide_ignores_own_queued_job(runtime, tmp_path):
    v, _, db, _ = svc(runtime, tmp_path, replies=[GOOD] * 3)
    for inv in (ANA, BO, OWN): v.submit(inv, row(db), SL)
    assert v.decide(ANA, True, SL) is None

def test_supersede_removes_job_from_queue(runtime, tmp_path):
    pending = []; v, _, db, _ = svc(runtime, tmp_path, replies=[GOOD] * 2, pending=pending)
    a1 = v.submit(ANA, row(db), SL); pending.pop(0)(); assert len(v._queue) == 1
    v.submit(ANA, row(db), SL)
    assert len(v._queue) == 0 and v._store.get(a1).reason == "superseded"

def test_supersede_during_rewrite_stops_before_recording(runtime, tmp_path):
    pending = []; v, sp, db, _ = svc(runtime, tmp_path, replies=[GOOD], pending=pending)
    a1 = v.submit(ANA, row(db), SL); real = v.gemma.chat
    def chat(body, timeout=None):
        v.submit(ANA, row(db), SL); return real(body, timeout)
    v.gemma.chat = chat; pending.pop(0)()
    j = v._store.get(a1); assert (j.reason, j.ms_rewrite, j.spoken, len(v._queue)) == ("superseded", None, None, 0)

def test_supersede_during_judge_pass_does_not_enqueue(runtime, tmp_path):
    pending = []; v, sp, db, _ = svc(runtime, tmp_path, replies=[GOOD, '{"faithful": true}'], judge=True, pending=pending)
    a1 = v.submit(ANA, row(db), SL); real, calls = v.gemma.chat, []
    def chat(body, timeout=None):
        calls.append(1)
        if len(calls) == 2: v.submit(ANA, row(db), SL)
        return real(body, timeout)
    v.gemma.chat = chat; pending.pop(0)()
    j = v._store.get(a1); assert (j.reason, j.spoken, len(v._queue)) == ("superseded", None, 0)

def test_status_with_zero_never_writes_played(runtime, tmp_path):
    v, _, db, _ = svc(runtime, tmp_path); sid = v.submit(ANA, row(db), SL); v.render_next()
    v.status(sid, "Ana", 0); assert db.recent()[0]["voice_played"] is None and v._store.get(sid).played is None

def test_unexpected_exception_mid_stream_is_partial_and_closes(runtime, tmp_path):
    v, sp, db, _ = svc(runtime, tmp_path); sp.fail_at, sp.exc = 1, RuntimeError
    sid = v.submit(ANA, row(db), SL); v.render_next()
    j = v._store.get(sid); assert (j.reason, j.samples, sp.closed) == ("partial", 24000, 1)

class _Stop(BaseException): pass

def test_render_loop_survives_exception(runtime, tmp_path):
    import threading
    v, _, db, _ = svc(runtime, tmp_path, replies=[GOOD]); real, calls = v.render_next, []
    def flaky(timeout=0):
        calls.append(1)
        if len(calls) == 1: raise RuntimeError("boom")
        r = real(timeout=0)
        if r or len(calls) > 1000: raise _Stop
        return r
    v.render_next = flaky
    sid = v.submit(ANA, row(db), SL)
    def target():
        try: v._render_loop()
        except _Stop: pass
    t = threading.Thread(target=target, daemon=True); t.start(); t.join(10)
    assert not t.is_alive() and v._store.get(sid).reason == "ok" and len(calls) >= 2

def test_log_write_error_does_not_escape(runtime, tmp_path, monkeypatch, caplog):
    import sqlite3
    from ask_service import voice as voice_mod
    def boom(*a, **k): raise RuntimeError("prep")
    monkeypatch.setattr(voice_mod, "prepare", boom)
    v, _, db, _ = svc(runtime, tmp_path)
    def bad(*a, **k): raise sqlite3.OperationalError("secret")
    db.update_voice = bad
    sid = v.submit(ANA, row(db), SL)
    j = v._store.get(sid)
    assert j.final and j.reason == "rewrite_failed"
    assert "OperationalError" in caplog.text and "secret" not in caplog.text
    j2 = v.submit(ANA, row(db), SL)   # supersede loop path: j2 is pending, no exception either
    assert v.status(j2, "Ana", 1)["state"] in ("pending", "off")


def test_start_is_idempotent(runtime, tmp_path, monkeypatch):
    import ask_service.voice as voice_mod
    started = []
    class FakeThread:
        def __init__(self, *a, **kw): pass
        def start(self): started.append(1)
    monkeypatch.setattr(voice_mod.threading, "Thread", FakeThread)
    v = VoiceService("1", FakeGemma([GOOD]), FakeSpeech(), runtime, LogDB(tmp_path / "l.db"), "gemma4")
    v.start(); pool = v._pool; v.start()
    try:
        assert v._pool is pool and started == [1]
    finally:
        pool.shutdown(wait=True)


def test_stop_hook_ends_render_thread(runtime, tmp_path):
    v = VoiceService("1", FakeGemma([]), FakeSpeech(), runtime, LogDB(tmp_path / "l.db"), "gemma4")
    v.start()
    assert v._thread.is_alive()
    assert v.stop(timeout=5) is True and not v._thread.is_alive()
    v._pool.shutdown(wait=True)


# ---- Task 16: listener hooks, PCM view, shared health cache and generalised frames ----
import threading
from ask_service.voice import PcmView, _Frames, _HealthCache

class Listener:
    def __init__(self): self.calls = []
    def render_started(self, *a): self.calls.append(("render_started",) + a)
    def voice_final(self, *a): self.calls.append(("voice_final",) + a)

def test_listener_none_keeps_phase2_behaviour(runtime, tmp_path):
    v, sp, db, _ = svc(runtime, tmp_path); assert v.listener is None
    sid = v.submit(ANA, row(db), SL); v.render_next()
    assert v._store.get(sid).reason == "ok" and db.recent()[0]["voice_status"] == "ok"
    assert v._notify("render_started", sid, 1.0) is None

def test_render_started_called_once_per_render(runtime, tmp_path):
    v, sp, db, clk = svc(runtime, tmp_path); v.listener = Listener()
    sid = v.submit(ANA, row(db), SL); created = v._store.get(sid).created; v.render_next()
    assert [c for c in v.listener.calls if c[0] == "render_started"] == [("render_started", sid, created)]
    assert v.listener.calls[0][0] == "render_started" and v.listener.calls[-1] == ("voice_final", sid, True)

def test_voice_final_reports_audio_flag(runtime, tmp_path):
    pending = []; v, sp, db, _ = svc(runtime, tmp_path, replies=[GOOD] * 4, pending=pending); v.listener = Listener()
    a = v.submit(ANA, row(db), SL); pending.pop(0)(); v.render_next()
    sp.fail_first = True; b = v.submit(BO, row(db), SL); pending.pop(0)(); v.render_next()
    sp.fail_first = False
    c1 = v.submit(ANA, row(db), SL); pending.pop(0)(); c2 = v.submit(ANA, row(db), SL)   # c1 queued, then superseded
    finals = [c for c in v.listener.calls if c[0] == "voice_final"]
    assert finals == [("voice_final", a, True), ("voice_final", b, False), ("voice_final", c1, False)]
    assert v._store.get(c1).reason == "superseded"

def test_listener_exception_never_breaks_voice(runtime, tmp_path, caplog):
    class Bad:
        def render_started(self, *a): raise RuntimeError("secret detail")
        def voice_final(self, *a): raise RuntimeError("secret detail")
    v, sp, db, _ = svc(runtime, tmp_path); v.listener = Bad()
    sid = v.submit(ANA, row(db), SL)
    with caplog.at_level(logging.WARNING, logger="ask_service"): v.render_next()
    assert v._store.get(sid).reason == "ok" and db.recent()[0]["voice_status"] == "ok"
    warns = [r.getMessage() for r in caplog.records if "video listener failed" in r.getMessage()]
    assert warns == ["video listener failed: RuntimeError"] * 2 and "secret detail" not in caplog.text

def test_view_bounds_and_fields(runtime, tmp_path):
    v, sp, db, _ = svc(runtime, tmp_path); seen = []
    sid = v.submit(ANA, row(db), SL); job_ = v._store.get(sid)
    assert v.view("nope") is None
    sp.on_pull = lambda i: seen.append(v.view(sid))
    v.render_next()
    assert [(p.samples, p.ready_at) for p in seen] == [(0, None), (24000, None), (48000, 1000.0)]
    assert seen[0] == PcmView(b"", None, 0, False, 0, job_.body_words, None, job_.created)
    p = v.view(sid)
    assert (p.samples, p.rate, p.done, p.audio_ms, p.created) == (72000, 24000, True, 3000, job_.created)
    assert p.pcm == bytes(job_.pcm) and p.body_words == job_.body_words and p.ready_at == job_.ready_at is not None
    assert v.view(sid, 24000).pcm == bytes(job_.pcm[48000:]) and v.view(sid, 72000).pcm == b""
    assert v.view(sid, 72001) is None and v.view(sid, -1) is None

def test_ready_at_set_when_2000ms_held(runtime, tmp_path):
    v, sp, db, clk = svc(runtime, tmp_path); sp.advance = 0.25; seen = []
    sid = v.submit(ANA, row(db), SL)
    sp.on_pull = lambda i: seen.append(v.view(sid).ready_at)
    v.render_next()
    assert seen == [None, None, 1000.0 + 0.5] and v.view(sid).ready_at == 1000.0 + 0.5

def test_ready_at_set_at_end_for_short_clip(runtime, tmp_path):
    v, sp, db, clk = svc(runtime, tmp_path); sp.frames = [SEC[:24000]]; sp.advance = 0.25
    sid = v.submit(ANA, row(db), SL); v.render_next()
    assert v.view(sid).ready_at == clk.t

class _Raw:
    def __init__(self, data, gate=None, entered=None): self.buf, self.gate, self.entered = io.BytesIO(data), gate, entered
    def read(self, n):
        if self.gate is not None:
            self.entered.set(); self.gate.wait(5); self.gate = None
        return self.buf.read(n)

def _fresp(data, gate=None, entered=None):
    closed = []
    return SimpleNamespace(raw=_Raw(data, gate, entered), close=lambda: closed.append(1), closed=closed)

def test_frames_options_and_abort():
    r = _fresp(framed(b"\x01\x00\x02")); assert list(_Frames(r, even=False)) == [b"\x01\x00\x02"]
    f = _Frames(_fresp(framed(b"\x01\x00\x02"))); 
    with pytest.raises(SpeechError, match="bad_frame"): next(f)
    f = _Frames(_fresp(framed(b"\x00" * 10)), max_frame=8)
    with pytest.raises(SpeechError, match="bad_frame"): next(f)
    class VErr(Exception): pass
    f = _Frames(_fresp(framed(b"\x00" * 10)), max_frame=8, error=VErr)
    with pytest.raises(VErr, match="bad_frame"): next(f)
    f = _Frames(_fresp(framed(b"\x00\x00"))); assert f.complete is False
    assert list(f) == [b"\x00\x00"] and f.complete is True
    f = _Frames(_fresp(framed(b"\x00\x00", end=False))); assert next(f) == b"\x00\x00" and f.complete is False
    with pytest.raises(SpeechError, match="truncated"): next(f)
    assert f.complete is False
    gate, entered, out = threading.Event(), threading.Event(), []
    r = _fresp(framed(b"\x00\x00"), gate, entered); f = _Frames(r)
    def run():
        try: out.append(next(f))
        except Exception as exc: out.append(exc)
    t = threading.Thread(target=run); t.start(); assert entered.wait(5)
    f.abort(); assert r.closed == [1]
    gate.set(); t.join(5); assert not t.is_alive()
    assert out == [b"\x00\x00"] and r.closed == [1]
    f.abort(); f.close(); assert r.closed == [1]

def test_speech_client_health_unchanged(tmp_path):
    assert issubclass(SpeechClient, _HealthCache)
    clk, spawned, s = Clock(), [], Sess(get=resp(200, b"ok")); c = client(tmp_path, s, clk, spawned)
    assert c.healthy() is False and len(spawned) == 1
    spawned.pop()(); assert c.healthy() is True
    h = _HealthCache("https://video.test:8460", tmp_path / "cert.pem", Sess(get=resp(200, b"ok")), Clock(), lambda f: f())
    assert h.healthy() is False and h.healthy() is True

def test_listener_callbacks_run_under_voice_lock(runtime, tmp_path):
    v, sp, db, _ = svc(runtime, tmp_path); held = []
    class Rec:
        def render_started(self, *a): held.append(("render_started", v._lock.locked()))
        def voice_final(self, *a): held.append(("voice_final", v._lock.locked()))
    v.listener = Rec(); v.submit(ANA, row(db), SL); v.render_next()
    assert held == [("render_started", True), ("voice_final", True)]

def test_busy_in_render_next_fires_no_render_started(runtime, tmp_path):
    v, sp, db, clk = svc(runtime, tmp_path); v.listener = Listener()
    sid = v.submit(ANA, row(db), SL); clk.t += 8.1; v.render_next()
    assert v._store.get(sid).reason == "busy" and v.listener.calls == [("voice_final", sid, False)]

def test_frames_abort_racing_generator_close_closes_response_once():
    entered, release, readers = threading.Event(), threading.Event(), set()
    class Racy(_Frames):
        @property
        def _closed(self):
            readers.add(threading.get_ident()); seen = self._c
            if len(readers) == 1: release.wait(0.3)       # hold the first reader until a second one has looked
            else: release.set()
            return seen
        @_closed.setter
        def _closed(self, value): self._c = value
    r = _fresp(framed(b"\x00\x00")); f = Racy(r); readers.clear(); release.clear()
    t = threading.Thread(target=f.abort); t.start(); f.abort(); t.join(5)
    assert not t.is_alive() and r.closed == [1]
