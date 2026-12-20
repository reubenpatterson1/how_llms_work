import hashlib
import json
import logging
import multiprocessing
import struct
import threading
import time

import numpy as np
import pytest

from video_service.app import MIME, build, create_app
from video_service.identity import Identity
from video_service.models import FakeModel
from video_service.mux import FakeMuxer
from video_service.pcm import PcmError
from video_service.render import slot_main
from video_service.slots import SlotPool

KEY = "SENTINEL_NOT_A_REAL_KEY_000"
SID = "0123456789abcdef0123456789abcdef"
RATE = 24000
BODY = json.dumps({"speech_id": SID, "identity": "reuben"})
HDR = {"X-Video-Key": KEY}


def pcm_bytes(seconds):
    n = int(round(seconds * RATE))
    t = np.arange(n) / RATE
    return (np.sin(2 * np.pi * 220 * t) * 8000).astype("<i2").tobytes()


class FakePcm:
    """Scripted source: audio chunks, then done; or an error; or hold open until stopped."""

    def __init__(self, seconds=0.0, error=None, hold=False, seen=None):
        self.seconds = seconds
        self.error = error
        self.hold = hold
        self.seen = seen

    def pull(self, speech_id, stop=lambda: False):
        if self.seen is not None:
            self.seen.append(threading.current_thread())
        if self.error:
            raise PcmError(self.error)
        data = pcm_bytes(self.seconds)
        step = int(0.4 * RATE) * 2
        for i in range(0, len(data), step):
            if stop():
                return
            yield (RATE, data[i:i + step], False if self.hold else i + step >= len(data))
        while self.hold and not stop():
            time.sleep(0.005)


class ThreadProc:
    """A render process run in a thread: the real slot_main with FakeModel and FakeMuxer."""

    def __init__(self, index, model_factory, kills):
        self.jobs_r, self.jobs_s = multiprocessing.Pipe(duplex=False)
        self.out_r, self.out_s = multiprocessing.Pipe(duplex=False)
        self.gone = threading.Event()
        self.kills = kills
        self.thread = threading.Thread(target=self._run, args=(index, model_factory),
                                       daemon=True)

    def _run(self, index, model_factory):
        try:
            slot_main(index, "m", "src.png", {}, self.jobs_r, self.out_s,
                      model_factory=model_factory, muxer_factory=FakeMuxer)
        except (EOFError, OSError):
            pass
        finally:
            self.gone.set()
            self.out_s.close()

    def is_alive(self):
        return not self.gone.is_set()

    def terminate(self):
        self.kills.append(1)
        self.jobs_s.close()

    def kill(self):
        self.terminate()

    def join(self, timeout=None):
        self.gone.wait(timeout)


class Rig:
    def __init__(self, n=1, model_factory=None, scripts=None):
        self.kills = []
        self.spawned = []
        self.scripts = list(scripts or [])
        self.seen = []
        mf = model_factory or (lambda env: FakeModel())

        def start_process(index):
            p = ThreadProc(index, mf, self.kills)
            self.spawned.append(p)
            p.thread.start()
            return p, p.jobs_s, p.out_r

        self.pool = SlotPool(n, start_process)
        self.pool.start()
        deadline = time.monotonic() + 10
        while self.pool.state() != "ok":
            assert time.monotonic() < deadline, "pool never became ready"
            time.sleep(0.01)
        identities = {"reuben": Identity("reuben", "src.png", None)}
        self.app = create_app(self.pool, identities, KEY, self.next_pcm)
        self.client = self.app.test_client()

    def next_pcm(self):
        s = self.scripts.pop(0)
        s.seen = self.seen
        return s

    def post(self, body=BODY, headers=HDR):
        return self.client.post("/v1/stream", data=body, headers=headers)

    def close(self):
        self.pool.stop()


@pytest.fixture
def make_rig():
    rigs = []

    def make(**kw):
        r = Rig(**kw)
        rigs.append(r)
        return r

    yield make
    for r in rigs:
        r.close()


def parse(data):
    frames, i = [], 0
    while True:
        n = struct.unpack("<I", data[i:i + 4])[0]
        i += 4
        if n == 0:
            assert i == len(data)
            return frames
        frames.append(data[i:i + n])
        i += n


class StubPool:
    def __init__(self, state="ok", slot=None):
        self._state = state
        self._slot = slot

    def state(self):
        return self._state

    def acquire(self, timeout=2.0):
        return self._slot


def stub_app(state="ok", slot=None):
    ids = {"reuben": Identity("reuben", "src.png", None)}
    return create_app(StubPool(state, slot), ids, KEY, lambda: None).test_client()


@pytest.mark.parametrize("state,status,body", [
    ("ok", 200, b"ok"),
    ("not_ready", 503, {"error": "not_ready"}),
    ("stuck", 503, {"error": "stuck"}),
])
def test_healthz_states(state, status, body):
    r = stub_app(state).get("/healthz")
    assert r.status_code == status
    assert r.headers["Cache-Control"] == "no-store"
    assert (r.data if state == "ok" else r.get_json()) == body


def test_error_order(make_rig):
    c = stub_app("not_ready")
    assert c.post("/v1/stream", data="nope", headers={"X-Video-Key": "x"}).status_code == 401
    assert c.post("/v1/stream", data="nope", headers=HDR).status_code == 400
    r = c.post("/v1/stream", data=BODY, headers=HDR)
    assert (r.status_code, r.get_json()) == (503, {"error": "not_ready"})

    rig = make_rig(n=1)
    held = rig.pool.acquire()
    waiter = threading.Thread(target=lambda: rig.pool.acquire(timeout=10), daemon=True)
    waiter.start()
    deadline = time.monotonic() + 5
    while len(rig.pool._waiters) < 1:
        assert time.monotonic() < deadline
        time.sleep(0.005)
    r = rig.post()
    assert (r.status_code, r.get_json()) == (503, {"error": "busy"})
    rig.pool.release(held)
    waiter.join(5)


BAD_BODIES = [
    json.dumps({"speech_id": SID, "identity": "reuben", "extra": 1}),
    json.dumps({"speech_id": SID, "identity": "reuben", "text": "hi"}),
    json.dumps({"speech_id": SID, "identity": "reuben", "audio": "AAAA"}),
    json.dumps({"speech_id": SID.upper(), "identity": "reuben"}),
    json.dumps({"speech_id": SID[:31], "identity": "reuben"}),
    json.dumps({"speech_id": SID, "identity": "nobody"}),
    json.dumps({"speech_id": SID, "identity": "reuben", "pad": "x" * 1100}),
    "not json",
    json.dumps([SID, "reuben"]),
]


@pytest.mark.parametrize("body", BAD_BODIES)
def test_body_rules(body):
    r = stub_app("ok").post("/v1/stream", data=body, headers=HDR)
    assert r.status_code == 400


def test_body_over_limit_is_exactly_1025_bytes():
    pad = 1025 - len(json.dumps({"speech_id": SID, "identity": "reuben", "p": ""}))
    body = json.dumps({"speech_id": SID, "identity": "reuben", "p": "x" * pad})
    assert len(body) == 1025
    assert stub_app("ok").post("/v1/stream", data=body, headers=HDR).status_code == 400


def test_no_route_accepts_text_or_audio():
    app = create_app(StubPool(), {}, KEY, lambda: None)
    rules = {(r.rule, tuple(sorted(r.methods - {"HEAD", "OPTIONS"})))
             for r in app.url_map.iter_rules()}
    assert rules == {("/healthz", ("GET",)), ("/v1/stream", ("POST",)),
                     ("/v1/idle", ("GET",))}


def test_stream_framing_init_first_end_marker(make_rig):
    rig = make_rig(scripts=[FakePcm(1.0)])
    r = rig.post()
    assert r.status_code == 200
    assert r.headers["Content-Type"] == "application/octet-stream"
    assert r.headers["X-Video-Format"] == "fmp4_framed"
    assert r.headers["X-Chunk-Ms"] == "1000"
    assert r.headers["X-Video-Mime"] == MIME
    assert r.headers["Cache-Control"] == "no-store"
    data = b"".join(r.response)
    r.close()
    assert data[-4:] == b"\x00\x00\x00\x00"
    frames = parse(data)
    assert frames[0] == b"INIT"
    assert len(frames) >= 2 and all(f == b"FRAG" for f in frames[1:])
    assert rig.kills == []


def test_failure_before_media_is_json_500(make_rig):
    rig = make_rig(scripts=[FakePcm(error="gone"), FakePcm(1.0)])
    t0 = time.monotonic()
    r = rig.post()
    assert time.monotonic() - t0 < 2
    assert r.status_code == 500
    assert r.get_json() == {"error": "failed"}
    assert rig.kills == []
    r2 = rig.post()
    data = b"".join(r2.response)
    r2.close()
    assert r2.status_code == 200 and data[-4:] == b"\x00" * 4
    assert rig.kills == [] and len(rig.spawned) == 1


def test_failure_after_media_has_no_end_marker(make_rig):
    rig = make_rig(model_factory=lambda env: FakeModel(fail_at=1), scripts=[FakePcm(3.0)])
    r = rig.post()
    assert r.status_code == 200
    data = b"".join(r.response)
    r.close()
    assert data[-4:] != b"\x00" * 4
    assert parse(data + b"\x00" * 4)[0] == b"INIT"
    assert rig.kills == []


def test_two_streams_back_to_back_on_one_slot(make_rig):
    rig = make_rig(n=1, scripts=[FakePcm(1.0), FakePcm(1.0)])
    datas = []
    for _ in range(2):
        r = rig.post()
        assert r.status_code == 200
        datas.append(b"".join(r.response))
        r.close()
    for d in datas:
        assert d[-4:] == b"\x00" * 4
        fr = parse(d)
        assert fr[0] == b"INIT" and fr.count(b"INIT") == 1
    assert datas[0] == datas[1]
    assert rig.kills == []


def _open_and_read_two(rig):
    r = rig.post()
    assert r.status_code == 200
    it = iter(r.response)
    next(it)
    next(it)
    return r


def test_feeder_stopped_before_release(make_rig):
    rig = make_rig(n=1, scripts=[FakePcm(3.0, hold=True)])
    r = _open_and_read_two(rig)
    r.close()
    slot = rig.pool.acquire(timeout=2)
    assert slot is not None
    assert len(rig.seen) == 1 and not rig.seen[0].is_alive()
    rig.pool.release(slot)


def test_disconnect_frees_slot_within_one_fragment(make_rig):
    rig = make_rig(n=1, scripts=[FakePcm(3.0, hold=True)])
    r = _open_and_read_two(rig)
    r.close()
    slot = rig.pool.acquire(timeout=2)
    assert slot is not None
    rig.pool.release(slot)
    assert rig.kills == []


def test_idle_route(tmp_path):
    idle = tmp_path / "idle.mp4"
    idle.write_bytes(b"synthetic-idle")
    ids = {"a": Identity("a", "src.png", idle), "b": Identity("b", "src.png", None)}
    c = create_app(StubPool(), ids, KEY, lambda: None).test_client()
    assert c.get("/v1/idle?identity=a").status_code == 401
    r = c.get("/v1/idle?identity=nobody", headers=HDR)
    assert (r.status_code, r.get_json()) == (404, {"error": "unknown"})
    r = c.get("/v1/idle?identity=b", headers=HDR)
    assert (r.status_code, r.get_json()) == (404, {"error": "no_idle"})
    r = c.get("/v1/idle?identity=a", headers=HDR)
    assert r.status_code == 200 and r.data == b"synthetic-idle"
    assert r.headers["Content-Type"] == "video/mp4"


def test_logs_never_contain_id_audio_or_key(make_rig, caplog):
    caplog.set_level(logging.DEBUG)
    rig = make_rig(scripts=[FakePcm(1.0), FakePcm(error="gone")])
    r = rig.post()
    b"".join(r.response)
    r.close()
    rig.post()
    assert "stream status=200" in caplog.text and "stream status=500" in caplog.text
    assert SID not in caplog.text and KEY not in caplog.text and "reuben" not in caplog.text


def good_env(tmp_path):
    (tmp_path / "key").write_text(KEY * 2)
    d = tmp_path / "ids" / "reuben"
    d.mkdir(parents=True)
    (d / "source.png").write_bytes(b"synthetic")
    digest = hashlib.sha256(b"synthetic").hexdigest()
    (d / "SHA256SUMS").write_text(f"{digest}  source.png\n")
    (tmp_path / "fp").write_text(hashlib.sha256(b"fp").hexdigest())
    return {
        "VIDEO_KEY_FILE": str(tmp_path / "key"),
        "IDENTITY_DIR": str(tmp_path / "ids"),
        "VIDEO_SLOTS": "1",
        "VIDEO_MODEL": "flashhead-lite",
        "ASK_PCM_URL": "https://ask.test:8443/video-pcm",
        "ASK_PCM_FINGERPRINT_FILE": str(tmp_path / "fp"),
        "HF_HUB_OFFLINE": "1",
        "CUDA_VISIBLE_DEVICES": "0",
    }


def _drop(name):
    return lambda env, tp: env.pop(name)


def _set(name, value):
    return lambda env, tp: env.__setitem__(name, value)


def _short_key(env, tp):
    (tp / "key").write_text("short")


def _no_identity(env, tp):
    env["IDENTITY_DIR"] = str(tp / "empty")
    (tp / "empty").mkdir()


REFUSALS = [
    (_drop("VIDEO_KEY_FILE"), {}, "VIDEO_KEY_FILE is not set or not a file"),
    (_set("VIDEO_KEY_FILE", "/nonexistent-key-file"), {},
     "VIDEO_KEY_FILE is not set or not a file"),
    (_short_key, {}, "VIDEO_KEY_FILE contents are too short"),
    (_no_identity, {}, "IDENTITY_DIR holds no valid identity"),
    (_set("VIDEO_SLOTS", "4"), {}, "VIDEO_SLOTS must be 1, 2 or 3"),
    (_set("VIDEO_MODEL", "flashhead-pro"), {}, "VIDEO_MODEL must be one of flashhead-lite"),
    (_set("ASK_PCM_URL", "http://ask.test:8443/video-pcm"), {},
     "ASK_PCM_URL must match https://<host>:8443/video-pcm"),
    (_drop("ASK_PCM_FINGERPRINT_FILE"), {}, "ASK_PCM_FINGERPRINT_FILE is missing or invalid"),
    (_drop("HF_HUB_OFFLINE"), {}, "HF_HUB_OFFLINE must be 1"),
    (_set("FLASHHEAD_LOSSY_ACCEL", "1"), {}, "FLASHHEAD_LOSSY_ACCEL must not be set"),
    (_set("FLASHHEAD_LOSSY_ACCEL", ""), {}, "FLASHHEAD_LOSSY_ACCEL must not be set"),
    (_set("CUDA_VISIBLE_DEVICES", "0,1"), {},
     "CUDA_VISIBLE_DEVICES must be exactly one numeric GPU index"),
    (_set("CUDA_VISIBLE_DEVICES", "a"), {},
     "CUDA_VISIBLE_DEVICES must be exactly one numeric GPU index"),
    (lambda env, tp: None, {"gpu_count": lambda: 2}, "exactly one visible GPU is required"),
]


@pytest.mark.parametrize("mutate,kwargs,message", REFUSALS)
def test_build_refusals(tmp_path, mutate, kwargs, message):
    env = good_env(tmp_path)
    mutate(env, tmp_path)
    kwargs = {"gpu_count": lambda: 1, "start_process": pytest.fail, **kwargs}
    with pytest.raises(RuntimeError) as e:
        build(env, **kwargs)
    assert str(e.value) == message


def test_build_succeeds_with_good_env(tmp_path):
    env = good_env(tmp_path)
    kills = []

    def start_process(index):
        p = ThreadProc(index, lambda e: FakeModel(), kills)
        p.thread.start()
        return p, p.jobs_s, p.out_r

    app = build(env, gpu_count=lambda: 1, start_process=start_process)
    assert app.test_client().get("/healthz").status_code in (200, 503)
