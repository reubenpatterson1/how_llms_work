"""Background jobs for POST /deploy/image-build and /deploy/image-push, polled via
GET /deploy/job/<job_id>. A synchronous push outlived the 60s proxy idle timeout."""

import os
import re
import threading
import time

import pytest

from architect import webapp
from architect.build_deploy_config import BuildDeployConfig
from architect.deployer import DeployError, EcrAuthError
from architect.webapp import app

IMAGE = "650127479436.dkr.ecr.us-east-1.amazonaws.com/architect-builds/app:abc123"
OTHER_IMAGE = "650127479436.dkr.ecr.us-east-1.amazonaws.com/architect-builds/app:def456"
STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


@pytest.fixture(autouse=True)
def clean_jobs(monkeypatch):
    webapp._deploy_jobs.clear()
    # Pin config so the push route doesn't depend on a host-local .build_deploy_config.json
    monkeypatch.setattr("architect.webapp._bdcfg.load", lambda *a, **kw: BuildDeployConfig())
    yield
    webapp._deploy_jobs.clear()


def wait(client, job_id, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        r = client.get(f"/deploy/job/{job_id}")
        assert r.status_code == 200
        body = r.get_json()
        if body["state"] != "running":
            return body
        time.sleep(0.02)
    raise AssertionError("job did not finish")


# ---- push ----

def test_image_push_returns_202_with_job_id(client, monkeypatch):
    monkeypatch.setattr("architect.deployer.docker_push", lambda image, region, registry: "pushed\n")
    r = client.post("/deploy/image-push", json={"image": IMAGE})
    assert r.status_code == 202
    body = r.get_json()
    assert set(body) == {"job_id"}
    assert re.fullmatch(r"[0-9a-f]{32}", body["job_id"])
    assert webapp._deploy_jobs[body["job_id"]]["kind"] == "push"
    wait(client, body["job_id"])


def test_image_push_poll_reaches_done_with_output(client, monkeypatch):
    calls = []

    def fake_push(image, region, registry):
        calls.append((image, region, registry))
        return "pushed\n"

    monkeypatch.setattr("architect.deployer.docker_push", fake_push)
    job_id = client.post("/deploy/image-push", json={"image": IMAGE}).get_json()["job_id"]
    assert wait(client, job_id) == {"state": "done", "output": "pushed\n"}
    cfg = BuildDeployConfig()
    assert calls == [(IMAGE, cfg.aws_region, cfg.ecr_registry)]


def test_image_push_running_state_shape(client, monkeypatch):
    release = threading.Event()

    def slow_push(image, region, registry):
        release.wait(5)
        return "pushed\n"

    monkeypatch.setattr("architect.deployer.docker_push", slow_push)
    job_id = client.post("/deploy/image-push", json={"image": IMAGE}).get_json()["job_id"]
    r = client.get(f"/deploy/job/{job_id}")
    assert r.status_code == 200
    assert r.get_json() == {"state": "running"}
    release.set()
    assert wait(client, job_id)["state"] == "done"


def test_image_push_deploy_error_reported(client, monkeypatch):
    def boom(image, region, registry):
        raise DeployError("docker push failed: manifest unknown")

    monkeypatch.setattr("architect.deployer.docker_push", boom)
    job_id = client.post("/deploy/image-push", json={"image": IMAGE}).get_json()["job_id"]
    assert wait(client, job_id) == {
        "state": "error", "error": "docker push failed: manifest unknown", "auth": False,
    }


def test_image_push_ecr_auth_error_sets_auth_flag(client, monkeypatch):
    def boom(image, region, registry):
        raise EcrAuthError("ECR auth missing or expired. Run: aws ecr get-login-password ...")

    monkeypatch.setattr("architect.deployer.docker_push", boom)
    job_id = client.post("/deploy/image-push", json={"image": IMAGE}).get_json()["job_id"]
    assert wait(client, job_id) == {
        "state": "error",
        "error": "ECR auth missing or expired. Run: aws ecr get-login-password ...",
        "auth": True,
    }


def test_image_push_unexpected_exception_reported(client, monkeypatch):
    def boom(image, region, registry):
        raise RuntimeError("boom")

    monkeypatch.setattr("architect.deployer.docker_push", boom)
    job_id = client.post("/deploy/image-push", json={"image": IMAGE}).get_json()["job_id"]
    assert wait(client, job_id) == {"state": "error", "error": "RuntimeError: boom", "auth": False}


def test_image_push_dedupes_while_running(client, monkeypatch):
    release = threading.Event()
    calls = []

    def slow_push(image, region, registry):
        calls.append(image)
        release.wait(5)
        return f"pushed {image}\n"

    monkeypatch.setattr("architect.deployer.docker_push", slow_push)
    first = client.post("/deploy/image-push", json={"image": IMAGE})
    second = client.post("/deploy/image-push", json={"image": IMAGE})
    other = client.post("/deploy/image-push", json={"image": OTHER_IMAGE})
    assert first.status_code == 202 and second.status_code == 202 and other.status_code == 202
    first_id = first.get_json()["job_id"]
    assert second.get_json()["job_id"] == first_id
    assert other.get_json()["job_id"] != first_id
    assert len(webapp._deploy_jobs) == 2
    release.set()
    assert wait(client, first_id) == {"state": "done", "output": f"pushed {IMAGE}\n"}
    wait(client, other.get_json()["job_id"])
    assert sorted(calls) == sorted([IMAGE, OTHER_IMAGE])
    # Once the first job has finished, the same image starts a new job.
    again = client.post("/deploy/image-push", json={"image": IMAGE}).get_json()["job_id"]
    assert again != first_id
    wait(client, again)


def test_image_push_missing_image_400(client):
    r = client.post("/deploy/image-push", json={})
    assert r.status_code == 400
    assert r.get_json() == {"error": "Missing image"}
    assert webapp._deploy_jobs == {}


# ---- build ----

def test_image_build_returns_202_and_reaches_done(client, tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    calls = []

    def fake_build(image, workspace):
        calls.append((image, workspace))
        return "built\n"

    monkeypatch.setattr("architect.webapp._workspace_path", lambda run_id: str(ws))
    monkeypatch.setattr("architect.deployer.docker_build", fake_build)
    r = client.post("/deploy/image-build", json={"run_id": "abc123def456", "image": IMAGE})
    assert r.status_code == 202
    body = r.get_json()
    assert set(body) == {"job_id"}
    assert re.fullmatch(r"[0-9a-f]{32}", body["job_id"])
    assert webapp._deploy_jobs[body["job_id"]]["kind"] == "build"
    assert wait(client, body["job_id"]) == {"state": "done", "output": "built\n"}
    assert calls == [(IMAGE, str(ws))]


def test_image_build_error_reported(client, tmp_path, monkeypatch):
    def boom(image, workspace):
        raise DeployError("docker build timed out after 900s")

    monkeypatch.setattr("architect.webapp._workspace_path", lambda run_id: str(tmp_path))
    monkeypatch.setattr("architect.deployer.docker_build", boom)
    job_id = client.post("/deploy/image-build", json={"run_id": "abc", "image": IMAGE}).get_json()["job_id"]
    assert wait(client, job_id) == {
        "state": "error", "error": "docker build timed out after 900s", "auth": False,
    }


def test_image_build_dedupes_while_running_and_is_separate_from_push(client, tmp_path, monkeypatch):
    release = threading.Event()

    def slow_build(image, workspace):
        release.wait(5)
        return "built\n"

    def slow_push(image, region, registry):
        release.wait(5)
        return "pushed\n"

    monkeypatch.setattr("architect.webapp._workspace_path", lambda run_id: str(tmp_path))
    monkeypatch.setattr("architect.deployer.docker_build", slow_build)
    monkeypatch.setattr("architect.deployer.docker_push", slow_push)
    first = client.post("/deploy/image-build", json={"run_id": "abc", "image": IMAGE}).get_json()["job_id"]
    second = client.post("/deploy/image-build", json={"run_id": "abc", "image": IMAGE}).get_json()["job_id"]
    push = client.post("/deploy/image-push", json={"image": IMAGE}).get_json()["job_id"]
    assert second == first
    assert push != first
    release.set()
    assert wait(client, first)["state"] == "done"
    assert wait(client, push)["state"] == "done"


def test_image_build_missing_fields_400(client):
    for payload in ({}, {"run_id": "abc"}, {"image": IMAGE}):
        r = client.post("/deploy/image-build", json=payload)
        assert r.status_code == 400
        assert r.get_json() == {"error": "Missing run_id or image"}
    assert webapp._deploy_jobs == {}


# ---- job status ----

def test_job_status_unknown_id_404(client):
    r = client.get("/deploy/job/nope")
    assert r.status_code == 404
    assert r.get_json() == {"error": "unknown job"}


def test_ttl_purges_finished_not_running(client):
    now = time.time()
    webapp._deploy_jobs["old"] = {
        "job_id": "old", "kind": "push", "image": IMAGE, "state": "done", "output": "x",
        "error": None, "auth": False, "started": now - 4000, "finished": now - 3601,
    }
    webapp._deploy_jobs["fresh"] = {
        "job_id": "fresh", "kind": "push", "image": OTHER_IMAGE, "state": "error", "output": None,
        "error": "e", "auth": False, "started": now - 100, "finished": now - 10,
    }
    webapp._deploy_jobs["run"] = {
        "job_id": "run", "kind": "build", "image": IMAGE, "state": "running", "output": None,
        "error": None, "auth": False, "started": now - 9999, "finished": None,
    }
    assert client.get("/deploy/job/run").get_json() == {"state": "running"}
    assert "old" not in webapp._deploy_jobs
    assert "fresh" in webapp._deploy_jobs
    assert "run" in webapp._deploy_jobs
    assert client.get("/deploy/job/old").status_code == 404


def test_thread_start_failure_marks_job_error_and_is_not_deduped(client, monkeypatch):
    monkeypatch.setattr("architect.deployer.docker_push", lambda image, region, registry: "pushed\n")

    class BrokenThread:
        def __init__(self, *a, **kw):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr("architect.webapp.threading.Thread", BrokenThread)
    job_id = client.post("/deploy/image-push", json={"image": IMAGE}).get_json()["job_id"]
    assert wait(client, job_id) == {
        "state": "error", "error": "could not start the background job", "auth": False,
    }
    second = client.post("/deploy/image-push", json={"image": IMAGE}).get_json()["job_id"]
    assert second != job_id


# ---- deploy.js contract (no JS runner in this repo: pin the strings) ----

def test_deploy_js_polls_jobs():
    js = open(os.path.join(STATIC, "deploy.js")).read()
    assert "async function runJob(path, payload)" in js
    assert "const JOB_POLL_MS = 2000;" in js
    assert "const JOB_LIMIT_MS = 20 * 60 * 1000;" in js
    assert "const JOB_HEARTBEAT_MS = 30000;" in js
    assert "/deploy/job/${encodeURIComponent(body.job_id)}" in js
    assert 'append("still working…");' in js
    assert '"timed out waiting for the server"' in js
    assert '"the server restarted; click retry"' in js
    assert "jr.status === 404" in js
    assert 'runJob("/deploy/image-build", {run_id: window.RUN_ID, image: imageTag})' in js
    assert 'runJob("/deploy/image-push", {image: imageTag})' in js
    # The old one-shot requests are gone.
    assert "`${window.PFX || \"\"}/deploy/image-build`" not in js
    assert "`${window.PFX || \"\"}/deploy/image-push`" not in js
    # Button labels and log lines are unchanged.
    for needle in ['"1. Building image…"', '"✓ 1. Image built"', '"1. Build Image (retry)"',
                   '"2. Pushing to ECR…"', '"✓ 2. Pushed to ECR"', '"2. Push to ECR (retry)"',
                   '"(image built)"', '"(pushed)"', "append(`ERROR: ${res.error}`);",
                   "append(`> docker build --platform linux/amd64 -t ${imageTag} <workspace>`);",
                   "append(`> docker push ${imageTag}`);"]:
        assert needle in js


# ---- apply ----

def _apply_post(client, host="h-training.tools.fubotv.net"):
    return client.post("/deploy/apply", json={"yaml": "a: b\n", "host": host, "healthcheck_path": "/healthz"})


def test_apply_job_done_carries_dict(client, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/kubectl")
    monkeypatch.setattr("architect.deployer.kubectl_apply", lambda p: "applied\n")
    monkeypatch.setattr("architect.deployer.poll_ingress", lambda url, **kw: 2.5)
    r = _apply_post(client)
    assert r.status_code == 202
    body = wait(client, r.get_json()["job_id"])
    assert "dns_note" in body["output"]
    body["output"].pop("dns_note")
    assert body == {"state": "done", "output": {
        "applied": "applied\n", "ingress_ready_after_s": 2.5, "url": "https://h-training.tools.fubotv.net/"}}


def test_apply_ingress_timeout_becomes_error(client, monkeypatch):
    from architect.deployer import IngressTimeout
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/kubectl")
    monkeypatch.setattr("architect.deployer.kubectl_apply", lambda p: "applied")
    def boom(url, **kw):
        raise IngressTimeout("ingress never became ready")
    monkeypatch.setattr("architect.deployer.poll_ingress", boom)
    body = wait(client, _apply_post(client).get_json()["job_id"])
    assert body["state"] == "error"
    assert body["error"] == "ingress never became ready"


def test_apply_removes_temp_yaml(client, monkeypatch):
    seen = []
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/kubectl")
    def fake_apply(p):
        assert os.path.exists(p)
        seen.append(p)
        return "applied"
    monkeypatch.setattr("architect.deployer.kubectl_apply", fake_apply)
    monkeypatch.setattr("architect.deployer.poll_ingress", lambda url, **kw: 1.0)
    wait(client, _apply_post(client).get_json()["job_id"])
    assert len(seen) == 1
    assert not os.path.exists(seen[0])


def test_apply_deduped_per_host_removes_second_temp_file(client, monkeypatch):
    import tempfile
    release = threading.Event()
    applied = []
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/kubectl")
    def fake_apply(p):
        applied.append(p)
        release.wait(5)
        return "applied"
    monkeypatch.setattr("architect.deployer.kubectl_apply", fake_apply)
    monkeypatch.setattr("architect.deployer.poll_ingress", lambda url, **kw: 1.0)
    created = []
    real_ntf = tempfile.NamedTemporaryFile
    def spy(*a, **kw):
        tf = real_ntf(*a, **kw)
        created.append(tf.name)
        return tf
    monkeypatch.setattr("tempfile.NamedTemporaryFile", spy)
    try:
        first = _apply_post(client).get_json()["job_id"]
        time.sleep(0.05)
        second = _apply_post(client).get_json()["job_id"]
        assert second == first
        assert len(created) == 2
        second_path = [c for c in created if c not in applied][0]
        assert not os.path.exists(second_path)
    finally:
        release.set()
    wait(client, first)
    assert not os.path.exists(applied[0])


def _apply_and_poll_setup(monkeypatch, yaml_text):
    import tempfile
    calls = []
    f = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False)
    f.write(yaml_text)
    f.close()
    monkeypatch.setattr("architect.deployer.kubectl_apply", lambda p: "applied")
    monkeypatch.setattr("architect.deployer.poll_ingress",
                        lambda *a, **kw: calls.append(("poll_ingress", a, kw)) or 1.0)
    monkeypatch.setattr("architect.deployer.poll_ingress_via_alb",
                        lambda *a, **kw: calls.append(("via_alb", a, kw)) or 2.0)
    return f.name, calls


def test_apply_and_poll_uses_alb_for_valid_name(monkeypatch):
    path, calls = _apply_and_poll_setup(
        monkeypatch, "metadata:\n  name: app-abc123\n  namespace: training\n")
    webapp._apply_and_poll(path, "h.example.com", "/healthz")
    assert calls == [("via_alb", ("app-abc123", "training", "h.example.com", "/healthz"),
                      {"timeout_s": 300})]
    assert not os.path.exists(path)


def test_apply_and_poll_falls_back_for_bad_name(monkeypatch):
    path, calls = _apply_and_poll_setup(monkeypatch, "metadata:\n  name: 'Bad Name!'\n")
    webapp._apply_and_poll(path, "h.example.com", "/healthz")
    assert calls == [("poll_ingress", ("https://h.example.com/healthz",), {"timeout_s": 300})]
    assert not os.path.exists(path)
