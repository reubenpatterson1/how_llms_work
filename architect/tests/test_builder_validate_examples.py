"""Example-copy and route-owner validation in validate_generated_code, plus template neutrality."""
import re
from pathlib import Path

import pytest

from architect import builder
from architect.builder import _load_shape_template, validate_generated_code

FIX = Path(__file__).parent / "fixtures" / "build_routes_mvp"
TEMPLATE_DIR = Path(builder.__file__).parent / "builder_templates"
COPY = (FIX / "app-routes-template-copy.py.txt").read_text()
GOOD = (FIX / "app-routes-good.py.txt").read_text()
S = ["OPENWEATHER_API_KEY"]


def test_template_copy_rejected_names_example_com():
    r = validate_generated_code(COPY, "python", S, check_examples=True)
    assert r.startswith("it contains 'example.com', which comes from the example file shape")


def test_example_checks_are_opt_in():
    assert validate_generated_code(COPY, "python", S) is None


@pytest.mark.parametrize("code,label", [
    ("U = 'https://api.example.com/v1'\n", "example.com"),
    ("K = 'EXAMPLE_API_KEY'\n", "EXAMPLE_API_KEY"),
    ("U = '/api/items'\n", "/api/items"),
    ("T = 'Item lookup'\n", "Item lookup"),
    ("def get_thing():\n    return 1\n", "get_thing"),
    ("class Thing:\n    pass\n", "class Thing"),
    ("N = '<RESOURCE>'\n", "<RESOURCE>"),
])
def test_each_marker_rejected(code, label):
    assert repr(label) in validate_generated_code(code, "python", None, check_examples=True)


@pytest.mark.parametrize("code,spec_text", [
    ("U = '/api/items'\n", "GET /api/items lists items"),
    ("T = 'Item lookup'\n", "an item catalogue"),
    ("class Thing:\n    pass\n", "tracks things"),
])
def test_noun_markers_exempt_when_spec_uses_noun(code, spec_text):
    assert validate_generated_code(code, "python", None, check_examples=True, spec_text=spec_text) is None


def test_blueprint_named_items_is_accepted():
    assert validate_generated_code("from flask import Blueprint\nbp = Blueprint('items', __name__)\n",
                                   "python", None, check_examples=True) is None


def test_route_owner_requires_bp():
    r = validate_generated_code("x = 1\n", "python", None, route_owner_paths=["/"])
    assert "bp = Blueprint('app_routes', __name__)" in r


def test_route_owner_requires_every_route():
    code = ("from flask import Blueprint\nbp = Blueprint('app_routes', __name__)\n\n\n"
            "@bp.get('/')\ndef index():\n    return 'x'\n")
    r = validate_generated_code(code, "python", None, route_owner_paths=["/", "/api/weather"])
    assert "not defined: /api/weather" in r
    assert "@bp.get('/api/weather')" in r


def test_route_owner_accepts_route_decorator_variants():
    code = ("from flask import Blueprint\nbp = Blueprint('app_routes', __name__)\n\n\n"
            "@bp.route('/', methods=['GET'])\ndef index():\n    return 'x'\n\n\n"
            "@bp.route(\"/api/weather\")\ndef w():\n    return 'y'\n")
    assert validate_generated_code(code, "python", None, route_owner_paths=["/", "/api/weather"]) is None


def test_route_owner_requires_secret_read_when_calling_upstream():
    code = ("import requests\nfrom flask import Blueprint\nbp = Blueprint('app_routes', __name__)\n\n\n"
            "@bp.get('/')\ndef index():\n    return 'x'\n\n\n"
            "@bp.get('/api/weather')\ndef w():\n    return requests.get('https://u.invalid', timeout=5).text\n")
    paths = ["/", "/api/weather"]
    r = validate_generated_code(code, "python", S, route_owner_paths=paths)
    assert "os.environ.get('OPENWEATHER_API_KEY')" in r
    assert validate_generated_code(code, "python", None, route_owner_paths=paths) is None


def test_route_owner_checks_off_when_paths_none():
    assert validate_generated_code("x = 1\n", "python", None, check_examples=True) is None


def test_good_owner_fixture_passes_all_checks():
    assert validate_generated_code(GOOD, "python", S, check_examples=True, spec_text="",
                                   route_owner_paths=["/", "/api/weather"]) is None


def test_template_placeholders_match_set():
    for path in TEMPLATE_DIR.glob("*.txt"):
        for tok in re.findall(r"<([A-Z][A-Z0-9_]*)>", path.read_text()):
            assert tok in builder._TEMPLATE_PLACEHOLDERS, (path.name, tok)


def test_templates_have_no_old_example_names():
    old = ["example.com", "get_thing", "getThing", "class Thing", "/api/items", "Item lookup",
           "EXAMPLE_API_KEY", "'result': 'value'", "result: 'value'", "'/path'"]
    for path in TEMPLATE_DIR.glob("*.txt"):
        text = path.read_text()
        for name in old:
            assert name not in text, (path.name, name)


@pytest.mark.parametrize("t", ["handler", "service", "model", "config", "middleware"])
def test_verbatim_python_template_copies_fail(t):
    assert validate_generated_code(_load_shape_template(t, "python"), "python", None, check_examples=True) is not None


def test_middleware_python_template_is_used():
    text = (TEMPLATE_DIR / "middleware_python.txt").read_text().strip()
    assert _load_shape_template("middleware", "python") == text
    assert "requests.get" not in text


_BP = "from flask import Blueprint\n\nbp = Blueprint('app_routes', __name__)\n\n"


def _owner(code, paths):
    return validate_generated_code(code, "python", route_owner_paths=paths)


def test_route_owner_trailing_slash_normalized():
    assert _owner(_BP + "@bp.get('/api/x/')\ndef f():\n    return 'a'\n", ["/api/x"]) is None
    assert _owner(_BP + "@bp.get('/api/x')\ndef f():\n    return 'a'\n", ["/api/x/"]) is None


def test_route_owner_accepts_fstring_prefixed_path():
    assert _owner(_BP + "@bp.get(f'/api/x')\ndef f():\n    return 'a'\n", ["/api/x"]) is None


def test_route_owner_accepts_annotated_bp():
    code = ("from flask import Blueprint\n\nbp: Blueprint = Blueprint('app_routes', __name__)\n\n"
            "@bp.get('/api/x')\ndef f():\n    return 'a'\n")
    assert _owner(code, ["/api/x"]) is None


def test_route_owner_accepts_url_prefix():
    code = ("from flask import Blueprint\n\nbp = Blueprint('app_routes', __name__, url_prefix='/api')\n\n"
            "@bp.get('/x')\ndef f():\n    return 'a'\n")
    assert _owner(code, ["/api/x"]) is None
    assert _owner(code, ["/api/y"]) is not None


def test_forbid_routes_rejects_decorators():
    code = _BP + "@bp.route('/healthz')\ndef f():\n    return 'a'\n"
    assert validate_generated_code(code, "python", forbid_routes=True) == (
        "This file must not define HTTP routes; the route owner serves them.")
    assert validate_generated_code(_BP, "python", forbid_routes=True) is None
    assert validate_generated_code(code, "python") is None


def test_js_placeholder_token_rejected():
    assert validate_generated_code("const k = process.env.<SECRET_ENV_VAR>;\n", "javascript") is not None
    assert validate_generated_code("const k = process.env.WEATHER_KEY;\n", "javascript") is None
