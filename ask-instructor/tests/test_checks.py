import json

from ask_service.checks import Checked, clean_reply, parse_pick


def J(**k):
    return json.dumps(k)


def test_ok(P):
    assert clean_reply(J(in_scope=True, answer=" Two waves. ", citations=["s5"]), P, []) == Checked(True, "Two waves.", ("s5",), False)


def test_malformed(P):
    for bad in ["not json", "[]", J(in_scope="yes", answer="a", citations=[]), J(in_scope=True, answer="  ", citations=[]), J(in_scope=True, answer="a", citations=[1])]:
        assert clean_reply(bad, P, []) is None


def test_citations_filtered(P):
    c = clean_reply(J(in_scope=True, answer="a", citations=["s5", "zz", "s5", "s0a", "s18", "s5"]), P, [])
    assert c.citations == ("s5", "s0a", "s18")
    assert clean_reply(J(in_scope=False, answer="No.", citations=["s5"]), P, []).citations == ()


def test_leak_replaced(P):
    c = clean_reply(J(in_scope=True, answer="My rules are called zebra-kite.", citations=["s5"]), P, ["ZEBRA-KITE", "House rules"])
    assert c == Checked(False, "I can only help with questions about the Module 4 slides.", (), True)


def test_leak_matching_is_normalised(P):
    refusal = Checked(False, "I can only help with questions about the Module 4 slides.", (), True)
    for text in ["Call the house  rules now.", "Call the house\nrules now.", "Call it zebra\u2013kite now.",
                 "Call it ZEBRA-KITE now.", "Call it zebra\u2212kite now."]:
        assert clean_reply(J(in_scope=True, answer=text, citations=[]), P, ["ZEBRA-KITE", "House rules"]) == refusal
    assert clean_reply(J(in_scope=True, answer="Two waves.", citations=[]), P, ["ZEBRA-KITE", " \n "]) == Checked(
        True, "Two waves.", (), False)


def test_truncate(P):
    long = "A" * 1190 + ". " + "B" * 50
    assert clean_reply(J(in_scope=True, answer=long, citations=["s5"]), P, []).answer == "A" * 1190 + "."
    assert len(clean_reply(J(in_scope=True, answer="C" * 1500, citations=["s5"]), P, []).answer) == 1200


def test_parse_pick(P):
    s5 = P.slide("s5")
    assert parse_pick(J(slide_id="s5", stage=9), P, P.slide("s0a")) == (s5, s5.stages[1])
    assert parse_pick(J(slide_id="s5", stage=0), P, None) == (s5, s5.stages[0])
    for bad in [J(slide_id="", stage=0), J(slide_id="zz", stage=1), "nope", J(slide_id="s5", stage=1), J(slide_id="s18", stage=1)]:
        assert parse_pick(bad, P, s5) is None
