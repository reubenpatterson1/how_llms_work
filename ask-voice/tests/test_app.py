import io, json, logging, threading, time, wave
import pytest
from voice_service.app import build, check_gpu, create_app
from voice_service.engine import StubEngine
from voice_service.registry import Voice

KEY = "SENTINEL_VOICE_KEY_0000000000000000000000"
B = {"text": "Hello there, learners.", "voice": "reuben", "style": "teacher_warm"}

def mk(tmp_path, ready=True, engine=None):
    ev = threading.Event()
    if ready: ev.set()
    eng = engine or StubEngine()
    return create_app(eng, {"reuben": Voice("reuben", tmp_path / "ref.wav", "Ref words.")}, KEY, ev).test_client(), eng

def post(c, body=B, key=KEY, raw=None):
    h = {"X-Voice-Key": key} if key else {}
    if raw is not None:
        return c.post("/v1/render", headers=h, data=raw, content_type="application/json")
    return c.post("/v1/render", headers=h, json=body)

def test_healthz(tmp_path):
    c, _ = mk(tmp_path); r = c.get("/healthz"); assert (r.status_code, r.data) == (200, b"ok")
    c, _ = mk(tmp_path, ready=False); r = c.get("/healthz"); assert (r.status_code, r.get_json()) == (503, {"error": "not_ready"})

def test_key_first(tmp_path):
    c, eng = mk(tmp_path)
    for key in [None, "wrong"]:
        r = post(c, {"bad": 1}, key=key); assert (r.status_code, r.get_json()) == (401, {"error": "unauthorized"})
    assert eng.calls == []

@pytest.mark.parametrize("body", [{}, {**B, "text": ""}, {**B, "text": "   "}, {**B, "text": "x" * 401}, {**B, "text": 5},
                                  {**B, "voice": "other"}, {**B, "style": "loud"}, {**B, "extra": 1}, [1]])
def test_validation(tmp_path, body):
    c, _ = mk(tmp_path); r = post(c, body); assert (r.status_code, r.get_json()) == (400, {"error": "bad_request"})

def test_body_cap_and_limit_edge(tmp_path):
    c, _ = mk(tmp_path)
    assert post(c, raw=b"{" + b" " * 4100 + b"}").status_code == 400
    assert post(c, {**B, "text": "x" * 400}).status_code == 200

def test_not_ready_after_validation(tmp_path):
    c, _ = mk(tmp_path, ready=False)
    assert post(c, {**B, "text": ""}).status_code == 400
    r = post(c); assert (r.status_code, r.get_json()) == (503, {"error": "not_ready"})

def test_busy_under_held_lock(tmp_path):
    eng = StubEngine(); eng.hold = threading.Event(); c, _ = mk(tmp_path, engine=eng)
    held = []
    t = threading.Thread(target=lambda: held.append(post(c)))
    try:
        t.start()
        deadline = time.monotonic() + 5
        while not eng.calls:
            assert time.monotonic() < deadline, "held request never reached the engine"
        r = post(c)
        assert (r.status_code, r.get_json()) == (503, {"error": "busy"})
    finally:
        eng.hold.set(); t.join()
    assert held[0].status_code == 200

def test_deeply_nested_json_is_bad_request(tmp_path, caplog):
    caplog.set_level(logging.INFO); c, _ = mk(tmp_path)
    r = post(c, raw=b"[" * 2040 + b"]" * 2040)
    assert (r.status_code, r.get_json()) == (400, {"error": "bad_request"}) and caplog.text.count("render status=") == 1

def test_over_limit_body_is_400(tmp_path):
    c, eng = mk(tmp_path)
    r = post(c, raw=b'{"text": "' + b"a" * 5000 + b'"}')
    assert (r.status_code, r.get_json()) == (400, {"error": "bad_request"}) and eng.calls == []
    r = c.post("/v1/render", headers={"X-Voice-Key": KEY}, data=io.BytesIO(b"x" * 5000), content_type="application/json", buffered=False)
    assert r.status_code == 400

def test_wav_and_headers(tmp_path):
    c, _ = mk(tmp_path); r = post(c)
    w = wave.open(io.BytesIO(r.data))
    n = len(B["text"]) * 240
    assert (r.status_code, r.mimetype, w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) == (200, "audio/wav", 1, 2, 24000, n)
    assert r.headers["X-Audio-Seconds"] == f"{n / 24000:.3f}" and int(r.headers["X-Render-Ms"]) >= 0 and r.headers["Cache-Control"] == "no-store"

def test_respelling_and_style(tmp_path):
    c, eng = mk(tmp_path); post(c, {**B, "text": "Use JSON with vLLM."})
    assert eng.calls[-1][0] == "Use jay-son with V L L M." and eng.calls[-1][2].startswith("Speak warmly and expressively")

def test_failure_releases_lock(tmp_path):
    eng = StubEngine(); eng.fail = True; c, _ = mk(tmp_path, engine=eng)
    r = post(c); assert (r.status_code, r.get_json()) == (500, {"error": "failed"})
    eng.fail = False; assert post(c).status_code == 200

def test_logs_never_hold_text_or_key(tmp_path, caplog, capsys):
    caplog.set_level(logging.INFO); c, _ = mk(tmp_path)
    post(c, {**B, "text": "TOPSECRET-SPOKEN-TEXT words"}); post(c, {**B, "text": "TOPSECRET-SPOKEN-TEXT"}, key="wrong")
    text = caplog.text + "".join(capsys.readouterr())
    assert "TOPSECRET" not in text and KEY not in text and text.count("render status=") == 2

@pytest.mark.parametrize("env,count,ok", [({"CUDA_VISIBLE_DEVICES": "2"}, 1, True), ({}, 1, False), ({"CUDA_VISIBLE_DEVICES": ""}, 1, False),
    ({"CUDA_VISIBLE_DEVICES": "2,3"}, 1, False), ({"CUDA_VISIBLE_DEVICES": "GPU-abc"}, 1, False), ({"CUDA_VISIBLE_DEVICES": "2"}, 2, False)])
def test_check_gpu(env, count, ok):
    if ok: check_gpu(env, lambda: count)
    else:
        with pytest.raises(RuntimeError): check_gpu(env, lambda: count)

def _env(tmp_path, key=KEY):
    (tmp_path / "v" / "reuben").mkdir(parents=True, exist_ok=True)
    (tmp_path / "v" / "reuben" / "ref.wav").write_bytes(b"x"); (tmp_path / "v" / "reuben" / "ref.txt").write_text("Ref words.")
    (tmp_path / "k").write_text(key + "\n")
    return {"CUDA_VISIBLE_DEVICES": "2", "VOICE_DIR": str(tmp_path / "v"), "VOICE_KEY_FILE": str(tmp_path / "k"), "VOICE_MODEL_REVISION": "a" * 40}

def test_build(tmp_path):
    eng = StubEngine(); app = build(_env(tmp_path), engine=eng, device_count=lambda: 1, spawn=lambda f: f())
    assert eng.loaded and app.test_client().get("/healthz").status_code == 200
    for bad in [{"VOICE_KEY_FILE": str(tmp_path / "missing")}, {"VOICE_MODEL_REVISION": "abc"}, {"VOICE_DIR": str(tmp_path / "none")}]:
        with pytest.raises(RuntimeError): build({**_env(tmp_path / "x"), **bad}, engine=StubEngine(), device_count=lambda: 1, spawn=lambda f: f())
    with pytest.raises(RuntimeError) as e: build(_env(tmp_path / "y", key="SHORTKEY-SENTINEL"), engine=StubEngine(), device_count=lambda: 1, spawn=lambda f: f())
    assert "SHORTKEY-SENTINEL" not in str(e.value)

class Boom(StubEngine):
    def load(self): raise RuntimeError("boom")

def test_load_failure_logs_type_only(tmp_path, caplog):
    class Leaky(StubEngine):
        def load(self): raise RuntimeError("LEAKY-DETAIL")
    caplog.set_level(logging.INFO)
    build(_env(tmp_path), engine=Leaky(), device_count=lambda: 1, spawn=lambda f: f(), on_load_error=lambda: None)
    assert "model load failed" in caplog.text and "RuntimeError" in caplog.text and "LEAKY-DETAIL" not in caplog.text

def test_load_failure_exits(tmp_path):
    hit = []
    app = build(_env(tmp_path), engine=Boom(), device_count=lambda: 1, spawn=lambda f: f(), on_load_error=lambda: hit.append(1))
    assert hit == [1] and app.test_client().get("/healthz").status_code == 503

def test_heavy_imports_are_lazy():
    import subprocess, sys
    code = "import sys\nfor m in ('torch','faster_qwen3_tts','transformers'): sys.modules[m] = None\nimport voice_service.app, voice_service.engine"
    from pathlib import Path
    r = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
