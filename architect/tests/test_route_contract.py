"""Unit tests for architect/route_contract.py (assumed route contract derivation)."""
import copy
from pathlib import Path

import pytest
import yaml

from architect.decomposer import parse_spec
from architect.route_contract import (
    assumed_route_paths,
    derive_assumed_routes,
    has_real_routes,
    upstream_fact_lines,
)

FIX = Path(__file__).parent / "fixtures"
EXPECTED_MVP = [
    'ASSUMED ROUTE: GET / returns an HTML page with a dropdown (<select id="city">) of exactly 10 major cities; choosing an option calls GET /api/weather?city=<name> and shows temperature, conditions, humidity and wind.',
    'ASSUMED ROUTE: GET /api/weather?city=<name> returns status 200 with JSON keys "temperature", "conditions", "humidity", "wind" with temperature in degrees Celsius (metric units); a missing or empty city returns 400 with JSON {"error": "city is required"}; a missing API key returns 500 with JSON {"error": "API key not configured"}; an upstream failure returns 502 with JSON {"error": "upstream unavailable"}.',
]


def _mvp_spec():
    return yaml.safe_load((FIX / "build_routes_mvp" / "build-package.yaml").read_text())["spec"]


def test_weather_mvp_package_yields_exact_contract():
    assert derive_assumed_routes(_mvp_spec()) == EXPECTED_MVP


def test_dropdown_count_found_on_another_line():
    spec = yaml.safe_load((FIX / "poc_no_language_build_package.yaml").read_text())["spec"]
    assert derive_assumed_routes(spec) == [
        'ASSUMED ROUTE: GET / returns an HTML page with a dropdown (<select id="city">) of exactly 10 largest cities; choosing an option calls GET /api/weather?city=<name> and shows weather.',
        'ASSUMED ROUTE: GET /api/weather?city=<name> returns status 200 with JSON key "weather"; a missing or empty city returns 400 with JSON {"error": "city is required"}; an upstream failure returns 502 with JSON {"error": "upstream unavailable"}.',
    ]


def test_text_input_contract():
    spec = {
        "purpose": ["A stock quote page", "user enters a ticker symbol in a text box", "sees the price and change"],
        "tech_stack": ["Python"],
    }
    assert derive_assumed_routes(spec) == [
        'ASSUMED ROUTE: GET / returns an HTML page with a text input (<input id="symbol">) and a submit button; submitting the input calls GET /api/quote?symbol=<name> and shows price and change.',
        'ASSUMED ROUTE: GET /api/quote?symbol=<name> returns status 200 with JSON keys "price", "change"; a missing or empty symbol returns 400 with JSON {"error": "symbol is required"}.',
    ]


def test_fallback_noun_param_and_fields():
    assert derive_assumed_routes({"purpose": ["internal tool"]}) == [
        'ASSUMED ROUTE: GET / returns an HTML page that calls GET /api/data on load and shows the result.',
        'ASSUMED ROUTE: GET /api/data returns status 200 with a JSON object describing the data.',
    ]


@pytest.mark.parametrize("purpose", [
    "A hello world app that greets the visitor.",
    "A random quote dashboard that shows a quote and author.",
    "A todo list app that shows tasks.",
])
def test_no_control_means_no_query_param(purpose):
    out = derive_assumed_routes({"purpose": [purpose]})
    assert out and not any("?q=" in x or "?" in x.split("calls", 1)[-1] for x in out)
    assert not any("400" in x for x in out)


def test_negated_external_dependencies_add_no_502():
    out = derive_assumed_routes({"purpose": ["A hello world app.", "No external dependencies."]})
    assert not any("502" in x for x in out)
    out = derive_assumed_routes({"purpose": ["A hello world app. No external API."]})
    assert not any("502" in x for x in out)


def test_affirmative_external_api_adds_502():
    out = derive_assumed_routes({"purpose": ["A quote app that calls an external service."]})
    assert any("502" in x for x in out)


def test_bare_api_path_line_is_a_real_route():
    assert has_real_routes(["Endpoint: /api/weather?city=<name> (GET)"])
    assert has_real_routes(["/api/weather"])
    assert not has_real_routes(["/healthz endpoint"])


def _real_route_spec(case):
    if case == "run1":
        return yaml.safe_load((FIX / "build_run1" / "build-package.yaml").read_text())["spec"]
    if case == "hello":
        path = Path(__file__).parent.parent / "examples" / "hello-world-build-package.yaml"
        return yaml.safe_load(path.read_text())["spec"]
    return parse_spec((FIX / "weather_t4_spec.md").read_text())


@pytest.mark.parametrize("case", ["run1", "hello", "t4"])
def test_real_route_specs_yield_nothing(case):
    assert derive_assumed_routes(_real_route_spec(case)) == []


@pytest.mark.parametrize("spec", [
    {"api": ["/healthz endpoint"], "tech_stack": ["Python"]},
    {"purpose": ["PoC scope — success = working demo, formal metrics at MVP"], "api": []},
    {"purpose": ["Objective: [partially specified, 90%]"]},
], ids=["no_purpose", "noise_only", "partial_only"])
def test_no_purpose_yields_nothing(spec):
    assert derive_assumed_routes(spec) == []


def test_existing_assumed_lines_are_not_duplicated():
    spec = {"purpose": ["weather app"], "api": ["ASSUMED ROUTE: GET / returns x"]}
    assert derive_assumed_routes(spec) == []


def test_has_real_routes_ignores_shell_and_assumed_lines():
    assert has_real_routes(["GET /healthz returns 200.", "/healthz endpoint"]) is False
    assert has_real_routes(["GET / serves the page"]) is True
    assert has_real_routes([EXPECTED_MVP[0]]) is False
    assert has_real_routes(None) is False


def test_assumed_route_paths():
    assert assumed_route_paths(EXPECTED_MVP + ["GET /x real"]) == ["/", "/api/weather"]


def test_upstream_fact_lines():
    run1 = yaml.safe_load((FIX / "build_run1" / "build-package.yaml").read_text())["spec"]
    assert ("External dependency: OpenWeather API using URL format: "
            "https://api.openweathermap.org/data/2.5/weather?q=<city>&appid=<key>&units=imperial"
            ) in upstream_fact_lines(run1)
    assert upstream_fact_lines(_mvp_spec()) == []


def test_derivation_is_pure_and_deterministic():
    mvp_spec = _mvp_spec()
    spec = copy.deepcopy(mvp_spec)
    a = derive_assumed_routes(spec)
    b = derive_assumed_routes(spec)
    assert a == b == EXPECTED_MVP
    assert spec == mvp_spec


def test_celsius_phrase_only_when_temperature():
    phrase = "temperature in degrees Celsius (metric units)"
    base = {"purpose": ["simple weather web app", "user picks one of 10 major cities from a dropdown",
                        "sees the current {} and wind"], "api": []}
    with_t = dict(base, purpose=[base["purpose"][0], base["purpose"][1], "sees the current temperature and wind"])
    without = dict(base, purpose=[base["purpose"][0], base["purpose"][1], "sees the current conditions and wind"])
    assert phrase in derive_assumed_routes(with_t)[1]
    assert all(phrase not in line for line in derive_assumed_routes(without))
