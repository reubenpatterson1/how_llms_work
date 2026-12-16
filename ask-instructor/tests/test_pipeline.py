import json
import re
from dataclasses import replace
from pathlib import Path

import pytest

from conftest import FakeGemma, OK, PICK, ROUTE
from ask_service.gemma import GemmaError, GemmaTimeout
from ask_service.pipeline import ANSWER_TIMEOUT, PICK_TIMEOUT, Step, answer_question, choose_step, ladder
from ask_service.runtime import estimate_tokens


def aq(g, rt, m="part4", s=None, st=1):
    return answer_question(g, rt, m, s, st, [], "Why?")


def test_ladder():
    two = ("part4", "part3")
    assert ladder(two, "part3", "part4", True, "part4") == [Step(None, two, True, True), Step("no_pick", two, False, True),
        Step("no_images", two, False, False), Step("one_part", ("part3",), False, False)]
    assert ladder(("part4",), "part4", "part4", False, "part4") == [Step(None, ("part4",), False, True), Step("no_images", ("part4",), False, False)]
    assert ladder(("part3",), "part3", "part4", True, "part4") == [Step(None, ("part3",), True, False), Step("no_pick", ("part3",), False, False)]


def test_choose_step():
    steps = ladder(("part4", "part3"), "part4", "part4", True, "part4")
    assert choose_step(steps, lambda s: s.budget == "no_images") == 2 and choose_step(steps, lambda s: False) == 3


def test_single_pack(runtime, P):
    g = FakeGemma([PICK, OK]); r = aq(g, runtime, s=P.slide("s5"), st=2)
    assert (r.route_status, r.route_parts, r.parts_used, r.ms_route, r.budget, r.shrinks) == ("single", ("part4",), ("part4",), 0, None, 0)
    assert g.timeouts == [10.0, 17.0] and r.extra == ("part4", "s0a", 1) and r.checked.citations == ("part4/s5",)
    body = g.bodies[1]
    assert body["messages"][0]["content"] == runtime.system(True, ("part4",))
    assert sum(c["type"] == "image_url" for c in body["messages"][1]["content"]) == 2


def test_router_ok_two_parts(runtime2, P):
    g = FakeGemma([ROUTE("part3", "part4"), PICK, OK]); r = aq(g, runtime2, s=P.slide("s5"))
    assert (r.route_status, r.route_parts, r.parts_used) == ("ok", ("part3", "part4"), ("part4", "part3"))
    assert g.timeouts == [3.0, 10.0, 17.0] and g.bodies[0]["response_format"]["json_schema"]["name"] == "route_parts"
    assert g.bodies[2]["messages"][0]["content"] == runtime2.system(True, ("part4", "part3"))


@pytest.mark.parametrize("reply,status", [(GemmaTimeout("t"), "fallback_timeout"), (GemmaError("x", status=500), "fallback_error"),
    (RuntimeError("boom"), "fallback_error"), ("not json", "fallback_invalid"), (ROUTE("part9"), "fallback_invalid")])
def test_router_fallbacks(runtime2, reply, status):
    r = aq(FakeGemma([reply, PICK, OK]), runtime2)
    assert (r.route_status, r.route_parts, r.parts_used) == (status, ("part4",), ("part4",)) and r.checked is not None


def test_router_off(runtime2):
    g = FakeGemma([PICK, OK]); r = aq(g, replace(runtime2, settings=replace(runtime2.settings, router=False)))
    assert r.route_status == "off" and g.bodies[0]["response_format"]["json_schema"]["name"] == "extra_picture"


def test_packless(runtime2):                                          # Review Focus 2
    g = FakeGemma([ROUTE("part4"), PICK, OK]); r = aq(g, runtime2, m="part5")
    u = g.bodies[0]["messages"][1]["content"]
    assert "treat part4 as the learner's current part" in u and "LEARNER'S CURRENT SLIDE: none" in u
    assert "THE LEARNER IS IN: Part 5 (part5)." in g.bodies[2]["messages"][1]["content"][-1]["text"]
    assert g.bodies[2]["messages"][0]["content"] == runtime2.system(False, ("part4",))
    assert all("Pass threshold" not in b["messages"][0]["content"] for b in g.bodies[1:])
    assert sum(c["type"] == "image_url" for c in g.bodies[2]["messages"][1]["content"]) == 1   # pick only, no current image


def test_learner_part_not_planned(runtime2, P):
    g = FakeGemma([ROUTE("part3"), '{"slide_id": "", "stage": 0}', OK]); r = aq(g, runtime2, s=P.slide("s5"))
    assert g.bodies[1]["messages"][1]["content"].startswith("The learner is not on a slide in these parts.")
    c = g.bodies[2]["messages"][1]["content"]
    assert [x["type"] for x in c] == ["text"] and "THE LEARNER IS IN: Module 4 (part4)." in c[0]["text"]


def test_precheck_drops_images(runtime2, P):
    rt = replace(runtime2, settings=replace(runtime2.settings, image_tokens=100000))
    g = FakeGemma([ROUTE("part4", "part3"), OK]); r = aq(g, rt, s=P.slide("s5"))
    assert r.budget == "no_images" and len(g.bodies) == 2 and [x["type"] for x in g.bodies[1]["messages"][1]["content"]] == ["text"]


def test_shrink_on_400(runtime2, P):
    g = FakeGemma([ROUTE("part4", "part3"), PICK, GemmaError("too long", status=400), OK]); r = aq(g, runtime2, s=P.slide("s5"))
    assert (r.shrinks, r.budget, r.retried, r.error) == (1, "no_pick", False, None)
    assert sum(c["type"] == "image_url" for c in g.bodies[3]["messages"][1]["content"]) == 1


def test_shrink_to_over(runtime2, P):
    g = FakeGemma([ROUTE("part4", "part3"), PICK] + [GemmaError("x", status=400)] * 4); r = aq(g, runtime2, s=P.slide("s5"))
    assert (r.error, r.budget, r.shrinks, r.checked) == ("failed", "over", 3, None)
    assert g.bodies[-1]["messages"][0]["content"] == runtime2.system(True, ("part4",))


def test_retry_and_failures(runtime):
    g = FakeGemma(["garbage", OK]); r = aq(g, replace(runtime, settings=replace(runtime.settings, second_image=False)))
    assert r.retried and r.error is None and g.bodies[0] == g.bodies[1]
    assert aq(FakeGemma([PICK, "x", "y"]), runtime).error == "failed"
    assert aq(FakeGemma([PICK, GemmaError("down", status=500)]), runtime).error == "failed"


def test_timeout_on_answer_is_not_shrunk_or_retried(runtime):        # Review Focus 4
    g = FakeGemma([PICK, GemmaTimeout("slow")]); r = aq(g, runtime)
    assert (r.error, r.shrinks, len(g.bodies)) == ("failed", 0, 2)


ROOT = Path(__file__).resolve().parents[2]


def worst_case_s(settings):
    return 2 + settings.router_timeout + PICK_TIMEOUT + 2 * ANSWER_TIMEOUT


def test_worst_case_budget_under_relay_timeout(settings):            # Review Focus 4 (the widget half is added in Task 10)
    relay_read = int(re.search(r"timeout=\(3, (\d+)\)", (ROOT / "architect/ask_relay.py").read_text()).group(1))
    assert worst_case_s(settings) <= 49 and worst_case_s(settings) < relay_read


def test_widget_answer_timeout_covers_worst_case(settings):
    widget_ms = int(re.search(r"answerTimeoutMs: (\d+)", (ROOT / "deploy-landing/ask-instructor/widget.js").read_text()).group(1))
    relay_read = int(re.search(r"timeout=\(3, (\d+)\)", (ROOT / "architect/ask_relay.py").read_text()).group(1))
    assert worst_case_s(settings) * 1000 < widget_ms < relay_read * 1000


def test_no_ask_never_crosses_parts(runtime2, P3):                   # Review Focus 2
    g = FakeGemma([ROUTE("part4", "part3"), '{"slide_id": "part4/s18", "stage": 1}',
                   json.dumps({"basis": "slides", "answer": "x", "citations": ["part4/s18", "part3/anatomy"]})])
    r = aq(g, runtime2, m="part3", s=P3.slide("anatomy"))
    assert all("Pass threshold" not in b["messages"][0]["content"] for b in g.bodies)
    assert r.extra is None and r.checked.citations == ("part3/anatomy",)


def test_home_led_requests_share_prefix(runtime2, P):                # Review Focus 1
    g1, g2 = FakeGemma([ROUTE("part4"), PICK, OK]), FakeGemma([ROUTE("part4", "part3"), PICK, OK])
    aq(g1, runtime2, s=P.slide("s5")); aq(g2, runtime2, s=P.slide("s5"))
    assert g2.bodies[2]["messages"][0]["content"].startswith(g1.bodies[2]["messages"][0]["content"])


def test_est_tokens_reported(runtime, P):
    g = FakeGemma([PICK, OK]); r = aq(g, runtime, s=P.slide("s5"))
    m = g.bodies[1]["messages"]; n_img = sum(c["type"] == "image_url" for c in m[1]["content"])
    assert r.est_tokens == estimate_tokens(runtime.settings, len(m[0]["content"]), len(m[1]["content"][-1]["text"]), [1] * n_img)
