"""Laptop deploy kit: GET /deploy/kit, script/README generation, UI links.

The generated script is NEVER executed here; only `bash -n` (syntax check) is run on it.
"""
import io
import json
import os
import re
import shutil
import subprocess
import zipfile

import pytest
import yaml

from architect import deploy_kit
from architect import webapp as _webapp
from architect.build_deploy_config import BuildDeployConfig
from architect.deployer import render_yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ARCH = os.path.dirname(HERE)
TEMPLATE = os.path.join(ARCH, "templates", "deploy_template.yaml")

RUN = "abc123def456"
TOP = f"deploy-kit-{RUN}/"
SENTINEL = "KIT_SENTINEL_NOT_A_SECRET_7f3e"
CERT_ARN = "arn:aws:acm:us-east-1:650127479436:certificate/18d4217b-cfa1-4420-8710-269e7cf37f36"
HELP = "Deploy from the next page. If that does not work for you, download this kit and run it from your laptop."
DEPLOY_HELP = "Use the steps below to deploy from this page. If that does not work for you, download this kit and run it from your laptop."
IMAGE = "650127479436.dkr.ecr.us-east-1.amazonaws.com/architect-builds/app:abc123"
PKG = (
    f"# {SENTINEL}\n"
    "metadata:\n  name: svc\n  total_components: 0\n  total_waves: 0\n  max_parallelism: 1\n"
    "spec:\n  tech_stack:\n    - \"Language: JavaScript (ES2022)\"\n"
    "    - \"Secret env var: MY_SERVICE_KEY (read it)\"\ndag: {}\n"
)
KEY_SHAPED = re.compile(
    rb"sk-ant-[A-Za-z0-9_-]+|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16}"
    rb"|(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])"
)


@pytest.fixture
def kit_ws(tmp_path, monkeypatch):
    root = tmp_path / "architect"
    ws = root / "workspaces" / RUN
    (ws / "src" / "__pycache__").mkdir(parents=True)
    (root / "templates").mkdir()
    shutil.copy(TEMPLATE, root / "templates" / "deploy_template.yaml")
    (ws / "src" / "app-server.js").write_text("app.get('/healthz', h);\napp.listen(3000);\n")
    (ws / "src" / "__pycache__" / "app.cpython-311.pyc").write_bytes(b"\x00pyc")
    (ws / "src" / "stale.pyc").write_bytes(b"\x00pyc")
    (ws / "Dockerfile").write_text("FROM node:20-alpine\n")
    (ws / "package.json").write_text("{}\n")
    (ws / ".env.example").write_text("MY_SERVICE_KEY=\n")
    (ws / ".env").write_text(f"MY_SERVICE_KEY={SENTINEL}\n")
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


def _get(url):
    with _webapp.app.test_client() as c:
        return c.get(url)


def _kit_zip():
    r = _get(f"/deploy/kit?run={RUN}")
    assert r.status_code == 200
    return zipfile.ZipFile(io.BytesIO(r.data))


def _deploy_page_yaml():
    r = _get(f"/deploy?run={RUN}")
    assert r.status_code == 200
    m = re.search(r"window\.DEFAULT_RENDERED_YAML = (.*?);\n", r.get_data(as_text=True))
    return json.loads(m.group(1))


def _values(secret_env=(), region="us-east-1", **overrides):
    fields = {
        "name": "svc-abc123",
        "namespace": "training",
        "image": IMAGE,
        "port": 3000,
        "host": "svc-abc123-training.tools.fubotv.net",
        "healthcheck_path": "/healthz",
        "secret_env": list(secret_env),
    }
    fields.update(overrides)
    app_yaml = render_yaml(TEMPLATE, **fields)
    return deploy_kit.kit_values(RUN, fields, app_yaml, region)


def _call_lines(script):
    return [ln for ln in script.splitlines() if ln.startswith("ensure_secret ")]


# ---- route ----

def test_kit_route_returns_zip_attachment(kit_ws):
    r = _get(f"/deploy/kit?run={RUN}")
    assert r.status_code == 200
    assert r.mimetype == "application/zip"
    assert r.headers["Content-Disposition"] == f'attachment; filename="deploy-kit-{RUN}.zip"'
    assert r.headers["Cache-Control"] == "no-store"


def test_kit_zip_member_names_exact(kit_ws):
    names = sorted(_kit_zip().namelist())
    assert names == sorted(TOP + n for n in [
        "README.txt", "app.yaml", "deploy-from-laptop.sh",
        "ws/.env.example", "ws/Dockerfile", "ws/package.json", "ws/src/app-server.js",
    ])
    assert all(n.startswith(TOP) and ".." not in n.split("/") for n in names)


def test_kit_app_yaml_equals_deploy_page_yaml(kit_ws):
    kit_yaml = _kit_zip().read(TOP + "app.yaml").decode()
    assert kit_yaml == _deploy_page_yaml()


def test_kit_app_yaml_has_ingress_tls_certificate(kit_ws):
    kit_yaml = _kit_zip().read(TOP + "app.yaml").decode()
    assert f"    tls:\n      certificateArn: {CERT_ARN}" in kit_yaml
    assert yaml.safe_load(kit_yaml)["spec"]["ingress"]["tls"]["certificateArn"] == CERT_ARN


def test_kit_script_has_run_values(kit_ws):
    script = _kit_zip().read(TOP + "deploy-from-laptop.sh").decode()
    assert script.startswith("#!/usr/bin/env bash\n")
    for line in [
        "export AWS_PROFILE=fubo-tools\n",
        "REGION=us-east-1\n",
        "REGISTRY=650127479436.dkr.ecr.us-east-1.amazonaws.com\n",
        "REPO=architect-builds/app\n",
        "TAG=abc123\n",
        "CTX=vat-dev\n",
        "NS=training\n",
        "NAME=svc-abc123\n",
        "HOST=svc-abc123-training.tools.fubotv.net\n",
        "HEALTH_PATH=/healthz\n",
    ]:
        assert line in script
    assert _call_lines(script) == ["ensure_secret MY_SERVICE_KEY svc-abc123-my-service"]
    assert "@@" not in script
    assert "certificateArn" not in script


def test_kit_file_modes(kit_ws):
    for info in _kit_zip().infolist():
        mode = (info.external_attr >> 16) & 0o777
        if info.filename == TOP + "deploy-from-laptop.sh":
            assert mode == 0o755
        else:
            assert mode == 0o644, info.filename


def test_kit_excludes_status_pycache_package_and_env(kit_ws):
    z = _kit_zip()
    names = z.namelist()
    assert not any(n.endswith("_status.json") for n in names)
    assert not any(n.endswith("_package.yaml") for n in names)
    assert not any("__pycache__" in n or n.endswith(".pyc") for n in names)
    assert TOP + "ws/.env" not in names
    for n in names:
        assert SENTINEL.encode() not in z.read(n), n


def test_kit_readme_has_prereqs_and_rollback(kit_ws):
    readme = _kit_zip().read(TOP + "README.txt").decode()
    for needle in [
        "VPN",
        "Docker",
        "aws sso login --profile fubo-tools",
        "./deploy-from-laptop.sh",
        "MY_SERVICE_KEY -> Kubernetes Secret svc-abc123-my-service",
        "https://svc-abc123-training.tools.fubotv.net/",
        "AWS_PROFILE=fubo-tools kubectl --context vat-dev -n training delete -f app.yaml",
        "AWS_PROFILE=fubo-tools kubectl --context vat-dev -n training delete secret svc-abc123-my-service",
    ]:
        assert needle in readme
    assert "@@" not in readme


def test_kit_has_no_key_shaped_strings(kit_ws):
    z = _kit_zip()
    for n in z.namelist():
        assert KEY_SHAPED.search(z.read(n)) is None, n


@pytest.mark.parametrize("query", [
    "", "?run=", "?run=abc", "?run=ABC123DEF456", "?run=..%2F..%2Fetcpa",
    "?run=abc123def4567", "?run=abc123def45g",
])
def test_kit_rejects_bad_run_id(kit_ws, query):
    r = _get("/deploy/kit" + query)
    assert r.status_code == 400
    assert r.get_json() == {"error": "Invalid run id: expected 12 lowercase hex characters"}


def test_kit_missing_workspace_404(kit_ws):
    r = _get("/deploy/kit?run=0123456789ab")
    assert r.status_code == 404
    assert r.get_json()["error"] == "Workspace not found: 0123456789ab"


def test_kit_missing_package_yaml_404(kit_ws):
    (kit_ws / "_package.yaml").unlink()
    r = _get(f"/deploy/kit?run={RUN}")
    assert r.status_code == 404
    assert "missing _package.yaml" in r.get_json()["error"]


def test_kit_missing_dockerfile_404(kit_ws):
    (kit_ws / "Dockerfile").unlink()
    r = _get(f"/deploy/kit?run={RUN}")
    assert r.status_code == 404
    assert "has no Dockerfile" in r.get_json()["error"]


def test_kit_unsafe_field_returns_400(kit_ws, monkeypatch):
    bad = {
        "name": "evil$(id)", "namespace": "training", "image": IMAGE, "port": 3000,
        "host": "svc-abc123-training.tools.fubotv.net", "healthcheck_path": "/healthz",
        "secret_env": [],
    }
    monkeypatch.setattr("architect.webapp._resolve_deploy_fields", lambda rid: (bad, None))
    r = _get(f"/deploy/kit?run={RUN}")
    assert r.status_code == 400
    assert r.get_json()["error"].startswith("Cannot build deploy kit: unsafe value for name")


def test_deploy_page_shows_kit_link(kit_ws):
    html = _get(f"/deploy?run={RUN}").get_data(as_text=True)
    assert 'id="deploy-kit-note"' in html
    assert f'href="{_webapp.URL_PREFIX}/deploy/kit?run={RUN}"' in html
    assert DEPLOY_HELP in html


# ---- script / README generation ----

def test_rendered_template_has_ingress_tls_certificate():
    out = render_yaml(TEMPLATE, name="svc-abc123", namespace="training", image=IMAGE, port=3000,
                      host="svc-abc123-training.tools.fubotv.net", healthcheck_path="/healthz")
    assert "  ingress:\n    enabled: true\n" in out
    assert f"    tls:\n      certificateArn: {CERT_ARN}" in out
    assert yaml.safe_load(out)["spec"]["ingress"]["tls"] == {"certificateArn": CERT_ARN}


def test_script_zero_secret_env_vars():
    script = deploy_kit.render_script(_values())
    assert _call_lines(script) == []
    assert "== Kubernetes secrets" not in script
    assert "SECRET_STEPS" not in script
    assert "ensure_secret() {" in script
    assert "@@" not in script


def test_script_one_secret_env_var():
    script = deploy_kit.render_script(_values(["OPENWEATHER_API_KEY"]))
    assert _call_lines(script) == ["ensure_secret OPENWEATHER_API_KEY svc-abc123-openweather"]
    assert script.count("== Kubernetes secrets in namespace $NS") == 1
    assert "@@" not in script


def test_script_two_secret_env_vars():
    script = deploy_kit.render_script(_values(["FOO_KEY", "FOO_TOKEN"]))
    assert _call_lines(script) == [
        "ensure_secret FOO_KEY svc-abc123-foo",
        "ensure_secret FOO_TOKEN svc-abc123-foo-token",
    ]
    assert script.count("== Kubernetes secrets in namespace $NS") == 1
    assert "@@" not in script


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash not installed")
@pytest.mark.parametrize("secret_env", [[], ["OPENWEATHER_API_KEY"], ["FOO_KEY", "FOO_TOKEN"]])
def test_script_bash_syntax(tmp_path, secret_env):
    path = tmp_path / "deploy-from-laptop.sh"
    path.write_text(deploy_kit.render_script(_values(secret_env)))
    cp = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
    assert cp.returncode == 0, cp.stderr
    assert cp.stderr == ""


@pytest.mark.parametrize("overrides,region,field", [
    ({"name": "x; rm -rf ~"}, "us-east-1", "name"),
    ({"namespace": "training$(id)"}, "us-east-1", "namespace"),
    ({"host": "h.example.com;id"}, "us-east-1", "host"),
    ({"image": IMAGE + ";id"}, "us-east-1", "tag"),
    ({"image": "evil$(id)/app:abc123"}, "us-east-1", "registry"),
    ({}, "us-east-1`id`", "region"),
    ({"secret_env": ["A$(id)"]}, "us-east-1", "secret env var"),
])
def test_injection_rejected(overrides, region, field):
    with pytest.raises(deploy_kit.KitError, match=re.escape(f"unsafe value for {field}:")):
        _values(region=region, **overrides)


def test_injected_secret_name_rejected():
    fields = {
        "name": "svc-abc123", "namespace": "training", "image": IMAGE, "port": 3000,
        "host": "svc-abc123-training.tools.fubotv.net", "healthcheck_path": "/healthz",
        "secret_env": ["MY_SERVICE_KEY"],
    }
    app_yaml = render_yaml(TEMPLATE, **fields).replace(
        "name: svc-abc123-my-service", "name: s$(id)")
    with pytest.raises(deploy_kit.KitError, match=re.escape("unsafe value for secret name:")):
        deploy_kit.kit_values(RUN, fields, app_yaml, "us-east-1")


def test_health_path_with_tilde_is_quoted():
    script = deploy_kit.render_script(_values(healthcheck_path="/a~b"))
    assert "HEALTH_PATH='/a~b'\n" in script


def test_unsafe_health_path_rejected():
    with pytest.raises(deploy_kit.KitError, match=re.escape("unsafe value for healthcheck_path:")):
        _values(healthcheck_path="/users/{id}")


def test_script_reads_secret_hidden_and_never_echoes():
    script = deploy_kit.render_script(_values(["OPENWEATHER_API_KEY"]))
    assert "IFS= read -rs value || true" in script
    assert "unset value" in script
    assert "set -x" not in script
    stdin_line = "printf '%s' \"$value\" \\\n"
    assert stdin_line in script
    checked = script.replace(stdin_line, "")
    assert re.search(r"(echo|printf)[^\n]*\$value\b", checked) is None
    assert re.search(r"(echo|printf)[^\n]*\$\{value\}", checked) is None


def test_readme_zero_secrets_says_no_key():
    readme = deploy_kit.render_readme(_values())
    assert "This app declares no secret env vars, so the script never asks for a key." in readme
    assert "No secret env vars are declared, so this step is skipped." in readme
    assert "delete secret" not in readme
    assert "@@" not in readme


# ---- UI ----

def _read(rel):
    with open(os.path.join(ARCH, rel)) as f:
        return f.read()


def test_build_js_kit_link_inside_add_deploy_link():
    js = _read("static/build.js")
    start = js.index("function addDeployLink")
    fn = js[start:js.index("socket.on", start)]
    assert 'kitLink.id = "deploy-kit-link"' in fn
    assert 'kitLink.href = `${window.PFX || ""}/deploy/kit?run=${encodeURIComponent(runId)}`;' in fn
    assert '"Download laptop deploy kit"' in fn
    assert HELP in fn
    assert fn.index('grid.appendChild(link)') < fn.index('grid.appendChild(kitBox)')
    assert "build.js?v=20261208a" in _read("templates/build.html")


def test_deploy_html_kit_note():
    html = _read("templates/deploy.html")
    assert 'id="deploy-kit-note"' in html
    assert 'id="deploy-kit-link" href="{{ pfx }}/deploy/kit?run={{ run_id | urlencode }}"' in html
    assert ">Download laptop deploy kit</a>" in html
    assert DEPLOY_HELP in html
    assert html.index('id="deploy-kit-note"') < html.index('id="editor"')
    assert "deploy.js?v=20261208e" in html


# ---- review fixes ----

def _fields(**over):
    f = {
        "name": "svc-abc123", "namespace": "training", "image": IMAGE, "port": 3000,
        "host": "svc-abc123-training.tools.fubotv.net", "healthcheck_path": "/healthz",
        "secret_env": [],
    }
    f.update(over)
    return f


def test_unsafe_healthcheck_path_with_newline_raises_kiterror(kit_ws):
    f = _fields(healthcheck_path="/x\nkind: Evil")
    with pytest.raises(deploy_kit.KitError, match="healthcheck_path"):
        deploy_kit.build_kit(RUN, str(kit_ws), f, render_yaml(TEMPLATE, **_fields()), "us-east-1")


def test_multi_document_yaml_rejected_as_kiterror(kit_ws):
    f = _fields()
    app_yaml = render_yaml(TEMPLATE, **f) + "\n---\nkind: Evil\n"
    with pytest.raises(deploy_kit.KitError, match="app.yaml is not valid YAML"):
        deploy_kit.build_kit(RUN, str(kit_ws), f, app_yaml, "us-east-1")


@pytest.mark.parametrize("old,new", [
    ("kind: Application", "kind: Other"),
    ("name: svc-abc123\n", "name: other-name\n"),
    ("namespace: training", "namespace: kube-system"),
])
def test_app_yaml_wrong_kind_or_name_or_namespace_rejected(kit_ws, old, new):
    f = _fields()
    good = render_yaml(TEMPLATE, **f)
    assert old in good
    bad = good.replace(old, new, 1)
    with pytest.raises(deploy_kit.KitError):
        deploy_kit.build_kit(RUN, str(kit_ws), f, bad, "us-east-1")


def test_foreign_secret_name_rejected():
    f = _fields(secret_env=["MY_SERVICE_KEY"])
    app_yaml = render_yaml(TEMPLATE, **f).replace("name: svc-abc123-my-service", "name: other-app-secret")
    with pytest.raises(deploy_kit.KitError, match="secret name"):
        deploy_kit.kit_values(RUN, f, app_yaml, "us-east-1")


def test_script_has_no_from_literal_and_uses_stdin():
    script = deploy_kit.render_script(_values(["OPENWEATHER_API_KEY"]))
    assert "--from-literal" not in script
    assert "--from-file=\"$env_name=/dev/stdin\"" in script
    assert "<<<" not in script and "<<EOF" not in script


def test_script_apply_has_namespace_flag():
    script = deploy_kit.render_script(_values())
    assert 'kubectl --context "$CTX" -n "$NS" apply -f app.yaml' in script


def test_env_variants_and_key_files_excluded_from_zip(kit_ws):
    for n in [".env.local", ".env.production", "server.pem", "tls.key", ".npmrc", ".netrc",
              "id_rsa", "id_rsa.pub", "store.p12", "store.pfx"]:
        (kit_ws / n).write_text("harmless\n")
    names = _kit_zip().namelist()
    for n in [".env", ".env.local", ".env.production", "server.pem", "tls.key", ".npmrc",
              ".netrc", "id_rsa", "id_rsa.pub", "store.p12", "store.pfx"]:
        assert TOP + "ws/" + n not in names
    assert TOP + "ws/.env.example" in names


def test_credential_like_file_content_refuses_kit_without_echoing_match(kit_ws):
    secretish = "ab12" * 8
    (kit_ws / "src" / "config.js").write_text(f"const k = '{secretish}';\n")
    r = _get(f"/deploy/kit?run={RUN}")
    assert r.status_code == 400
    err = r.get_json()["error"]
    assert "looks like it contains a credential: src/config.js" in err
    assert secretish not in err


def test_sha256_digest_not_flagged(kit_ws):
    (kit_ws / "src" / "lock.txt").write_text("sha256:" + "ab12" * 16 + "\n")
    assert _get(f"/deploy/kit?run={RUN}").status_code == 200


def test_oversize_workspace_returns_413(kit_ws):
    (kit_ws / "big.txt").write_text("x" * (5 * 1024 * 1024 + 1))
    r = _get(f"/deploy/kit?run={RUN}")
    assert r.status_code == 413
    assert "error" in r.get_json()


@pytest.mark.parametrize("status", [
    '{"events": [], "complete": false}',
    '{"events": [], "complete": true, "fatal": "boom"}',
    '{"events": [{"event": "build:component:error"}], "complete": true}',
    'not json',
])
def test_kit_route_409_when_component_failed_or_not_complete(kit_ws, status):
    (kit_ws / "_status.json").write_text(status)
    r = _get(f"/deploy/kit?run={RUN}")
    assert r.status_code == 409
    assert r.get_json() == {"error": "The build did not finish successfully; fix it and re-run the build before downloading the kit"}


def test_kit_missing_status_json_404(kit_ws):
    (kit_ws / "_status.json").unlink()
    assert _get(f"/deploy/kit?run={RUN}").status_code == 404


def test_script_strips_cr_and_whitespace_from_pasted_value():
    script = deploy_kit.render_script(_values(["OPENWEATHER_API_KEY"]))
    assert "value=${value%$'\\r'}" in script
    assert 'while [[ "$value" == [[:blank:]]* ]]; do value=${value#?}; done' in script
    assert 'while [[ "$value" == *[[:blank:]] ]]; do value=${value%?}; done' in script
    assert script.index("value=${value%$'\\r'}") < script.index('if [ -n "$value" ]')


def test_readme_notes_docker_build_credentials():
    readme = deploy_kit.render_readme(_values())
    assert "Notes\n  The Docker build runs the generated Dockerfile on your laptop; it is not given any of your credentials or SSH agent." in readme
