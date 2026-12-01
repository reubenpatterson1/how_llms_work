"""Route-owner mode: Build backfills the assumed route contract, picks one handler to own every route,
and rejects/retries example-copying output (replay of the Item-lookup failure with scripted outputs)."""
import importlib.util
import re
import sys
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml

from architect.builder import _assign_route_owner, _build_component, parse_build_package, run_build, wrap_prompt

FIX = Path(__file__).parent / "fixtures"
MVP = str(FIX / "build_routes_mvp" / "build-package.yaml")
RUN1 = str(FIX / "build_run1" / "build-package.yaml")
COPY = (FIX / "build_routes_mvp" / "app-routes-template-copy.py.txt").read_text()
GOOD = (FIX / "build_routes_mvp" / "app-routes-good.py.txt").read_text()
HEALTH_OK = "from flask import Blueprint\n\nbp = Blueprint('health_handler', __name__)\n"
EXPECTED_MVP = [
    'ASSUMED ROUTE: GET / returns an HTML page with a dropdown (<select id="city">) of exactly 10 major cities; choosing an option calls GET /api/weather?city=<name> and shows temperature, conditions, humidity and wind.',
    'ASSUMED ROUTE: GET /api/weather?city=<name> returns status 200 with JSON keys "temperature", "conditions", "humidity", "wind" with temperature in degrees Celsius (metric units); a missing or empty city returns 400 with JSON {"error": "city is required"}; a missing API key returns 500 with JSON {"error": "API key not configured"}; an upstream failure returns 502 with JSON {"error": "upstream unavailable"}.',
]
WEATHER_SPEC_YAML = """\
metadata: {name: w, max_parallelism: 1}
spec:
  purpose: ["simple weather web app", "user picks one of 10 major cities from a dropdown"]
  api: ["/healthz endpoint"]
  tech_stack: ["Python 3.12"]
dag:
  health-handler: {type: handler, wave: 0, constraints: [], prompt: "p"}
  weather-handler: {type: handler, wave: 1, constraints: [], prompt: "p"}
"""


class _ByTarget:
    def __init__(self, outputs):  # outputs: {target_relpath: [str, ...]}; missing targets get "import os\n"
        self.outputs = {k: list(v) for k, v in outputs.items()}
        self.prompts = {}

    def generate(self, prompt):
        target = re.search(r"^Target file: (\S+)$", prompt, re.M).group(1)
        self.prompts.setdefault(target, []).append(prompt)
        queue = self.outputs.get(target)
        return queue.pop(0) if queue else "import os\n"


@pytest.fixture(autouse=True)
def _isolate_imports(monkeypatch):
    monkeypatch.delenv("OPENWEATHER_API_KEY", raising=False)
    saved_path = list(sys.path)
    saved_modules = set(sys.modules)
    saved_bytecode_flag = sys.dont_write_bytecode
    yield
    for name in list(sys.modules):
        if name not in saved_modules and (name.startswith("_arch_component_") or name.startswith("_shim_")):
            del sys.modules[name]
    sys.path[:] = saved_path
    sys.dont_write_bytecode = saved_bytecode_flag


def _client(ws):
    path = ws / "src" / "app.py"
    mod_name = "_shim_" + uuid.uuid4().hex
    spec = importlib.util.spec_from_file_location(mod_name, str(path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module.app.test_client()


def _resp(status, body):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = body
    return r


def _build(tmp_path, package, outputs):
    ws = tmp_path / "ws"
    ws.mkdir()
    events = []
    client = _ByTarget(outputs)
    run_build(package_path=package, workspace=str(ws), ollama=client, emit=lambda e, p: events.append((e, p)))
    return ws, events, client


def _mvp_build(tmp_path, app_routes):
    return _build(tmp_path, MVP, {"src/app-routes.py": app_routes, "src/health-handler.py": [HEALTH_OK]})


def _payload(events, name, component_id=None):
    for e, p in events:
        if e == name and (component_id is None or p.get("component_id") == component_id):
            return p
    raise AssertionError(f"no {name} event")


def test_parse_backfills_assumed_routes():
    pkg = parse_build_package(MVP)
    assert pkg.spec["api"][0] == "/healthz endpoint"
    assert pkg.spec["api"][-2:] == EXPECTED_MVP
    assert pkg.assumed_routes == EXPECTED_MVP
    assert pkg.route_owner is None
    assert pkg.secret_env == ["OPENWEATHER_API_KEY"]


def test_parse_leaves_real_route_package_unchanged():
    pkg = parse_build_package(RUN1)
    assert pkg.assumed_routes == []
    assert pkg.spec["api"] == yaml.safe_load(open(RUN1))["spec"]["api"]


def test_parse_does_not_duplicate_assumed_lines(tmp_path):
    data = yaml.safe_load(open(MVP))
    data["spec"]["api"] = list(data["spec"]["api"]) + EXPECTED_MVP
    path = tmp_path / "pkg.yaml"
    path.write_text(yaml.safe_dump(data))
    pkg = parse_build_package(str(path))
    assert len(pkg.spec["api"]) == 5
    assert pkg.assumed_routes == EXPECTED_MVP


def test_run_build_synthesizes_app_routes_owner(tmp_path):
    ws, events, client = _mvp_build(tmp_path, [GOOD])
    assert _payload(events, "build:start")["total_components"] == 7
    assert (ws / "src" / "app-routes.py").read_text() == GOOD
    assert _payload(events, "build:component:done", "app-routes")["attempts"] == 1
    assert len(client.prompts["src/app-routes.py"]) == 1


def test_owner_prompt_sections_in_order(tmp_path):
    ws, events, client = _mvp_build(tmp_path, [GOOD])
    p = client.prompts["src/app-routes.py"][0]
    assert "- " + EXPECTED_MVP[0] in p
    assert "- " + EXPECTED_MVP[1] in p
    assert ("Upstream API facts from the spec:\n- The spec names no upstream URL. The credential variable "
            "OPENWEATHER_API_KEY identifies the provider") in p
    assert "- Lines that start with ASSUMED ROUTE are the route contract" in p
    assert "- The app shell already serves GET /healthz. Do not define it.\n" in p
    assert (p.index("Application spec (this file must implement all of it):")
            < p.index("Upstream API facts from the spec:")
            < p.index("Rules for this file:")
            < p.index("External API credential:"))
    assert "Implement every other route in the API section" not in p
    assert p.endswith("Produce src/app-routes.py now.")


def _other_role_build(tmp_path, outputs):
    """Drive the role-other path directly: Python packages drop decomposer handlers, but a surviving handler
    (route_owner set, non-owner id) must still defer routes."""
    pkg = parse_build_package(MVP)
    pkg.route_owner = "app-routes"
    comp = next(c for wave in pkg.waves for c in wave if c["id"] == "health-handler")
    ws = tmp_path / "ws"
    ws.mkdir()
    client = _ByTarget(outputs)
    _build_component(comp, pkg, str(ws), client, "python3.12", lambda e, p: None)
    return client


def test_other_handler_prompt_defers_routes(tmp_path):
    client = _other_role_build(tmp_path, {"src/health-handler.py": [HEALTH_OK]})
    h = client.prompts["src/health-handler.py"][0]
    assert "Every HTTP route, including GET /, is served by src/app-routes.py." in h
    assert "bp = Blueprint('health_handler', __name__)" in h
    assert "Application spec (this file must implement all of it):" not in h
    assert "ASSUMED ROUTE" not in h


def test_owner_is_always_synthetic_app_routes(tmp_path):
    pkg_path = tmp_path / "pkg.yaml"
    pkg_path.write_text(WEATHER_SPEC_YAML)
    ws, events, client = _build(tmp_path, str(pkg_path), {"src/app-routes.py": [GOOD]})
    assert _payload(events, "build:start")["total_components"] == 1
    assert (ws / "src" / "app-routes.py").exists()
    assert "src/weather-handler.py" not in client.prompts
    assert "Lines that start with ASSUMED ROUTE are the route contract" in client.prompts["src/app-routes.py"][0]


def test_other_handler_defining_routes_is_rejected_and_retried(tmp_path):
    bad = "from flask import Blueprint\n\nbp = Blueprint('health_handler', __name__)\n\n@bp.get('/healthz')\ndef h():\n    return 'ok'\n"
    client = _other_role_build(tmp_path, {"src/health-handler.py": [bad, HEALTH_OK]})
    ps = client.prompts["src/health-handler.py"]
    assert len(ps) == 2
    assert "This file must not define HTTP routes; the route owner serves them." in ps[1]


def test_assumed_routes_drop_decomposer_handlers(tmp_path, capsys):
    pkg_path = tmp_path / "pkg.yaml"
    pkg_path.write_text(WEATHER_SPEC_YAML.replace(
        "dag:\n", "dag:\n  weather-service: {type: service, wave: 0, constraints: [], prompt: \"p\"}\n"))
    ws, events, client = _build(tmp_path, str(pkg_path), {"src/app-routes.py": [GOOD]})
    assert "src/weather-handler.py" not in client.prompts
    assert "src/health-handler.py" not in client.prompts
    err = capsys.readouterr().err
    assert "[Builder] dropped handler weather-handler: route owner app-routes serves all routes" in err
    assert "[Builder] dropped handler health-handler: route owner app-routes serves all routes" in err
    pkg = parse_build_package(str(pkg_path))
    _assign_route_owner(pkg)
    comps = [c for wave in pkg.waves for c in wave]
    assert [c["id"] for c in comps if c["type"] == "handler"] == ["app-routes"]
    assert any(c["id"] == "weather-service" for c in comps)
    assert pkg.route_owner == "app-routes"
    assert events[-1][0] == "build:complete"


def test_dropped_handler_leaving_empty_wave_still_builds(tmp_path):
    pkg_path = tmp_path / "pkg.yaml"
    pkg_path.write_text(WEATHER_SPEC_YAML.replace("wave: 1", "wave: 0").replace(
        "dag:\n", "dag:\n  weather-service: {type: service, wave: 1, constraints: [], prompt: \"p\"}\n"
        "  health-handler2: {type: handler, wave: 2, constraints: [], prompt: \"p\"}\n"))
    ws, events, client = _build(tmp_path, str(pkg_path), {"src/app-routes.py": [GOOD]})
    pkg = parse_build_package(str(pkg_path))
    _assign_route_owner(pkg)
    assert any(len(w) == 0 for w in pkg.waves[:-1]) or pkg.waves[0][0]["id"] != "app-routes"
    assert (ws / "src" / "app-routes.py").exists()
    assert events[-1][0] == "build:complete"


def test_no_assumed_routes_keeps_handlers():
    pkg = parse_build_package(RUN1)
    before = [[dict(c) for c in wave] for wave in pkg.waves]
    _assign_route_owner(pkg)
    assert pkg.waves == before
    assert pkg.route_owner is None
    assert any(c["type"] == "handler" for wave in pkg.waves for c in wave)


def test_template_copy_is_rejected_and_retried(tmp_path):
    ws, events, client = _mvp_build(tmp_path, [COPY, COPY, GOOD])
    ps = client.prompts["src/app-routes.py"]
    assert len(ps) == 3
    assert ps[1] == ps[0] + (
        "\n\nYour previous output was rejected: it contains 'example.com', which comes from the example "
        "file shape, not from the spec; replace every example name, URL and <UPPER_CASE> token with what "
        "the spec says. Output the complete corrected file now, following every instruction above.")
    assert ps[2] == ps[1]
    assert (ws / "src" / "app-routes.py").read_text() == GOOD
    assert _payload(events, "build:component:done", "app-routes")["attempts"] == 3


def test_owner_fails_after_three_rejections(tmp_path):
    ws, events, client = _mvp_build(tmp_path, [COPY, COPY, COPY])
    errors = [p for e, p in events if e == "build:component:error" and p["component_id"] == "app-routes"]
    assert len(errors) == 1
    assert errors[0]["attempts"] == 3
    assert "example.com" in errors[0]["error"]
    assert not (ws / "src" / "app-routes.py").exists()
    assert events[-1][0] == "build:complete"


def test_built_owner_serves_contract(tmp_path, monkeypatch):
    ws, events, client = _mvp_build(tmp_path, [GOOD])
    c = _client(ws)
    assert c.get("/healthz").status_code == 200
    page = c.get("/")
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert '<select id="city">' in html
    assert html.count("<option") == 10
    assert 'id="clock"' not in html
    r = c.get("/api/weather")
    assert (r.status_code, r.get_json()) == (400, {"error": "city is required"})
    assert c.get("/api/weather?city=London").status_code == 500
    monkeypatch.setenv("OPENWEATHER_API_KEY", "dummy-test-value")
    with patch("requests.get", return_value=_resp(401, {"cod": 401})):
        r = c.get("/api/weather?city=London")
    assert (r.status_code, r.get_json()) == (502, {"error": "upstream unavailable"})
    ok = {"main": {"temp": 11.2, "humidity": 81}, "weather": [{"description": "light rain"}], "wind": {"speed": 4.1}}
    with patch("requests.get", return_value=_resp(200, ok)):
        r = c.get("/api/weather?city=London")
    assert r.status_code == 200
    assert r.get_json() == {"temperature": 11.2, "conditions": "light rain", "humidity": 81, "wind": 4.1}


def test_javascript_package_gets_no_route_owner(tmp_path):
    pkg_path = tmp_path / "pkg.yaml"
    pkg_path.write_text("""\
metadata: {name: w, max_parallelism: 1}
spec:
  purpose: ["simple weather web app", "user picks one of 10 major cities from a dropdown"]
  api: ["/healthz endpoint"]
  tech_stack: ["Language: JavaScript (ES2022)"]
dag:
  weather-handler: {type: handler, wave: 0, constraints: [], prompt: "p"}
""")
    assert len(parse_build_package(str(pkg_path)).assumed_routes) == 2
    ws = tmp_path / "ws"
    ws.mkdir()
    ollama = MagicMock()
    ollama.generate.return_value = "```javascript\nconsole.log('ok');\n```"
    run_build(package_path=str(pkg_path), workspace=str(ws), ollama=ollama, emit=lambda e, p: None)
    assert ollama.generate.call_count == 1
    assert "Rules for this file:" not in ollama.generate.call_args[0][0]
    assert not (ws / "src" / "app-routes.js").exists()


def test_handler_attempt_budget_is_three(tmp_path):
    pkg_path = tmp_path / "pkg.yaml"
    pkg_path.write_text("""\
metadata: {name: w, max_parallelism: 1}
spec:
  tech_stack: ["Python 3.12"]
dag:
  h-handler: {type: handler, wave: 0, constraints: [], prompt: "p"}
""")
    ws, events, client = _build(tmp_path, str(pkg_path),
                                {"src/h-handler.py": ["def f(:\n", "def f(:\n", "import os\n"]})
    assert len(client.prompts["src/h-handler.py"]) == 3
    assert _payload(events, "build:component:done", "h-handler")["attempts"] == 3


def test_default_role_prompt_unchanged_by_new_kwargs():
    pkg = parse_build_package(RUN1)
    comp = next(c for wave in pkg.waves for c in wave if c["id"] == "weather-handler")
    args = (comp, "python", "Python 3.12", ["flask", "requests"], "src/weather-handler.py")
    assert wrap_prompt(*args, spec=pkg.spec) == wrap_prompt(*args, spec=pkg.spec, route_role=None, owner_relpath=None)


def test_build_start_event_lists_assumed_routes(tmp_path):
    ws, events, client = _mvp_build(tmp_path, [GOOD])
    assert _payload(events, "build:start")["assumed_routes"] == EXPECTED_MVP
    ws2 = tmp_path / "ws2"
    ws2.mkdir()
    events2 = []
    run_build(package_path=RUN1, workspace=str(ws2), ollama=_ByTarget({}), emit=lambda e, p: events2.append((e, p)))
    assert "assumed_routes" not in _payload(events2, "build:start")
