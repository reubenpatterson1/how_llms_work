import uuid

import pytest

from architect.intake import IntakeEngine, OPENING_QUESTION, LANGUAGE_QUESTION, GENERIC_TEMPLATES
from architect.channels import ChannelRegistry
from architect.llm_judge import ProjectPhase, PHASE_CHANNEL_WEIGHTS


def _engine(phase=None, poc_defaults=False):
    eng = IntakeEngine(ChannelRegistry(), threshold=0.6)
    if phase is not None:
        eng.set_critical_channels(PHASE_CHANNEL_WEIGHTS[phase]["critical"])
    if poc_defaults:
        eng.auto_resolve_poc_defaults()
    return eng


def test_opening_question_text():
    assert OPENING_QUESTION == (
        "What are you looking to build today? "
        "Describe it in a sentence or two: what it does and who it's for."
    )


def test_fresh_engine_opens_with_opening_question():
    assert _engine().first_question() == OPENING_QUESTION


@pytest.mark.parametrize("phase", list(ProjectPhase))
def test_every_phase_opens_with_opening_question(phase):
    assert _engine(phase).first_question() == OPENING_QUESTION


def test_poc_defaults_do_not_change_the_opening_question():
    eng = _engine(ProjectPhase.POC, poc_defaults=True)
    assert eng.first_question() == OPENING_QUESTION


def test_opening_question_is_recorded_as_asked():
    eng = _engine()
    eng.first_question()
    assert OPENING_QUESTION in eng._asked_questions


def test_opening_question_targets_no_channel():
    eng = _engine()
    eng.first_question()
    assert eng._last_targeted_channel_id is None


def test_after_a_response_first_question_is_a_normal_question():
    eng = _engine(ProjectPhase.POC, poc_defaults=True)
    eng.process_response("a weather app")
    q = eng.first_question()
    assert q != OPENING_QUESTION and q.strip()


def test_first_question_route_in_poc_phase():
    from architect.webapp import app

    sid = f"opening-{uuid.uuid4().hex}"
    with app.test_client() as c:
        r = c.post("/api/phase", json={"phase": "poc", "sid": sid})
        assert r.status_code == 200
        r = c.get(f"/api/first-question?sid={sid}")
        assert r.status_code == 200
        assert r.get_json()["question"] == OPENING_QUESTION


def test_opening_question_consumes_the_first_purpose_template():
    eng = _engine(ProjectPhase.POC, poc_defaults=True)
    eng.first_question()
    assert eng._question_index.get("purpose", 0) >= 1


def test_purpose_template_is_not_asked_after_the_opening_question():
    eng = _engine(ProjectPhase.POC, poc_defaults=True)
    asked = [eng.first_question()]
    for answer in ["A weather dashboard for commuters", "Python with Flask", "none", "none"]:
        asked.append(eng.process_response(answer).next_question)
    assert GENERIC_TEMPLATES["purpose"][0] not in asked
