"""Shared helpers for the Ops_Training_Repo tests (training_apps.py and friends)."""

import subprocess
import sys
from pathlib import Path

from architect.deployer import render_yaml

ROOT = Path(__file__).resolve().parents[2]
TOOL = str(ROOT / "ops-training-repo" / ".github" / "scripts" / "training" / "training_apps.py")
TEMPLATE = str(ROOT / "architect" / "templates" / "deploy_template.yaml")

APP = "app-3f9a1c"
SHA40 = "a" * 40
DIGEST = "sha256:" + "b" * 64
IMAGE = f"ghcr.io/fubotv/ops_training_repo/{APP}:{SHA40}@{DIGEST}"
SENTINEL = "SENTINEL_NOT_A_REAL_KEY_000"


def run_tool(*args, cwd):
    return subprocess.run(
        [sys.executable, TOOL, *args],
        cwd=cwd,
        text=True,
        capture_output=True,
        timeout=60,
    )


def app_yaml_text(name=APP, port=3000, health="/healthz", secret=True):
    return render_yaml(
        TEMPLATE,
        name,
        "training",
        "IMAGE_SET_BY_WORKFLOW",
        port,
        f"{name}-training.tools.fubotv.net",
        health,
        ["OPENWEATHER_API_KEY"] if secret else [],
    )


def make_app(parent, name=APP, owner="octo-cat\n", yaml_text=None, secret=True):
    folder = Path(parent) / name
    (folder / "src").mkdir(parents=True)
    (folder / "Dockerfile").write_text("FROM node:20-alpine\n")
    (folder / "OWNER").write_text(owner)
    if yaml_text is None:
        yaml_text = app_yaml_text(name=name, secret=secret)
    (folder / "app.yaml").write_text(yaml_text)
    (folder / ".env.example").write_text("OPENWEATHER_API_KEY=\n")
    (folder / "src" / "app-server.js").write_text("app.get('/healthz', h);\napp.listen(3000);\n")
    return folder


def git(repo, *args):
    r = subprocess.run(
        ["git", *args], cwd=repo, text=True, capture_output=True, check=True, timeout=60
    )
    return r.stdout


def init_repo(tmp_path):
    repo = Path(tmp_path)
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "test")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "commit.gpgsign", "false")
    (repo / "README.md").write_text("ops training\n")
    git(repo, "add", "--", "README.md")
    git(repo, "commit", "-m", "first")
    return repo


def commit_all(repo, msg):
    git(repo, "add", "--", ".")
    git(repo, "commit", "-m", msg)
    return git(repo, "rev-parse", "HEAD").strip()


def expected_application(app, port, health, needs_secret, image):
    spec = {
        "image": image,
        "replicas": 1,
        "resources": {"requests": {"cpu": "50m", "memory": "64Mi"}, "limits": {"memory": "128Mi"}},
        "ports": [{"name": "http", "containerPort": port}],
        "healthcheck": {"path": health, "portName": "http"},
    }
    if needs_secret:
        spec["env"] = [
            {
                "name": "OPENWEATHER_API_KEY",
                "valueFrom": {
                    "secretKeyRef": {
                        "name": f"{app}-openweather",
                        "key": "OPENWEATHER_API_KEY",
                        "optional": True,
                    }
                },
            }
        ]
    spec["ingress"] = {
        "enabled": True,
        "host": f"{app}-training.tools.fubotv.net",
        "path": "/",
        "portName": "http",
        "tls": {
            "certificateArn": "arn:aws:acm:us-east-1:650127479436:certificate/18d4217b-cfa1-4420-8710-269e7cf37f36"
        },
    }
    return {
        "apiVersion": "app.smo.tools.fubotv.net/v1alpha1",
        "kind": "Application",
        "metadata": {"name": app, "namespace": "training"},
        "spec": spec,
    }
