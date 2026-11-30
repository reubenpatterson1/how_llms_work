import os
import uuid

import pytest

from architect.builder import _detect_language
from architect.channels import ChannelRegistry
from architect.intake import IntakeEngine, LANGUAGE_QUESTION
from architect.webapp import app

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "poc_no_language_build_package.yaml")
WORKSPACES = os.path.join(os.path.dirname(os.path.dirname(__file__)), "workspaces")


@pytest.mark.parametrize("lines,expected", [
    (["Python 3.12, returns JSON"], "python"),
    (["Flask API with Node tooling"], "python"),
    (["Node.js with Express"], "javascript"),
    (["Language: Python"], "python"),
    (["Language: JavaScript", "uses flask"], "javascript"),
])
def test_detect_language_ok(lines, expected):
    assert _detect_language(lines) == expected


@pytest.mark.parametrize("lines", [
    ["Next.js"],
    ["graph nodes, copy, requests"],
    ["No DB for now — deliberate scoping decision"],
])
def test_detect_language_no_match(lines):
    with pytest.raises(ValueError, match="Could not detect a programming language"):
        _detect_language(lines)


def test_detect_language_typescript():
    with pytest.raises(ValueError, match="Unsupported language"):
        _detect_language(["TypeScript"])
    with pytest.raises(ValueError, match="Unsupported language"):
        _detect_language(["Language: Go"])
    assert _detect_language(["TypeScript types for the Python client"]) == "python"
    assert _detect_language(["bundled js"]) == "javascript"


def _set_language(eng, text="Language: Python"):
    eng.registry.channels["tech_stack"].sub_dimensions["language"].update(0.9, text)


def _engine(critical):
    eng = IntakeEngine(ChannelRegistry(), threshold=0.6)
    eng.set_critical_channels(critical)
    eng.set_quality_weight(0.7)
    for ch_id in ("purpose", "data_model", "tech_stack"):
        for sub in eng.registry.channels[ch_id].sub_dimensions.values():
            if (ch_id, sub.name) != ("tech_stack", "language"):
                sub.resolution = 0.9
    eng._response_count = 1
    return eng


def test_intake_requires_language():
    eng = _engine({"purpose", "tech_stack", "data_model"})
    assert eng.is_complete() is False
    assert eng._missing_required() == [("tech_stack", "language")]
    assert eng._next_question() == LANGUAGE_QUESTION
    _set_language(eng)
    assert eng.is_complete() is True
    assert eng._missing_required() == []


def test_intake_gate_applies_without_critical_channels():
    eng = _engine(set())
    assert eng._missing_required() == [("tech_stack", "language")]
    assert eng._next_question() == LANGUAGE_QUESTION
    assert eng.is_complete() is False


def test_first_question_is_not_language_question():
    eng = IntakeEngine(ChannelRegistry(), threshold=0.6)
    assert eng.first_question() != LANGUAGE_QUESTION


def test_framework_alone_satisfies_gate():
    eng = _engine({"purpose", "tech_stack", "data_model"})
    eng.registry.channels["tech_stack"].sub_dimensions["framework"].update(0.9, "Framework: Flask")
    assert eng._missing_required() == []


@pytest.mark.parametrize("answer", ["Node/Express", "JavaScript", "Flask"])
def test_analyzer_answers_clear_gate(answer):
    eng = IntakeEngine(ChannelRegistry(), threshold=0.6)
    eng.process_response("a weather app")
    assert eng._missing_required() == [("tech_stack", "language")]
    eng.process_response(answer)
    assert eng._missing_required() == []


def test_skip_twice_defaults_language():
    eng = IntakeEngine(ChannelRegistry(), threshold=0.6)
    eng.process_response("a weather app")
    eng.process_response("skip")
    assert eng._asked_questions.count(LANGUAGE_QUESTION) >= 2
    assert eng._missing_required() == [("tech_stack", "language")]
    eng._next_question()
    lang = eng.registry.channels["tech_stack"].sub_dimensions["language"]
    assert any("defaulted" in c and "Python 3 with Flask" in c for c in lang.constraints)
    assert lang.resolution >= 0.9
    assert eng._missing_required() == []


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


def test_build_start_rejects_missing_language(client):
    before = set(os.listdir(WORKSPACES)) if os.path.isdir(WORKSPACES) else set()
    with open(FIXTURE) as f:
        text = f.read()
    r = client.post("/build/start", json={"package_text": text})
    assert r.status_code == 400
    assert "Could not detect a programming language" in r.get_json()["error"]
    after = set(os.listdir(WORKSPACES)) if os.path.isdir(WORKSPACES) else set()
    assert after == before


NO_LANG_SPEC = """# Dense Architecture Specification
# Density Score: 0.500

## Purpose
# Resolution: 90%
- Objective: show current weather for the ten largest US cities

## Tech Stack
# Resolution: 50%
- No DB for now — deliberate scoping decision
"""


def test_decompose_rejects_missing_language(client):
    r = client.post("/api/decompose", json={"spec_text": NO_LANG_SPEC, "phase": "poc", "sid": uuid.uuid4().hex})
    assert r.status_code == 400
    body = r.get_json()
    assert body["ok"] is False
    assert "Could not detect a programming language" in body["error"]


def test_decompose_mvp_does_not_gate_language(client, monkeypatch):
    class _Boom(Exception):
        pass

    def fake(*a, **k):
        raise _Boom("reached decompose")

    monkeypatch.setattr("architect.webapp.run_decompose_programmatic", fake)
    r = client.post("/api/decompose", json={"spec_text": NO_LANG_SPEC, "phase": "mvp", "sid": uuid.uuid4().hex})
    assert r.status_code != 400
