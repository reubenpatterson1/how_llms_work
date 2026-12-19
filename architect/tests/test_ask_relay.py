"""Tests for the /api/ask/<name> relay to the ask service."""

import os
import stat
from types import SimpleNamespace

import pytest
import requests

from architect.webapp import app


class _Calls:
    """Recorder standing in for requests.request."""

    def __init__(self):
        self.count = 0
        self.last = None
        self._reply = None
        self._exc = None

    def reply(self, status, body, content_type, headers=None):
        self._exc = None
        self._reply = SimpleNamespace(
            status_code=status, content=body,
            headers=headers if headers is not None else {"Content-Type": content_type},
        )

    def raises(self, exc):
        self._exc = exc

    def __call__(self, method, url, params=None, data=None, headers=None, timeout=None, verify=None,
                 allow_redirects=True):
        self.count += 1
        self.last = SimpleNamespace(
            method=method, url=url, params=params, data=data,
            headers=headers, timeout=timeout, verify=verify,
            allow_redirects=allow_redirects,
        )
        if self._exc is not None:
            raise self._exc
        return self._reply


@pytest.fixture
def client():
    return app.test_client()


@pytest.fixture
def calls(monkeypatch):
    rec = _Calls()
    monkeypatch.setattr("architect.ask_relay.requests.request", rec)
    return rec


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("ASK_SERVICE_URL", "https://box.test:8443/")
    monkeypatch.setenv("ASK_SERVICE_KEY", "SERVICE-KEY-123")
    monkeypatch.setenv("ASK_SERVICE_CERT_PEM", "PEM-TEXT")


def test_404_without_settings(client, monkeypatch, calls):
    for k in ["ASK_SERVICE_URL", "ASK_SERVICE_KEY", "ASK_SERVICE_CERT_PEM"]:
        monkeypatch.delenv(k, raising=False)
    assert client.get("/api/ask/me?module=part4").status_code == 404
    monkeypatch.setenv("ASK_SERVICE_URL", "https://box.test:8443")
    monkeypatch.setenv("ASK_SERVICE_KEY", "")
    assert client.get("/api/ask/healthz").status_code == 404
    assert calls.count == 0


def test_me_relayed(client, env, calls):
    calls.reply(200, b'{"allowed": true}', "application/json")
    r = client.get(
        "/api/ask/me?module=part4",
        headers={"X-Ask-Invite": "CODE", "Cookie": "a=b", "Authorization": "Basic zzz"},
    )
    assert r.status_code == 200
    assert r.get_json() == {"allowed": True}
    assert r.headers["Cache-Control"] == "no-store"
    c = calls.last
    assert (c.method, c.url, dict(c.params), c.timeout) == (
        "GET", "https://box.test:8443/me", {"module": "part4"}, (3, 5),
    )
    assert c.headers == {"X-Ask-Key": "SERVICE-KEY-123", "X-Ask-Invite": "CODE"}
    assert open(c.verify).read() == "PEM-TEXT"


def test_me_is_quiet_when_the_box_fails(client, env, calls):
    calls.raises(requests.ConnectionError("no"))
    r = client.get("/api/ask/me?module=part4", headers={"X-Ask-Invite": "CODE"})
    assert (r.status_code, r.get_json()) == (200, {"allowed": False})
    calls.reply(401, b'{"error": "unauthorized"}', "application/json")
    r = client.get("/api/ask/me?module=part4")
    assert (r.status_code, r.get_json()) == (200, {"allowed": False})


def test_healthz_relayed(client, env, calls):
    calls.reply(200, b"ok", "text/plain")
    r = client.get("/api/ask/healthz")
    assert (r.status_code, r.data) == (200, b"ok")
    calls.raises(requests.Timeout("slow"))
    r = client.get("/api/ask/healthz")
    assert (r.status_code, r.get_json()) == (502, {"error": "failed"})


def test_post_body_and_headers(client, env, calls):
    calls.reply(200, b"{}", "application/json")
    client.post(
        "/api/ask/transcribe?module=part4",
        data=b"abc",
        headers={
            "Content-Type": "audio/webm;codecs=opus",
            "X-Ask-Invite": "CODE",
            "X-Requested-With": "ask-instructor",
        },
    )
    c = calls.last
    assert (c.method, c.url, c.data) == ("POST", "https://box.test:8443/transcribe", b"abc")
    assert c.headers == {
        "X-Ask-Key": "SERVICE-KEY-123",
        "Content-Type": "audio/webm;codecs=opus",
        "X-Ask-Invite": "CODE",
        "X-Requested-With": "ask-instructor",
    }


def test_only_listed_calls(client, env, calls):
    for method, name in [
        ("get", "answer"), ("get", "transcribe"), ("post", "me"), ("post", "log"),
        ("post", "healthz"), ("get", "admin"), ("delete", "answer"), ("post", "speech"),
    ]:
        assert getattr(client, method)(f"/api/ask/{name}").status_code in (404, 405)
    assert calls.count == 0


def test_status_and_body_passed_through(client, env, calls):
    calls.reply(429, b'{"error": "busy"}', "application/json")
    r = client.post("/api/ask/answer", json={})
    assert (r.status_code, r.get_json()) == (429, {"error": "busy"})
    calls.reply(204, b"", "application/json")
    assert client.post("/api/ask/feedback", json={}).status_code == 204


def test_too_big(client, env, calls):
    r = client.post(
        "/api/ask/transcribe", data=b"x" * 2_097_153, headers={"Content-Type": "audio/webm"}
    )
    assert (r.status_code, r.get_json(), calls.count) == (413, {"error": "too_long"}, 0)


def test_box_down(client, env, calls):
    for exc in [requests.ConnectionError("no"), requests.Timeout("slow"), requests.exceptions.SSLError("cert")]:
        calls.raises(exc)
        r = client.post("/api/ask/answer", json={"question": "secret words"})
        assert (r.status_code, r.get_json()) == (502, {"error": "failed"})


def test_nothing_logged(client, env, calls, caplog, capsys):
    calls.reply(200, b'{"answer": "TOPSECRET-ANSWER"}', "application/json")
    client.post("/api/ask/answer", json={"question": "TOPSECRET-QUESTION"})
    text = caplog.text + "".join(capsys.readouterr())
    assert "TOPSECRET" not in text
    assert "SERVICE-KEY-123" not in text


def test_pem_file_recreated_when_deleted(client, env, calls):
    calls.reply(200, b"ok", "text/plain")
    client.get("/api/ask/healthz")
    os.remove(calls.last.verify)
    client.get("/api/ask/healthz")
    path = calls.last.verify
    assert os.path.exists(path)
    assert open(path).read() == "PEM-TEXT"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_pem_path_reused(client, env, calls):
    calls.reply(200, b"ok", "text/plain")
    client.get("/api/ask/healthz")
    first = calls.last.verify
    client.get("/api/ask/healthz")
    assert calls.last.verify == first


def test_oserror_is_handled(client, env, calls):
    calls.raises(OSError("no bundle"))
    r = client.get("/api/ask/healthz")
    assert (r.status_code, r.get_json()) == (502, {"error": "failed"})
    r = client.get("/api/ask/me?module=part4")
    assert (r.status_code, r.get_json()) == (200, {"allowed": False})


def test_any_upstream_exception_is_handled(client, env, calls):
    calls.raises(ValueError("bad"))
    r = client.get("/api/ask/healthz")
    assert (r.status_code, r.get_json()) == (502, {"error": "failed"})
    r = client.get("/api/ask/me?module=part4")
    assert (r.status_code, r.get_json()) == (200, {"allowed": False})


def test_settings_are_stripped(client, monkeypatch, calls):
    monkeypatch.setenv("ASK_SERVICE_URL", "https://box.test:8443/\n")
    monkeypatch.setenv("ASK_SERVICE_KEY", "SERVICE-KEY-123\n")
    monkeypatch.setenv("ASK_SERVICE_CERT_PEM", "PEM-TEXT")
    calls.reply(200, b"ok", "text/plain")
    client.get("/api/ask/healthz")
    assert calls.last.url == "https://box.test:8443/healthz"
    assert calls.last.headers["X-Ask-Key"] == "SERVICE-KEY-123"


def test_timeouts_by_route(client, env, calls):
    calls.reply(200, b"{}", "application/json")
    client.get("/api/ask/me?module=part4")
    assert calls.last.timeout == (3, 5)
    client.post("/api/ask/answer", data=b"{}")
    assert calls.last.timeout == (3, 60)
    client.post("/api/ask/transcribe?module=part4", data=b"abc")
    assert calls.last.timeout == (3, 60)
    for name, method in [("healthz", "get"), ("log", "get"), ("feedback", "post"), ("speech", "get"), ("video", "get")]:
        getattr(client, method)(f"/api/ask/{name}")
        assert calls.last.url.endswith("/" + name)
        assert calls.last.timeout == (3, 5)


def test_redirects_not_followed(client, env, calls):
    calls.reply(200, b"ok", "text/plain")
    client.get("/api/ask/healthz")
    assert calls.last.allow_redirects is False
    calls.reply(302, b"", "text/html")
    r = client.post("/api/ask/answer", json={})
    assert r.status_code == 302
    assert "Location" not in r.headers


def test_http_url_is_treated_as_unset(client, env, calls, monkeypatch):
    monkeypatch.setenv("ASK_SERVICE_URL", "http://box.test:8443")
    assert client.get("/api/ask/healthz").status_code == 404
    assert calls.count == 0


def test_no_store_and_only_content_type_passed_back(client, env, calls):
    calls.reply(200, b"{}", "application/json",
                headers={"Content-Type": "application/json", "Set-Cookie": "a=b", "X-Other": "1"})
    r = client.post("/api/ask/answer", json={})
    assert r.headers["Cache-Control"] == "no-store"
    assert "Set-Cookie" not in r.headers
    assert "X-Other" not in r.headers
    r = client.post("/api/ask/transcribe", data=b"x" * 2_097_153, headers={"Content-Type": "audio/webm"})
    assert (r.status_code, r.headers["Cache-Control"]) == (413, "no-store")
    calls.raises(requests.ConnectionError("no"))
    r = client.post("/api/ask/answer", json={})
    assert (r.status_code, r.headers["Cache-Control"]) == (502, "no-store")


def test_speech_relayed_binary_with_p(client, env, calls):
    pcm = bytes(range(256))
    calls.reply(200, pcm, "application/octet-stream")
    r = client.get("/api/ask/speech?id=abc&from=0&p=1", headers={"X-Ask-Invite": "CODE"})
    assert (r.status_code, r.data, r.headers["Content-Type"], r.headers["Cache-Control"]) == (200, pcm, "application/octet-stream", "no-store")
    assert (calls.last.method, calls.last.url, calls.last.timeout) == ("GET", "https://box.test:8443/speech", (3, 5))
    assert calls.last.params == [("id", "abc"), ("from", "0"), ("p", "1")] and calls.last.headers["X-Ask-Invite"] == "CODE"


def test_speech_status_and_gone_pass_through(client, env, calls):
    calls.reply(200, b'{"state": "ready", "samples": 48000, "rate": 24000, "audio_ms": 2000, "done": false}', "application/json")
    assert client.get("/api/ask/speech?id=abc").get_json() == {"state": "ready", "samples": 48000, "rate": 24000, "audio_ms": 2000, "done": False}
    calls.reply(404, b'{"error": "gone"}', "application/json")
    r = client.get("/api/ask/speech?id=abc&from=0"); assert (r.status_code, r.get_json()) == (404, {"error": "gone"})


def test_speech_slice_from_param_passes(client, env, calls):
    calls.reply(200, b"\x01\x00\x02\x00", "application/octet-stream")
    r = client.get("/api/ask/speech?id=abc&from=48000", headers={"X-Ask-Invite": "CODE"})
    assert (r.status_code, r.data, r.headers["Content-Type"], r.headers["Cache-Control"]) == (200, b"\x01\x00\x02\x00", "application/octet-stream", "no-store")
    assert calls.last.params == [("id", "abc"), ("from", "48000")]


def test_allowed_is_exact():
    from architect.ask_relay import ALLOWED
    assert ALLOWED == {"me": "GET", "log": "GET", "healthz": "GET", "transcribe": "POST", "answer": "POST",
                       "feedback": "POST", "speech": "GET", "video": "GET"}


def test_video_relayed_binary_byte_for_byte(client, env, calls):
    body = bytes(range(256)) * 400
    calls.reply(200, body, "video/mp4")
    r = client.get("/api/ask/video?id=abc&from=1&to=3",
                   headers={"X-Ask-Invite": "CODE", "X-Video-Key": "SENTINEL_NOT_A_REAL_KEY_000"})
    assert (r.status_code, r.data, r.headers["Content-Type"], r.headers["Cache-Control"]) == (200, body, "video/mp4", "no-store")
    c = calls.last
    assert (c.method, c.url, c.timeout, c.params) == ("GET", "https://box.test:8443/video", (3, 5), [("id", "abc"), ("from", "1"), ("to", "3")])
    assert c.headers == {"X-Ask-Key": "SERVICE-KEY-123", "X-Ask-Invite": "CODE"}


def test_video_status_markers_idle_and_gone_pass_through(client, env, calls):
    calls.reply(200, b'{"state": "pending", "chunks": 0, "chunk_ms": 1000, "mime": null, "done": false}', "application/json")
    r = client.get("/api/ask/video?id=abc&p=1&fb=wait")
    assert r.get_json() == {"state": "pending", "chunks": 0, "chunk_ms": 1000, "mime": None, "done": False}
    assert calls.last.params == [("id", "abc"), ("p", "1"), ("fb", "wait")]
    client.get("/api/ask/video?idle=1"); assert calls.last.params == [("idle", "1")]
    calls.reply(404, b'{"error": "gone"}', "application/json")
    r = client.get("/api/ask/video?id=abc&from=0&to=1"); assert (r.status_code, r.get_json()) == (404, {"error": "gone"})


def test_video_worst_case_body_passes(client, env, calls):
    body = b"\x00\x01" * (4 * 1024 * 1024)
    calls.reply(200, body, "video/mp4")
    r = client.get("/api/ask/video?id=abc&from=0&to=9")
    assert r.status_code == 200 and len(r.data) == 8 * 1024 * 1024 and r.data == body


def test_video_post_and_video_pcm_not_relayed(client, env, calls):
    for method, path in [("post", "/api/ask/video"), ("get", "/api/ask/video-pcm?id=abc&from=0"),
                         ("post", "/api/ask/video-pcm"), ("get", "/api/ask/video_pcm")]:
        assert getattr(client, method)(path, headers={"X-Video-Key": "SENTINEL_NOT_A_REAL_KEY_000"}).status_code == 404
    assert calls.count == 0
