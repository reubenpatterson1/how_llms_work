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
