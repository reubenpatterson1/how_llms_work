import os
import textwrap
from unittest.mock import MagicMock

from architect.builder import (
    _secret_env_names, parse_build_package, run_build, validate_generated_code, wrap_prompt,
)
from architect.channels import ChannelRegistry
from architect.intake import IntakeEngine, SECRET_QUESTION

HELLO_PKG = os.path.join(os.path.dirname(os.path.dirname(__file__)), "examples",
                         "hello-world-build-package.yaml")
WEATHER_DESC = "A page that shows current weather for that city from the openweather API"


def _engine(description, language=True):
    eng = IntakeEngine(ChannelRegistry(), threshold=0.6)
    for ch in eng.registry.channels.values():
        for sub in ch.sub_dimensions.values():
            sub.resolution = 0.9
    if language:
        eng.registry.channels["tech_stack"].sub_dimensions["language"].update(0.9, "Language: Python")
    eng._app_description = description
    eng._response_count = 1
    return eng


def _markers(eng):
    return [c for c in eng.registry.channels["tech_stack"].constraints
            if c.startswith("Secret env var:")]


def _ask(eng):
    assert eng._next_question() == SECRET_QUESTION


# --- detection ---

def test_openweather_description_asks():
    assert _engine(WEATHER_DESC)._next_question() == SECRET_QUESTION


def test_no_credential_cues_never_asks():
    assert ("tech_stack", "secret_env") not in _engine("a weather app")._missing_required()
    assert ("tech_stack", "secret_env") not in _engine("a REST API for todos")._missing_required()


def test_description_with_declared_name_never_asks():
    eng = _engine("Calls the mapbox API; key in MAPBOX_TOKEN")
    eng.capture_secret_name("Calls the mapbox API; key in MAPBOX_TOKEN")
    assert _markers(eng) and "MAPBOX_TOKEN" in _markers(eng)[0]
    assert ("tech_stack", "secret_env") not in eng._missing_required()


# --- answers ---

def test_full_name_answer_records_marker():
    eng = _engine(WEATHER_DESC)
    _ask(eng)
    eng.capture_secret_name("OPENWEATHERMAP_API_KEY")
    assert "OPENWEATHERMAP_API_KEY" in _markers(eng)[0]
    assert eng._missing_required() == []


def test_lowercase_name_after_asked():
    eng = _engine(WEATHER_DESC)
    _ask(eng)
    eng.capture_secret_name("owm_key")
    assert "Secret env var: OWM_KEY" in _markers(eng)[0]


def test_no_key_needed():
    eng = _engine(WEATHER_DESC)
    _ask(eng)
    eng.capture_secret_name("no key needed")
    assert "Secret env var: none" in _markers(eng)[0]
    assert eng._missing_required() == []


def test_skip_twice_defaults_to_stem():
    eng = _engine(WEATHER_DESC)
    for _ in range(2):
        _ask(eng)
        eng.capture_secret_name("skip")
        assert not _markers(eng)
    eng._next_question()
    assert "OPENWEATHER_API_KEY (defaulted" in _markers(eng)[0]


def test_generic_external_api_defaults_to_none_marker():
    eng = _engine("It queries an external API for data")
    for _ in range(2):
        _ask(eng)
        eng.capture_secret_name("skip")
    eng._next_question()
    assert "Secret env var: none" in _markers(eng)[0]
    assert "EXTERNAL_API_KEY" not in _markers(eng)[0]


def test_bare_no_answers_clear_gate():
    for ans in ("none", "N/A", "nope", "Not needed."):
        eng = _engine("It queries an external API for data")
        _ask(eng)
        eng.capture_secret_name(ans)
        assert "Secret env var: none" in _markers(eng)[0], ans
    for ans in ("skip", "idk", "dont know"):
        eng = _engine("It queries an external API for data")
        _ask(eng)
        eng.capture_secret_name(ans)
        assert not _markers(eng), ans


def test_no_api_key_needed_phrase_is_not_a_name():
    eng = _engine(WEATHER_DESC)
    _ask(eng)
    eng.capture_secret_name("no API_KEY needed")
    assert "Secret env var: none" in _markers(eng)[0]


def test_unasked_generic_token_not_captured():
    eng = _engine("sessions signed with SECRET_KEY")
    eng.capture_secret_name("sessions signed with SECRET_KEY")
    assert not _markers(eng)


def test_false_positives_never_ask():
    for d in ("users authenticate with credentials", "store the app id",
              "Clients call the todo API", "Exposes a public REST API",
              "using the Flask API"):
        assert ("tech_stack", "secret_env") not in _engine(d)._missing_required(), d


def test_recording_leaves_resolution_and_density_unchanged():
    eng = _engine(WEATHER_DESC)
    ch = eng.registry.channels["tech_stack"]
    res, dens = ch.resolution, eng.registry.overall_density_score()
    _ask(eng)
    eng.capture_secret_name("OPENWEATHER_API_KEY")
    assert _markers(eng)
    assert ch.resolution == res
    assert eng.registry.overall_density_score() == dens


# --- _secret_env_names ---

def test_names_without_marker_scan_tokens_order_dedupe():
    spec = {"purpose": ["uses B_TOKEN and A_KEY", "A_KEY again", "YOUR_API_KEY placeholder",
                        "SECRET_KEY and API_KEY are generic", 5]}
    dag = {"c": {"constraints": ["reads C_SECRET"], "prompt": "also D_PASSWORD"}, "d": {}}
    assert _secret_env_names(spec, dag) == ["B_TOKEN", "A_KEY", "C_SECRET", "D_PASSWORD"]


def test_marker_wins_over_tokens():
    spec = {"tech_stack": ["Secret env var: OWM_KEY (x)", "sessions signed with SECRET_KEY"],
            "constraints": ["Never log the API_KEY or PASSWORD_HASH"]}
    assert _secret_env_names(spec, {}) == ["OWM_KEY"]


def test_none_marker_alone_is_empty():
    spec = {"tech_stack": ["Secret env var: none (no credential)"], "x": ["uses A_KEY"]}
    assert _secret_env_names(spec, {}) == []


def test_hello_world_package_declares_name():
    assert parse_build_package(HELLO_PKG).secret_env == ["OPENWEATHER_API_KEY"]


def test_round_trip_marker_to_build_package(tmp_path):
    from architect.decomposer import DecompositionEngine
    from architect.spec_generator import SpecGenerator
    from architect.channels import ChannelRegistry
    eng = _engine(WEATHER_DESC)
    _ask(eng)
    eng.capture_secret_name("OPENWEATHER_API_KEY")
    md = SpecGenerator(eng.registry).generate()
    assert "Secret env var: OPENWEATHER_API_KEY" in md
    plan = DecompositionEngine().decompose(md)
    pkg = tmp_path / "p.yaml"
    pkg.write_text(plan.to_build_package(md))
    assert parse_build_package(str(pkg)).secret_env == ["OPENWEATHER_API_KEY"]


# --- wrap_prompt ---

def test_wrap_prompt_credentials():
    comp = {"id": "svc", "type": "service", "prompt": "p", "constraints": []}
    base = wrap_prompt(comp, "python", "Python 3", ["flask"], "src/svc.py")
    assert base == wrap_prompt(comp, "python", "Python 3", ["flask"], "src/svc.py", secret_names=None)
    out = wrap_prompt(comp, "python", "Python 3", ["flask"], "src/svc.py", secret_names=["MY_KEY"])
    assert "External API credential: read it only from this environment variable, " \
           "spelled exactly: MY_KEY. Use os.environ.get('MY_KEY') and no other variable name " \
           "for the API key." in out
    assert "EXAMPLE_API_KEY" not in out
    js = wrap_prompt(comp, "javascript", "Node 20", ["express"], "src/svc.js", secret_names=["MY_KEY"])
    assert "process.env.MY_KEY" in js


# --- validate_generated_code ---

def test_validate_env_reads():
    names = ["OPENWEATHER_API_KEY"]
    assert "OPENWEATHERMAP_API_KEY" in validate_generated_code(
        "import os\nk = os.environ.get('OPENWEATHERMAP_API_KEY')\n", "python", names)
    assert validate_generated_code(
        "import os\nk = os.environ.get('OPENWEATHER_API_KEY')\n", "python", names) is None
    assert validate_generated_code(
        "import os\np = os.environ['PORT']\n", "python", names) is None
    assert validate_generated_code(
        "import os\nk = os.environ.get('OPENWEATHER_API_KEY', 'YOUR_API_KEY')\n", "python", names) is None
    assert "FOO_API_TOKEN" in validate_generated_code(
        "const t = process.env.FOO_API_TOKEN;\n", "javascript", names)
    assert "'API_KEY'" in validate_generated_code(
        "import os\nk = os.environ.get('API_KEY')\n", "python", names)
    for ok in ("SECRET_KEY", "JWT_SECRET", "PWD", "DB_PASSWORD"):
        assert validate_generated_code(
            f"import os\nk = os.environ.get('{ok}')\n", "python", names) is None, ok
    assert validate_generated_code(
        "import os\nk = os.environ.get('ANY_KEY')\n", "python", None) is None


# --- retry ---

def test_run_build_retries_on_wrong_env_name(tmp_path):
    pkg_yaml = textwrap.dedent("""
    metadata:
      name: app
      max_parallelism: 1
    spec:
      tech_stack:
        - "Language: Python"
        - "Secret env var: OPENWEATHER_API_KEY (read it)"
    dag:
      svc:
        name: svc
        type: service
        wave: 0
        complexity: low
        constraints: []
        prompt: "p"
    """)
    pkg = tmp_path / "pkg.yaml"
    pkg.write_text(pkg_yaml)
    ws = tmp_path / "ws"
    ws.mkdir()
    outputs = iter([
        "import os\nK = os.environ.get('OPENWEATHERMAP_API_KEY')\n",
        "import os\nK = os.environ.get('OPENWEATHER_API_KEY')\n",
    ])
    client = MagicMock()
    client.generate = lambda prompt: next(outputs)
    events = []
    run_build(str(pkg), str(ws), client, lambda e, p: events.append((e, p)), runtime="Python 3")
    done = [p for e, p in events if e == "build:component:done"]
    assert done and done[0]["attempts"] == 2
    assert (ws / "src" / "svc.py").exists()
    assert (ws / ".env.example").read_text() == "OPENWEATHER_API_KEY=\n"
