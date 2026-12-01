"""Decompose surfaces the assumed route contract in the wave plan, markdown, dict and build package."""
import hashlib
import json
import uuid
from pathlib import Path

import yaml

from architect import webapp
from architect.decomposer import DecompositionEngine
from architect.llm_judge import QUERY_FUNCTIONS, ProjectPhase, ProviderConfig, ProviderType

FIX = Path(__file__).parent / "fixtures"
MD = (FIX / "build_routes_mvp" / "spec.md").read_text()
EXPECTED_MVP = [
    'ASSUMED ROUTE: GET / returns an HTML page with a dropdown (<select id="city">) of exactly 10 major cities; choosing an option calls GET /api/weather?city=<name> and shows temperature, conditions, humidity and wind.',
    'ASSUMED ROUTE: GET /api/weather?city=<name> returns status 200 with JSON keys "temperature", "conditions", "humidity", "wind" with temperature in degrees Celsius (metric units); a missing or empty city returns 400 with JSON {"error": "city is required"}; a missing API key returns 500 with JSON {"error": "API key not configured"}; an upstream failure returns 502 with JSON {"error": "upstream unavailable"}.',
]


def _plan():
    return DecompositionEngine(phase=ProjectPhase.POC).decompose(MD)


def test_regex_path_sets_assumed_routes():
    assert _plan().assumed_routes == EXPECTED_MVP


def test_llm_path_sets_same_assumed_routes(monkeypatch):
    def fake(cfg, prompt, system_prompt=None, **kw):
        return {"components": [{"id": "health-handler", "name": "HealthHandler", "type": "handler",
                                "description": "d", "channels": ["api"], "constraints": ["/healthz endpoint"],
                                "interfaces_provided": [], "interfaces_consumed": [], "complexity": "low"}],
                "dependencies": []}

    monkeypatch.setitem(QUERY_FUNCTIONS, ProviderType.OLLAMA, fake)
    engine = DecompositionEngine(
        phase=ProjectPhase.POC,
        llm_config=ProviderConfig(type=ProviderType.OLLAMA, model="gemma4:e4b", base_url="http://ollama.invalid"),
    )
    plan = engine.decompose(MD)
    assert engine.method_used == "ollama:gemma4:e4b"
    assert plan.assumed_routes == EXPECTED_MVP


def test_build_package_lists_assumed_routes_under_api():
    api = yaml.safe_load(_plan().to_build_package(MD))["spec"]["api"]
    assert api[0] == "/healthz endpoint"
    assert api[-2:] == EXPECTED_MVP
    assert len(api) == 5


def test_build_package_only_inserts_assumed_lines():
    pkg = _plan().to_build_package(MD)
    kept = "\n".join(l for l in pkg.split("\n") if "ASSUMED ROUTE:" not in l)
    assert hashlib.sha256(kept.encode("utf-8")).hexdigest() == "dacea3c31fe63bb5a750c953325c430d421d92c97cf2f1179334db7a851eb781"


def test_spec_with_routes_package_is_byte_identical():
    t4 = (FIX / "weather_t4_spec.md").read_text()
    plan = DecompositionEngine(phase=ProjectPhase.POC).decompose(t4)
    assert hashlib.sha256(plan.to_build_package(t4).encode("utf-8")).hexdigest() == "23b30358e1a79b600a57b56e3a47ae7bbdf42fe3297f44e48b60ea869b8c4982"
    assert plan.assumed_routes == []


def test_spec_without_api_section_gets_api_key():
    md = ("# Dense Architecture Specification\n\n## Purpose\n- simple weather web app for a training demo\n"
          "- user picks one of 10 major cities from a dropdown\n"
          "- sees the current temperature, conditions, humidity and wind\n\n## Tech Stack\n- Python\n")
    plan = DecompositionEngine(phase=ProjectPhase.POC).decompose(md)
    api = yaml.safe_load(plan.to_build_package(md))["spec"]["api"]
    assert len(api) == 2
    assert all(x.startswith("ASSUMED ROUTE: ") for x in api)
    assert "500" not in api[1]
    assert "502" not in api[1]


def test_markdown_and_dict_show_assumed_routes():
    plan = _plan()
    assert "## Assumed Routes\n- " + EXPECTED_MVP[0] in plan.to_markdown()
    assert plan.to_dict()["assumed_routes"] == EXPECTED_MVP
    json.dumps(plan.to_dict())


def test_api_decompose_route_returns_assumed_routes(monkeypatch):
    monkeypatch.setattr(webapp, "_global_config", ProviderConfig(type=ProviderType.REGEX))
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as c:
        r = c.post("/api/decompose", json={"spec_text": MD, "phase": "poc", "sid": uuid.uuid4().hex})
    assert r.status_code == 200
    body = r.get_json()
    assert body["wave_plan"]["assumed_routes"] == EXPECTED_MVP
    assert EXPECTED_MVP[0].replace('"', '\\"') in body["build_package"]
    assert "## Assumed Routes" in body["markdown"]
