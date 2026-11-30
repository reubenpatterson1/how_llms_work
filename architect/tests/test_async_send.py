import time
import uuid

import pytest

from architect import webapp
from architect.webapp import app

OLD_KEYS = {
    "updates", "ambiguities", "method", "fallback_reason", "next_question",
    "is_complete", "density_score", "constraint_quality", "channels", "phase",
    "completion_threshold",
}


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


@pytest.fixture(autouse=True)
def clean_jobs():
    webapp._send_jobs.clear()
    webapp._send_running_by_sid.clear()
    yield
    webapp._send_jobs.clear()
    webapp._send_running_by_sid.clear()


@pytest.fixture
def fake_send(monkeypatch):
    def fake(sid, msg):
        time.sleep(1.5)
        return {"echo": msg, "density_score": 0.5}
    monkeypatch.setattr(webapp, "_process_send", fake)


def wait(client, job_id, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        body = client.get(f"/api/send/status?job={job_id}").get_json()
        if body["state"] != "running":
            return body
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def _sid():
    return "t-" + uuid.uuid4().hex


def test_send_returns_202_fast_and_transitions(client, fake_send):
    sid = _sid()
    t0 = time.time()
    r = client.post("/api/send", json={"message": "hi", "sid": sid})
    assert time.time() - t0 < 1.0
    assert r.status_code == 202
    body = r.get_json()
    assert body["sid"] == sid and body["job_id"]
    first = client.get(f"/api/send/status?job={body['job_id']}").get_json()
    assert first["state"] == "running"
    final = wait(client, body["job_id"])
    assert final["state"] == "done"
    assert final["result"] == {"echo": "hi", "density_score": 0.5}
    assert final["elapsed_s"] >= 1.4


def test_send_empty_message_400(client, fake_send):
    r = client.post("/api/send", json={"message": "  ", "sid": _sid()})
    assert r.status_code == 400
    assert r.get_json() == {"error": "Empty message"}
    assert webapp._send_jobs == {}


def test_error_path(client, monkeypatch):
    def boom(sid, msg):
        raise RuntimeError("boom")
    monkeypatch.setattr(webapp, "_process_send", boom)
    sid = _sid()
    r = client.post("/api/send", json={"message": "hi", "sid": sid})
    final = wait(client, r.get_json()["job_id"])
    assert final["state"] == "error"
    assert "RuntimeError: boom" in final["error"]
    assert sid not in webapp._send_running_by_sid


def test_second_send_while_running_409(client, fake_send):
    sid = _sid()
    first = client.post("/api/send", json={"message": "a", "sid": sid}).get_json()
    r = client.post("/api/send", json={"message": "b", "sid": sid})
    assert r.status_code == 409
    assert r.get_json()["job_id"] == first["job_id"]
    wait(client, first["job_id"])
    r2 = client.post("/api/send", json={"message": "c", "sid": sid})
    assert r2.status_code == 202
    wait(client, r2.get_json()["job_id"])


def test_different_sids_run_concurrently(client, fake_send):
    r1 = client.post("/api/send", json={"message": "a", "sid": _sid()})
    r2 = client.post("/api/send", json={"message": "b", "sid": _sid()})
    assert r1.status_code == 202 and r2.status_code == 202
    wait(client, r1.get_json()["job_id"])
    wait(client, r2.get_json()["job_id"])


def test_status_unknown_job_404(client):
    r = client.get("/api/send/status?job=nope")
    assert r.status_code == 404
    assert r.get_json()["state"] == "error"


def test_status_missing_param_400(client):
    r = client.get("/api/send/status")
    assert r.status_code == 400


def test_ttl_purges_finished_not_running(client):
    now = time.time()
    webapp._send_jobs["old"] = {"job_id": "old", "sid": "x", "state": "done", "result": {},
                                "error": None, "started": now - 2000, "finished": now - 1801}
    webapp._send_jobs["run"] = {"job_id": "run", "sid": "y", "state": "running", "result": None,
                                "error": None, "started": now - 9999, "finished": None}
    client.get("/api/send/status?job=run")
    assert "old" not in webapp._send_jobs
    assert "run" in webapp._send_jobs


def test_process_send_real_shape(monkeypatch):
    sid = _sid()
    state = webapp._get_state(sid)
    monkeypatch.setattr(state["judge"], "analyze", lambda msg: ([], [], "regex"))
    try:
        result = webapp._process_send(sid, "hello")
    finally:
        webapp._sessions.pop(sid, None)
    assert set(result.keys()) == OLD_KEYS
    assert result["method"] == "regex"


def test_stale_running_job_replaced(client, fake_send):
    sid = _sid()
    now = time.time()
    webapp._send_jobs["stale"] = {"job_id": "stale", "sid": sid, "state": "running", "result": None,
                                  "error": None, "started": now - 601, "finished": None}
    webapp._send_running_by_sid[sid] = "stale"
    r = client.post("/api/send", json={"message": "a", "sid": sid})
    assert r.status_code == 202
    assert webapp._send_jobs["stale"]["state"] == "error"
    wait(client, r.get_json()["job_id"])


def test_reset_mid_job_cancels(client, fake_send):
    sid = _sid()
    first = client.post("/api/send", json={"message": "a", "sid": sid}).get_json()
    assert client.post("/api/reset", json={"sid": sid}).status_code == 200
    st = client.get(f"/api/send/status?job={first['job_id']}")
    assert st.status_code == 200 and st.get_json()["state"] == "cancelled"
    r2 = client.post("/api/send", json={"message": "b", "sid": sid})
    assert r2.status_code == 202
    wait(client, r2.get_json()["job_id"])
    assert client.get(f"/api/send/status?job={first['job_id']}").get_json()["state"] == "cancelled"
