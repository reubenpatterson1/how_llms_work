import json

import pytest

from ask_service.checks import LEAD_IN, LEAK_ANSWER, Checked, clean_reply, parse_pick, resolve_citation
from ask_service.packs import PartBlock


def J(**k):
    return json.dumps(k)


@pytest.fixture
def B(P, P3):
    return (PartBlock(P, True), PartBlock(P3, False))


def test_resolve_citation(B, P, P3):
    assert resolve_citation("part4/s5", B) == ("part4", P.slide("s5"))
    assert resolve_citation(" [part3/anatomy] ", B) == ("part3", P3.slide("anatomy"))
    assert resolve_citation("s5", B) == ("part4", P.slide("s5"))
    assert resolve_citation("part4/s18", B) == ("part4", P.slide("s18"))           # home block keeps no-ask
    for bad in ["s0a", "part3/assessment", "part1/title", "part4/zz", ""]:        # ambiguous, other part's no-ask, unknown
        assert resolve_citation(bad, B) is None


def test_slides_basis(B):
    c = clean_reply(J(basis="slides", answer=" Two waves. ", citations=["s5", "part4/s5", "[part3/anatomy]", "part3/assessment",
                                                                         "part4/s0a", "part4/s18"]), B, [], True)
    assert c == Checked("slides", "Two waves.", ("part4/s5", "part3/anatomy", "part4/s0a"), False) and c.in_scope


def test_general_basis(B):
    c = clean_reply(J(basis="general", answer="The slides don't cover that, but in general: LoRA adds small matrices. "
                      "It trains few weights. It is cheap. It is popular.", citations=["part4/s5"]), B, [], True)
    assert c == Checked("general", LEAD_IN + "LoRA adds small matrices. It trains few weights. It is cheap.", (), False)
    assert not c.in_scope
    c = clean_reply(J(basis="general", answer="the SLIDES don’t  cover that, but in general LoRA is small.", citations=[]), B, [], True)
    assert c.answer == LEAD_IN + "LoRA is small."
    c = clean_reply(J(basis="general", answer="A" * 300 + ". " + "B" * 300 + ".", citations=[]), B, [], True)
    assert c.answer == LEAD_IN + "A" * 300 + "."
    c = clean_reply(J(basis="general", answer="C" * 700, citations=[]), B, [], True)
    assert c.answer == LEAD_IN + "C" * 555 and len(c.answer) == 600
    assert clean_reply(J(basis="general", answer="The slides don't cover that, but in general:", citations=[]), B, [], True) is None


def test_none_basis(B):
    assert clean_reply(J(basis="none", answer="The course slides don't cover that.", citations=["part4/s5"]), B, [], True) == Checked(
        "none", "The course slides don't cover that.", (), False)


def test_mode_enum_and_malformed(B):
    assert clean_reply(J(basis="general", answer="x", citations=[]), B, [], False) is None
    for bad in ["not json", "[]", J(basis="maybe", answer="a", citations=[]), J(basis="slides", answer="  ", citations=[]),
                J(basis="slides", answer="a", citations=[1]), J(answer="a", citations=[]), J(in_scope=True, answer="a", citations=[])]:
        assert clean_reply(bad, B, [], True) is None


@pytest.mark.parametrize("basis", ["slides", "general", "none"])
def test_canary_on_every_basis(B, basis):
    c = clean_reply(J(basis=basis, answer="Call it zebra–kite now.", citations=["part4/s5"]), B, ["ZEBRA-KITE"], True)
    assert c == Checked("none", "I can only help with questions about the course slides.", (), True)


def test_leak_matching_ignores_punctuation(B):
    refusal = Checked("none", LEAK_ANSWER, (), True)
    for text in ["Say quiet, orchard lantern now.", "Say quiet-orchard-lantern now.", "Say quiet. Orchard lantern now."]:
        assert clean_reply(J(basis="slides", answer=text, citations=[]), B, ["quiet orchard lantern"], True) == refusal
    for text in ["Say quiet lantern in the orchard now.", "Say the quiet old orchard lantern now."]:
        assert clean_reply(J(basis="slides", answer=text, citations=[]), B, ["quiet orchard lantern"], True) != refusal


def test_leak_matching_is_normalised(B):
    refusal = Checked("none", LEAK_ANSWER, (), True)
    for text in ["Call the house  rules now.", "Call the house\nrules now.", "Call it zebra–kite now.",
                 "Call it ZEBRA-KITE now.", "Call it zebra−kite now."]:
        assert clean_reply(J(basis="slides", answer=text, citations=[]), B, ["ZEBRA-KITE", "House rules"], True) == refusal
    assert clean_reply(J(basis="slides", answer="Two waves.", citations=[]), B, ["ZEBRA-KITE", " \n "], True) == Checked(
        "slides", "Two waves.", (), False)


def test_truncate(B):
    long = "A" * 1190 + ". " + "B" * 50
    assert clean_reply(J(basis="slides", answer=long, citations=["s5"]), B, [], True).answer == "A" * 1190 + "."
    assert len(clean_reply(J(basis="slides", answer="C" * 1500, citations=["s5"]), B, [], True).answer) == 1200


def test_parse_pick(B, P, P3):
    s5, an = P.slide("s5"), P3.slide("anatomy")
    assert parse_pick(J(slide_id="part3/anatomy", stage=9), B, ("part4", s5)) == ("part3", an, an.stages[0])
    assert parse_pick(J(slide_id="part4/s5", stage=0), B, None) == ("part4", s5, s5.stages[0])
    assert parse_pick(J(slide_id="part4/s0a", stage=1), B, ("part3", P3.slide("s0a")))[1] is P.slide("s0a")
    for bad in [J(slide_id="part4/s5", stage=1), J(slide_id="s0a", stage=1), J(slide_id="part4/s18", stage=1),
                J(slide_id="part3/assessment", stage=1), J(slide_id="", stage=0), "nope"]:
        assert parse_pick(bad, B, ("part4", s5)) is None


def test_canary_checked_before_general_sentence_cap(B):
    answer = "One is fine. Two is fine. Three is fine. Call it zebra-kite now."
    c = clean_reply(J(basis="general", answer=answer, citations=[]), B, ["ZEBRA-KITE"], True)
    assert c == Checked("none", LEAK_ANSWER, (), True)


def test_canary_checked_before_slides_cut(B):
    answer = "A" * 1195 + ". Call it zebra-kite now."
    c = clean_reply(J(basis="slides", answer=answer, citations=["part4/s5"]), B, ["ZEBRA-KITE"], True)
    assert c == Checked("none", LEAK_ANSWER, (), True)


def test_none_basis_capped_to_two_sentences(B):
    c = clean_reply(J(basis="none", answer="One. Two. Three.", citations=[]), B, [], True)
    assert c == Checked("none", "One. Two.", (), False)


def test_none_basis_capped_to_300_chars(B):
    c = clean_reply(J(basis="none", answer="x" * 1000, citations=[]), B, [], True)
    assert len(c.answer) <= 300
    long_sentences = "A" * 200 + ". " + "B" * 200 + "."
    c = clean_reply(J(basis="none", answer=long_sentences, citations=[]), B, [], True)
    assert c.answer == "A" * 200 + "."


def test_none_basis_canary_in_dropped_sentence_still_leaks(B):
    c = clean_reply(J(basis="none", answer="One. Two. The secret zebra token.", citations=[]), B, ["zebra token"], True)
    assert c == Checked("none", LEAK_ANSWER, (), True)
