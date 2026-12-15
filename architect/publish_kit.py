"""Publish zip for the Ops_Training_Repo PR flow.

It holds one apps/<app>/ folder (workspace files, app.yaml, OWNER) and never any secret value.
"""

import io
import os
import re
import zipfile

from architect import deploy_kit
from architect.deployer import render_yaml

REPO_URL = "https://github.com/fubotv/Ops_Training_Repo"
IMAGE_PLACEHOLDER = "IMAGE_SET_BY_WORKFLOW"
LOGIN_RE = re.compile(r"[a-z0-9](?:[a-z0-9]|-(?=[a-z0-9])){0,38}")
HEALTH_RE = re.compile(r"/[A-Za-z0-9._~/-]{0,255}")
EMAIL_RE = re.compile(r"[a-z0-9](?:[a-z0-9._+-]{0,62}[a-z0-9])?@(?:fubo\.tv|fubotv\.net)")
PORT_MIN = 1024
PORT_MAX = 65535
MAX_INPUT = 100
ALLOWED_SECRET_ENV = ("OPENWEATHER_API_KEY",)
HOST_SUFFIX = "-training.tools.fubotv.net"
TEMPLATE_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "templates", "deploy_template.yaml"
)


class PublishError(ValueError):
    """A value destined for the publish zip failed validation."""


class PublishTooLarge(PublishError):
    """The app is too large to publish."""


class InvalidLogin(PublishError):
    def __init__(self):
        super().__init__(
            "Enter your GitHub username (letters, numbers and single hyphens, up to 39 characters)"
        )


class InvalidEmail(PublishError):
    def __init__(self):
        super().__init__("Enter your fubo email address (ending in @fubo.tv or @fubotv.net)")


def app_name_for_run(run_id: str) -> str:
    return "app-" + run_id[:6]


def normalize_login(raw) -> str:
    if not isinstance(raw, str) or len(raw) > MAX_INPUT:
        raise InvalidLogin()
    login = raw.strip().lower()
    if not LOGIN_RE.fullmatch(login):
        raise InvalidLogin()
    return login


def normalize_email(raw) -> str:
    if not isinstance(raw, str) or len(raw) > MAX_INPUT:
        raise InvalidEmail()
    email = raw.strip().lower()
    if not EMAIL_RE.fullmatch(email):
        raise InvalidEmail()
    return email


def render_app_yaml(app_name: str, port: int, healthcheck_path: str, secret_env) -> str:
    if not (type(port) is int and PORT_MIN <= port <= PORT_MAX):
        raise PublishError(f"Cannot publish: the app's port {port} is outside 1024-65535.")
    if not isinstance(healthcheck_path, str) or not HEALTH_RE.fullmatch(healthcheck_path):
        raise PublishError("Cannot publish: could not find a usable health check route.")
    for name in secret_env:
        if name not in ALLOWED_SECRET_ENV:
            raise PublishError(
                f"This app needs the secret {name}, but the training repo only provides "
                "OPENWEATHER_API_KEY. Ask an instructor."
            )
    return render_yaml(
        TEMPLATE_PATH,
        name=app_name,
        namespace="training",
        image=IMAGE_PLACEHOLDER,
        port=port,
        host=app_name + HOST_SUFFIX,
        healthcheck_path=healthcheck_path,
        secret_env=["OPENWEATHER_API_KEY"] if secret_env else [],
    )


def build_publish_zip(
    run_id: str, workspace: str, login: str, port: int, healthcheck_path: str, secret_env
) -> bytes:
    login = normalize_login(login)
    if not isinstance(run_id, str) or not deploy_kit.RUN_ID_RE.fullmatch(run_id):
        raise PublishError("Cannot publish: invalid run id.")
    app = app_name_for_run(run_id)
    app_yaml = render_app_yaml(app, port, healthcheck_path, secret_env).encode("utf-8")
    owner = f"{login}\n".encode("utf-8")
    prefix = f"apps/{app}/"
    members = []
    total = len(app_yaml) + len(owner)
    for full, arc in deploy_kit.workspace_entries(workspace):
        rel = arc[len("ws/"):]
        if rel in ("OWNER", "app.yaml"):
            raise PublishError(
                f"Cannot publish: the workspace already has a top-level {rel} file."
            )
        with open(full, "rb") as f:
            data = f.read()
        try:
            data.decode("utf-8")
            is_text = True
        except UnicodeDecodeError:
            is_text = False
        if is_text and deploy_kit._looks_like_credential(data):
            raise PublishError(
                f"Cannot publish: a file looks like it contains a credential: {rel}"
            )
        mode = 0o755 if os.stat(full).st_mode & 0o111 else 0o644
        total += len(data)
        if total > deploy_kit.MAX_WORKSPACE_BYTES:
            raise PublishTooLarge("Cannot publish: the app is larger than 5 MiB.")
        members.append((prefix + rel, data, mode))
    members.append((prefix + "app.yaml", app_yaml, 0o644))
    members.append((prefix + "OWNER", owner, 0o644))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for arcname, data, mode in members:
            deploy_kit._zip_add(zf, arcname, data, mode)
    return buf.getvalue()
