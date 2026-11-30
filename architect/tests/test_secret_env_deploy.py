import os

import yaml

from architect import webapp as _webapp
from architect.build_deploy_config import BuildDeployConfig
from architect.deployer import render_yaml, render_yaml_text

TEMPLATE = os.path.join(os.path.dirname(__file__), "..", "templates", "deploy_template.yaml")


def _render(secret_env=None):
    kwargs = {} if secret_env is None else {"secret_env": secret_env}
    return render_yaml(TEMPLATE, name="app", namespace="training", image="img:1", port=3000,
                       host="app-training.example", healthcheck_path="/healthz", **kwargs)


def test_zero_names_no_env_block():
    out = _render()
    assert "env:" not in out
    assert yaml.safe_load(out)["spec"]["ingress"]["enabled"] is True


def test_two_names_distinct_secrets():
    out = _render(["FOO_KEY", "FOO_TOKEN"])
    env = yaml.safe_load(out)["spec"]["env"]
    refs = [e["valueFrom"]["secretKeyRef"] for e in env]
    assert [r["name"] for r in refs] == ["app-foo", "app-foo-token"]
    assert [r["key"] for r in refs] == ["FOO_KEY", "FOO_TOKEN"]
    assert out.count("secretKeyRef") == 2


def test_single_name_suffix_stripped():
    out = _render(["OPENWEATHERMAP_API_KEY"])
    ref = yaml.safe_load(out)["spec"]["env"][0]["valueFrom"]["secretKeyRef"]
    assert ref["name"] == "app-openweathermap"
    assert ref["key"] == "OPENWEATHERMAP_API_KEY"


def test_no_trailing_hyphen_and_dns_safe():
    out = _render(["FOO_KEY_", "A" * 80 + "_KEY"])
    for e in yaml.safe_load(out)["spec"]["env"]:
        n = e["valueFrom"]["secretKeyRef"]["name"]
        assert not n.endswith("-") and len(n) <= 63


def test_custom_template_without_placeholder_unchanged():
    t = "name: {{name}}\n"
    assert render_yaml_text(t, "x", "ns", "i", 1, "h", "/", secret_env=["A_KEY"]) == "name: x\n"


def test_deploy_render_route_uses_package_secret(tmp_path, monkeypatch):
    root = tmp_path / "architect"
    ws = root / "workspaces" / "abc123000000"
    (ws / "src").mkdir(parents=True)
    (ws / "src" / "app-server.js").write_text("app.get('/healthz', h);\napp.listen(3000);\n")
    (ws / "_package.yaml").write_text(
        "metadata:\n  name: svc\n  total_components: 0\n  total_waves: 0\n  max_parallelism: 1\n"
        "spec:\n  tech_stack:\n    - \"Language: JavaScript (ES2022)\"\n"
        "    - \"Secret env var: MY_SERVICE_KEY (read it)\"\ndag: {}\n"
    )
    real_dirname = os.path.dirname
    monkeypatch.setattr(
        "architect.webapp.os.path.dirname",
        lambda p: str(root) if p == _webapp.__file__ else real_dirname(p),
    )
    monkeypatch.setattr("architect.webapp._bdcfg.load", lambda *a, **kw: BuildDeployConfig())
    template = open(TEMPLATE).read()
    _webapp.app.config["TESTING"] = True
    with _webapp.app.test_client() as c:
        r = c.post("/deploy/render", json={"run_id": "abc123000000", "template_text": template})
    assert r.status_code == 200
    assert "key: MY_SERVICE_KEY" in r.get_json()["yaml"]


def _ws(tmp_path, monkeypatch, tech, code):
    root = tmp_path / "architect"
    ws = root / "workspaces" / "abc123000000"
    (ws / "src").mkdir(parents=True)
    (ws / "src" / "app-server.js").write_text("app.get('/healthz', h);\napp.listen(3000);\n")
    (ws / "src" / "svc.py").write_text(code)
    (ws / "_package.yaml").write_text(
        "metadata:\n  name: svc\n  total_components: 0\n  total_waves: 0\n  max_parallelism: 1\n"
        f"spec:\n  tech_stack:\n    - \"Language: Python\"\n{tech}dag: {{}}\n"
    )
    real_dirname = os.path.dirname
    monkeypatch.setattr(
        "architect.webapp.os.path.dirname",
        lambda p: str(root) if p == _webapp.__file__ else real_dirname(p),
    )
    monkeypatch.setattr("architect.webapp._bdcfg.load", lambda *a, **kw: BuildDeployConfig())


def _post(template):
    _webapp.app.config["TESTING"] = True
    with _webapp.app.test_client() as c:
        return c.post("/deploy/render", json={"run_id": "abc123000000", "template_text": template})


CODE = "import os\nk = os.environ.get('OPENWEATHERMAP_API_KEY')\np = os.environ.get('PORT')\n"


def test_undeclared_package_falls_back_to_src_reads(tmp_path, monkeypatch):
    _ws(tmp_path, monkeypatch, "", CODE)
    r = _post(open(TEMPLATE).read())
    assert "key: OPENWEATHERMAP_API_KEY" in r.get_json()["yaml"]
    assert "key: PORT" not in r.get_json()["yaml"]


def test_declared_package_ignores_src(tmp_path, monkeypatch):
    _ws(tmp_path, monkeypatch, '    - "Secret env var: MY_SERVICE_KEY (x)"\n', CODE)
    y = _post(open(TEMPLATE).read()).get_json()["yaml"]
    assert "key: MY_SERVICE_KEY" in y and "OPENWEATHERMAP" not in y


def test_missing_placeholder_warns(tmp_path, monkeypatch):
    _ws(tmp_path, monkeypatch, '    - "Secret env var: MY_SERVICE_KEY (x)"\n', CODE)
    body = _post("name: {{name}}\n").get_json()
    assert "{{secret_env}}" in body["warnings"][0]
    assert "warnings" not in _post(open(TEMPLATE).read()).get_json()
