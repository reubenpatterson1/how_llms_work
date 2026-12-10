from conftest import FakeGemma, OK, PICK
from ask_service.gemma import GemmaError
from ask_service.pipeline import answer_question


def test_two_calls_and_pictures(P):
    g = FakeGemma([PICK, OK])
    r = answer_question(g, "gemma4", P, "SYS", [], True, P.slide("s5"), 2, [], "Why?")
    assert r.error is None and r.checked.citations == ("s5",) and r.extra == ("s0a", 1) and not r.retried
    imgs = [c for c in g.bodies[1]["messages"][1]["content"] if c["type"] == "image_url"]
    assert len(imgs) == 2
    assert "picture 1 is slide [s5] stage 2, the slide the learner is looking at." in g.bodies[1]["messages"][1]["content"][-1]["text"]


def test_pick_off(P):
    g = FakeGemma([OK])
    r = answer_question(g, "gemma4", P, "SYS", [], False, P.slide("s5"), 1, [], "Why?")
    assert len(g.bodies) == 1 and r.extra is None and r.ms_pick == 0


def test_pick_failure_is_ignored(P):
    g = FakeGemma([GemmaError("x"), OK])
    r = answer_question(g, "gemma4", P, "SYS", [], True, P.slide("s5"), 1, [], "Why?")
    assert r.error is None and r.extra is None


def test_retry_once_then_ok(P):
    g = FakeGemma(["garbage", OK])
    r = answer_question(g, "gemma4", P, "SYS", [], False, None, 1, [], "Why?")
    assert r.retried and r.error is None and g.bodies[0] == g.bodies[1]


def test_two_bad_replies_fail(P):
    r = answer_question(FakeGemma(["x", "y"]), "gemma4", P, "SYS", [], False, None, 1, [], "Why?")
    assert r.error == "failed" and r.checked is None


def test_gemma_error_fails(P):
    r = answer_question(FakeGemma([GemmaError("down")]), "gemma4", P, "SYS", [], False, None, 1, [], "Why?")
    assert r.error == "failed"


def test_timeouts_are_passed(P):
    g = FakeGemma([PICK, OK])
    answer_question(g, "gemma4", P, "SYS", [], True, P.slide("s5"), 1, [], "Why?")
    assert g.timeouts == [10.0, 17.0]
    g = FakeGemma(["garbage", OK])
    answer_question(g, "gemma4", P, "SYS", [], False, None, 1, [], "Why?")
    assert g.timeouts == [17.0, 17.0]
