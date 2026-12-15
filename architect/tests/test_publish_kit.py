"""Publish kit: apps/<app>/ publish zip, input normalizers, app.yaml rendering."""
import hashlib
import inspect
import io
import os
import shutil
import subprocess
import zipfile

import pytest
import yaml

from architect import deploy_kit, publish_kit
from architect.tests.ops_training_helpers import TEMPLATE, git, init_repo, run_tool
from architect.deployer import render_yaml

# ---- publish_kit ----

RUN = "abc123def456"
APP = "app-abc123"
P = "apps/app-abc123/"
LOGIN_MSG = "Enter your GitHub username (letters, numbers and single hyphens, up to 39 characters)"
EMAIL_MSG = "Enter your fubo email address (ending in @fubo.tv or @fubotv.net)"


@pytest.fixture
def pub_dir(tmp_path):
    d = tmp_path / "ws"
    (d / "src" / "__pycache__").mkdir(parents=True)
    (d / "Dockerfile").write_text("FROM node:20-alpine\n")
    (d / "package.json").write_text("{}\n")
    (d / ".env.example").write_text("OPENWEATHER_API_KEY=\n")
    (d / "src" / "app-server.js").write_text("app.get('/healthz', h);\napp.listen(3000);\n")
    (d / "start.sh").write_text("#!/bin/sh\n")
    os.chmod(d / "start.sh", 0o755)
    (d / ".env").write_text("OPENWEATHER_API_KEY=SENTINEL_NOT_A_REAL_KEY_000\n")
    (d / "_status.json").write_text("{}\n")
    (d / "_package.yaml").write_text("x: 1\n")
    (d / "src" / "__pycache__" / "x.pyc").write_bytes(b"\0")
    return d


def _zip(pub_dir, login="octo-cat", port=3000, hp="/healthz", secret=()):
    return publish_kit.build_publish_zip(RUN, str(pub_dir), login, port, hp, list(secret))


def test_app_name_for_run():
    assert publish_kit.app_name_for_run(RUN) == APP


@pytest.mark.parametrize("raw,out", [("octo-cat", "octo-cat"), ("Octo-Cat", "octo-cat"),
                                     ("  a1 ", "a1"), ("x" * 39, "x" * 39)])
def test_normalize_login_valid(raw, out):
    assert publish_kit.normalize_login(raw) == out


@pytest.mark.parametrize("raw", [None, 5, "", "-a", "a-", "a--b", "x" * 40, "a_b", "a.b", "é",
                                 "x" * 101, "<b>x</b>"])
def test_normalize_login_invalid(raw):
    with pytest.raises(publish_kit.InvalidLogin) as e:
        publish_kit.normalize_login(raw)
    assert str(e.value) == LOGIN_MSG


@pytest.mark.parametrize("raw,out", [("Alice@Fubo.TV", "alice@fubo.tv"),
                                     ("bob.smith+x@fubotv.net", "bob.smith+x@fubotv.net"),
                                     ("a" * 64 + "@fubo.tv", "a" * 64 + "@fubo.tv")])
def test_normalize_email_valid(raw, out):
    assert publish_kit.normalize_email(raw) == out


@pytest.mark.parametrize("raw", [None, "", "a@gmail.com", "a@fubo.tv.evil.com", "a@sub.fubo.tv",
                                 ".a@fubo.tv", "a.@fubo.tv", "a" * 65 + "@fubo.tv",
                                 "x" * 93 + "@fubo.tv", "a b@fubo.tv"])
def test_normalize_email_invalid(raw):
    with pytest.raises(publish_kit.InvalidEmail) as e:
        publish_kit.normalize_email(raw)
    assert str(e.value) == EMAIL_MSG


def test_render_app_yaml_matches_deploy_template():
    assert publish_kit.render_app_yaml(APP, 3000, "/healthz", ["OPENWEATHER_API_KEY"]) == render_yaml(
        TEMPLATE, name=APP, namespace="training", image="IMAGE_SET_BY_WORKFLOW", port=3000,
        host=f"{APP}-training.tools.fubotv.net", healthcheck_path="/healthz",
        secret_env=["OPENWEATHER_API_KEY"])


def test_render_app_yaml_dedupes_secret():
    doc = yaml.safe_load(publish_kit.render_app_yaml(APP, 3000, "/", ["OPENWEATHER_API_KEY"] * 2))
    assert len(doc["spec"]["env"]) == 1


@pytest.mark.parametrize("port", [0, 80, 1023, 65536])
def test_render_rejects_port(port):
    with pytest.raises(publish_kit.PublishError) as e:
        publish_kit.render_app_yaml(APP, port, "/", [])
    assert str(e.value) == f"Cannot publish: the app's port {port} is outside 1024-65535."


@pytest.mark.parametrize("hp", ["PORT", "", "/a b", "/" + "a" * 256, "/x?y"])
def test_render_rejects_health(hp):
    with pytest.raises(publish_kit.PublishError) as e:
        publish_kit.render_app_yaml(APP, 3000, hp, [])
    assert str(e.value) == "Cannot publish: could not find a usable health check route."


def test_render_rejects_secret():
    with pytest.raises(publish_kit.PublishError) as e:
        publish_kit.render_app_yaml(APP, 3000, "/", ["MY_SERVICE_KEY"])
    assert str(e.value) == ("This app needs the secret MY_SERVICE_KEY, but the training repo only "
                            "provides OPENWEATHER_API_KEY. Ask an instructor.")


def test_zip_layout_and_exclusions(pub_dir):
    names = zipfile.ZipFile(io.BytesIO(_zip(pub_dir))).namelist()
    assert sorted(names) == sorted(P + n for n in [".env.example", "Dockerfile", "package.json",
                                                   "src/app-server.js", "start.sh", "app.yaml",
                                                   "OWNER"])
    assert names[-2:] == [P + "app.yaml", P + "OWNER"]


def test_zip_modes(pub_dir):
    z = zipfile.ZipFile(io.BytesIO(_zip(pub_dir)))
    for i in z.infolist():
        expected = 0o755 if i.filename == P + "start.sh" else 0o644
        assert (i.external_attr >> 16) & 0o777 == expected, i.filename


def test_zip_owner_is_lowercased_login(pub_dir):
    z = zipfile.ZipFile(io.BytesIO(_zip(pub_dir, login="Octo-Cat")))
    assert z.read(P + "OWNER") == b"octo-cat\n"


def test_zip_has_no_email_parameter():
    assert not any("mail" in p for p in inspect.signature(publish_kit.build_publish_zip).parameters)


@pytest.mark.parametrize("name", ["OWNER", "app.yaml"])
def test_zip_rejects_top_level_owner_or_app_yaml(pub_dir, name):
    (pub_dir / name).write_text("x\n")
    with pytest.raises(publish_kit.PublishError) as e:
        _zip(pub_dir)
    assert name in str(e.value)
    (pub_dir / name).unlink()
    (pub_dir / "src" / name).write_text("x\n")
    assert P + "src/" + name in zipfile.ZipFile(io.BytesIO(_zip(pub_dir))).namelist()


def test_zip_size_counts_generated_files(pub_dir):
    used = sum(os.path.getsize(f) for f, _ in deploy_kit.workspace_entries(str(pub_dir)))
    (pub_dir / "pad.txt").write_text("z" * (deploy_kit.MAX_WORKSPACE_BYTES - 10 - used))
    assert sum(os.path.getsize(f) for f, _ in deploy_kit.workspace_entries(str(pub_dir))) \
        == deploy_kit.MAX_WORKSPACE_BYTES - 10
    with pytest.raises(publish_kit.PublishTooLarge):
        _zip(pub_dir)


def test_zip_credential_scan_does_not_echo(pub_dir):
    (pub_dir / "src" / "config.js").write_text("k = '" + "ab12" * 8 + "'\n")
    with pytest.raises(publish_kit.PublishError) as e:
        _zip(pub_dir)
    assert "src/config.js" in str(e.value)
    assert "ab12" * 8 not in str(e.value)


def test_zip_skips_workspace_symlinks(pub_dir):
    os.symlink("/etc/passwd", pub_dir / "src" / "evil")
    names = zipfile.ZipFile(io.BytesIO(_zip(pub_dir))).namelist()
    assert P + "src/evil" not in names


@pytest.mark.parametrize("secret", [[], ["OPENWEATHER_API_KEY"]], ids=["no-secret", "secret"])
def test_publish_zip_passes_validator(tmp_path, pub_dir, secret):
    (tmp_path / "repo").mkdir()
    repo = init_repo(tmp_path / "repo")
    base = git(repo, "rev-parse", "HEAD").strip()
    zipfile.ZipFile(io.BytesIO(_zip(pub_dir, secret=secret))).extractall(repo)
    r = run_tool("validate", "apps/app-abc123", "--base-ref", base, "--pr-author", "octo-cat",
                 cwd=repo)
    assert (r.returncode, r.stdout) == (0, "OK apps/app-abc123 owner=octo-cat\n")
    assert run_tool("field", "apps/app-abc123", "needs_secret", cwd=repo).stdout == (
        "yes\n" if secret else "no\n")


@pytest.mark.parametrize("run_id", ["../../etc/xx", "ABC123DEF456", "abc123def456\n", 123,
                                    "abc123def4567", "", None])
def test_zip_rejects_bad_run_id(pub_dir, run_id):
    with pytest.raises(publish_kit.PublishError) as e:
        publish_kit.build_publish_zip(run_id, str(pub_dir), "octo-cat", 3000, "/healthz", [])
    assert str(e.value) == "Cannot publish: invalid run id."


# ---- route ----

from flask import template_rendered  # noqa: E402

from architect import webapp as _webapp  # noqa: E402
from architect.build_deploy_config import BuildDeployConfig  # noqa: E402

PKG = (
    "metadata:\n  name: svc\n  total_components: 0\n  total_waves: 0\n  max_parallelism: 1\n"
    "spec:\n  tech_stack:\n    - \"Language: JavaScript (ES2022)\"\n"
    "    - \"Secret env var: OPENWEATHER_API_KEY (read it)\"\ndag: {}\n"
)
GOOD = {"run_id": RUN, "github_login": "Octo-Sentinel", "email": "Alice.Sentinel@Fubo.TV"}
RUN_ID_MSG = "Invalid run id: expected 12 lowercase hex characters"
NOT_OBJ_MSG = "Expected a JSON object with run_id, github_login and email"
NO_BUILD_MSG = "The build did not finish successfully; fix it and re-run the build before publishing"


@pytest.fixture
def pub_ws(tmp_path, monkeypatch):
    root = tmp_path / "architect"
    ws = root / "workspaces" / RUN
    (ws / "src").mkdir(parents=True)
    (root / "templates").mkdir()
    shutil.copy(TEMPLATE, root / "templates" / "deploy_template.yaml")
    (ws / "src" / "app-server.js").write_text("app.get('/healthz', h);\napp.listen(3000);\n")
    (ws / "Dockerfile").write_text("FROM node:20-alpine\n")
    (ws / "package.json").write_text("{}\n")
    (ws / "_status.json").write_text('{"events": [], "complete": true}')
    (ws / "_package.yaml").write_text(PKG)
    real_dirname = os.path.dirname
    monkeypatch.setattr(
        "architect.webapp.os.path.dirname",
        lambda p: str(root) if p == _webapp.__file__ else real_dirname(p),
    )
    monkeypatch.setattr("architect.webapp._bdcfg.load", lambda *a, **kw: BuildDeployConfig())
    _webapp.app.config["TESTING"] = True
    return ws


def _post(body, raw=None):
    with _webapp.app.test_client() as c:
        if raw is not None:
            return c.post("/deploy/publish", data=raw, content_type="application/json")
        return c.post("/deploy/publish", json=body)


def test_publish_route_returns_zip(pub_ws):
    r = _post(GOOD)
    assert r.status_code == 200 and r.mimetype == "application/zip"
    assert r.headers["Content-Disposition"] == 'attachment; filename="publish-app-abc123.zip"'
    assert r.headers["Cache-Control"] == "no-store"
    assert all(n.startswith("apps/app-abc123/") for n in zipfile.ZipFile(io.BytesIO(r.data)).namelist())


def test_publish_route_email_absent_and_nothing_logged(pub_ws, capsys, caplog, monkeypatch):
    calls = []
    monkeypatch.setattr("architect.webapp.record_event", lambda *a, **k: calls.append(a))
    r = _post(GOOD)
    z = zipfile.ZipFile(io.BytesIO(r.data))
    for n in z.namelist():
        assert b"alice.sentinel" not in z.read(n).lower()
    out = capsys.readouterr()
    logs = out.out + out.err + caplog.text
    assert "sentinel" not in logs.lower() and calls == []


@pytest.mark.parametrize("raw", ["[]", '"x"', "null", "not json"])
def test_publish_route_400_not_object(pub_ws, raw):
    r = _post(None, raw=raw)
    assert r.status_code == 400 and r.get_json() == {"error": NOT_OBJ_MSG}


@pytest.mark.parametrize("rid", [None, "", "ABC123DEF456", "../../etc/pa", 123, "abc123def4567"])
def test_publish_route_400_bad_run_id(pub_ws, rid):
    r = _post({**GOOD, "run_id": rid})
    assert r.status_code == 400 and r.get_json() == {"error": RUN_ID_MSG}


def test_publish_route_400_bad_login_not_echoed(pub_ws):
    r = _post({**GOOD, "github_login": "Bad--Login<x>"})
    assert r.status_code == 400 and r.get_json() == {"error": LOGIN_MSG}
    assert "Bad--Login" not in r.get_data(as_text=True)


def test_publish_route_400_bad_email_not_echoed(pub_ws):
    r = _post({**GOOD, "email": "mallory@gmail.com"})
    assert r.status_code == 400 and r.get_json() == {"error": EMAIL_MSG}
    assert "mallory" not in r.get_data(as_text=True)


def test_publish_route_check_order(pub_ws):
    r = _post({"run_id": "bad", "github_login": "Bad--Login", "email": "x"})
    assert r.get_json() == {"error": RUN_ID_MSG}
    r = _post({**GOOD, "github_login": "Bad--Login", "email": "x"})
    assert r.get_json() == {"error": LOGIN_MSG}


def test_publish_route_404s(pub_ws):
    r = _post({**GOOD, "run_id": "0123456789ab"})
    assert r.status_code == 404 and r.get_json() == {"error": "Workspace not found: 0123456789ab"}
    (pub_ws / "Dockerfile").unlink()
    r = _post(GOOD)
    assert r.status_code == 404 and "has no Dockerfile" in r.get_json()["error"]
    (pub_ws / "_package.yaml").unlink()
    r = _post(GOOD)
    assert r.status_code == 404 and "missing _package.yaml" in r.get_json()["error"]


def test_publish_route_409_missing_status(pub_ws):
    (pub_ws / "_status.json").unlink()
    r = _post(GOOD)
    assert r.status_code == 409 and r.get_json() == {"error": NO_BUILD_MSG}


@pytest.mark.parametrize("status", [
    '{"events": [], "complete": false}',
    '{"events": [], "complete": true, "fatal": "boom"}',
    '{"events": [{"event": "build:component:error"}], "complete": true}',
    "not json",
])
def test_publish_route_409_bad_status(pub_ws, status):
    (pub_ws / "_status.json").write_text(status)
    r = _post(GOOD)
    assert r.status_code == 409 and r.get_json() == {"error": NO_BUILD_MSG}


def test_publish_route_413(pub_ws):
    (pub_ws / "big.txt").write_bytes(b"\n" * (5 * 1024 * 1024 + 1))
    r = _post(GOOD)
    assert r.status_code == 413, r.get_json()
    assert r.get_json() == {"error": "Cannot publish: the app is larger than 5 MiB."}


def test_publish_route_400_secret_not_allowed(pub_ws):
    (pub_ws / "_package.yaml").write_text(PKG.replace("OPENWEATHER_API_KEY", "MY_SERVICE_KEY"))
    r = _post(GOOD)
    assert r.status_code == 400
    assert r.get_json()["error"].startswith("This app needs the secret MY_SERVICE_KEY")


def test_publish_route_400_junk_health(pub_ws):
    (pub_ws / "src" / "app-server.js").unlink()
    (pub_ws / "src" / "x.py").write_text("x = os.environ.get('PORT')\n")
    r = _post(GOOD)
    assert r.status_code == 400
    assert r.get_json() == {"error": "Cannot publish: could not find a usable health check route."}


def test_deploy_page_passes_publish_context(pub_ws):
    seen = []

    def rec(sender, template, context, **kw):
        seen.append(context)

    template_rendered.connect(rec, _webapp.app)
    try:
        with _webapp.app.test_client() as c:
            assert c.get(f"/deploy?run={RUN}").status_code == 200
    finally:
        template_rendered.disconnect(rec, _webapp.app)
    ctx = seen[0]
    assert (ctx["publish_name"], ctx["publish_host"], ctx["repo_url"]) == (
        "app-abc123", "app-abc123-training.tools.fubotv.net", "https://github.com/fubotv/Ops_Training_Repo")


# ---- page ----

ARCH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MARK = "// ---- Publish to GitHub ----"
ORIGINAL_DEPLOY_JS_SHA256 = "da02fc7e04c9927857331f487003cc599af8e90c90d8faae60fb3cdd2d12663a"


def _read(rel):
    with open(os.path.join(ARCH, rel), encoding="utf-8") as f:
        return f.read()


def _get(url):
    with _webapp.app.test_client() as c:
        return c.get(url)


def test_deploy_html_publish_panel():
    html = _read("templates/deploy.html")
    for s in ['id="publish-panel"', 'id="publish-login"', 'id="publish-email"', 'id="publish-download"', 'id="publish-error"',
              'id="publish-commands"', 'id="publish-copy"',
              "Publish this app to GitHub. A merge to main builds and deploys it automatically.",
              "Your GitHub username (you must open the PR from this account)",
              "Your fubo email (used only as your git commit email on your laptop; not stored or uploaded to GitHub by this page)",
              ">Download publish zip</button>", 'Replace "Your Name" first.',
              "Without --global, git config only affects this clone.",
              "The commit email is attribution only; signing in to GitHub is what authorises the push.",
              'href="{{ repo_url }}/compare/main...add-{{ publish_name }}?expand=1"', ">Open the pull request</a>",
              'href="{{ repo_url }}/actions/workflows/training-app-deploy.yml"', ">Watch the deploy</a>",
              "Your app will be at https://{{ publish_host }}/ and keeps this address. To change it, edit files in apps/{{ publish_name }}/ on a new branch and open another PR.",
              '<section id="publish-steps" hidden>', "<summary>Older deploy method (being retired)</summary>",
              "window.PUBLISH_NAME = {{ publish_name | tojson }};", "deploy.js?v=20261215b"]:
        assert s in html, s
    assert "20261208e" not in html and 'href="https://{{ publish_host }}/"' in html


def test_legacy_controls_inside_details_unchanged():
    html = _read("templates/deploy.html")
    a = html.index('<details id="legacy-deploy">')
    b = html.index("</details>")
    for i in ['id="deploy-kit-note"', 'id="editor"', 'id="image-build"', 'id="image-push"', 'id="apply"', 'id="log"',
              'id="live-link"', 'id="template-file"', 'id="reset-template"']:
        assert a < html.index(i) < b, i
    assert html.index('id="publish-panel"') < a


def test_deploy_page_renders_publish_values(pub_ws):
    html = _get(f"/deploy?run={RUN}").get_data(as_text=True)
    assert 'href="https://app-abc123-training.tools.fubotv.net/"' in html
    assert "https://github.com/fubotv/Ops_Training_Repo/compare/main...add-app-abc123?expand=1" in html
    assert "https://github.com/fubotv/Ops_Training_Repo/actions/workflows/training-app-deploy.yml" in html


def test_deploy_js_existing_code_unchanged():
    js = _read("static/deploy.js")
    assert hashlib.sha256(js[:js.index(MARK)].rstrip("\n").encode()).hexdigest() == ORIGINAL_DEPLOY_JS_SHA256


def test_deploy_js_publish_block():
    block = _read("static/deploy.js").split(MARK, 1)[1]
    for s in ['getElementById("legacy-deploy").addEventListener("toggle"', "window.EDITOR && window.EDITOR.layout()",
              "/deploy/publish", ".value.trim().toLowerCase()", "{run_id: window.RUN_ID, github_login, email}",
              "body.error", "publish-${window.PUBLISH_NAME}.zip", ".hidden = false", "git clone https://github.com/fubotv/Ops_Training_Repo.git",
              "cd Ops_Training_Repo", 'git config user.email "${email}"', 'git config user.name "Your Name"', "git switch -c add-${app}",
              "unzip ~/Downloads/publish-${app}.zip -d .", "git add apps/${app}", 'git commit -m "Add ${app}"', "git push -u origin add-${app}"]:
        assert s in block, s
    assert block.count(".value.trim().toLowerCase()") == 2 and "innerHTML" not in block and ".textContent = " in block


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_deploy_js_node_check():
    assert subprocess.run(["node", "--check", os.path.join(ARCH, "static", "deploy.js")]).returncode == 0
