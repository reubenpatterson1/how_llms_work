import pytest

from ask_service.packs import PartBlock
from ask_service.prompt import (ANSWER_POLICY_DECLINE, ANSWER_POLICY_GENERAL, PICK_INSTRUCTION, PICK_SCHEMA,
                                SOURCES_LINE, answer_body, answer_schema, answer_user_text, data_url,
                                history_text, order_parts, pick_body, rules_text, system_text)

R = "Rules for {label}.\n{answer_policy}\n"


def test_rules_text():
    assert rules_text(R, True) == "Rules for course.\n" + ANSWER_POLICY_GENERAL + "\n"
    assert rules_text(R, False) == "Rules for course.\n" + ANSWER_POLICY_DECLINE + "\n"
    for bad in ["Rules.", "{answer_policy}{answer_policy}"]:
        with pytest.raises(RuntimeError):
            rules_text(bad, True)


def test_policies_verbatim():
    g, d = ANSWER_POLICY_GENERAL.split("\n"), ANSWER_POLICY_DECLINE.split("\n")
    assert len(g) == 4 and len(d) == 3 and g[0] == d[0] == "Decide the basis of your answer."
    assert g[2].startswith('- basis "general": the SOURCES do not answer it, but it is an explanatory question')
    assert g[3].endswith('Reply with one sentence that starts with "The course slides don\'t cover".')
    assert d[1].endswith("Do not use outside knowledge.")


def test_answer_schema():
    s = answer_schema(True)
    assert s == {"type": "object", "additionalProperties": False, "required": ["basis", "answer", "citations"],
                 "properties": {"basis": {"type": "string", "enum": ["slides", "general", "none"]}, "answer": {"type": "string"},
                                "citations": {"type": "array", "items": {"type": "string"}}}}
    assert answer_schema(False)["properties"]["basis"]["enum"] == ["slides", "none"]


def test_system_text_prefix(P, P3):
    r = rules_text(R, True)
    a = system_text(r, [PartBlock(P, True)])
    ab = system_text(r, [PartBlock(P, True), PartBlock(P3, False)])
    assert SOURCES_LINE == "SOURCES: slides of the course parts below. Slide ids are written as [part/slide]; cite them exactly in that form."
    assert a == r.rstrip() + "\n\n" + SOURCES_LINE + "\n\n" + PartBlock(P, True).text()
    assert ab == a + "\n\n" + PartBlock(P3, False).text()


def test_order_parts():
    assert order_parts(("part3", "part4"), "part4") == ("part4", "part3")
    assert order_parts(("part4", "part1"), "part3") == ("part1", "part4")
    assert order_parts(("part2",), "part4") == ("part2",)


def test_history_text():
    h = [{"question": f"q{i}", "answer": f"a{i}"} for i in range(5)]
    assert history_text(h) == "Q: q2\nA: a2\n\nQ: q3\nA: a3\n\nQ: q4\nA: a4"
    assert history_text([]) == ""
    assert history_text([{"question": "q" * 600, "answer": "a" * 1300}]) == "Q: " + "q" * 500 + "\nA: " + "a" * 1200


def test_pick_body(P):
    b = pick_body("gemma4", "SYS", ("part4", P.slide("s5")), 2, [], "Why two waves?")
    assert (b["temperature"], b["max_tokens"], b["response_format"]["json_schema"]["name"]) == (0, 40, "extra_picture")
    assert b["response_format"]["json_schema"]["schema"] == PICK_SCHEMA
    assert b["messages"][0] == {"role": "system", "content": "SYS"}
    assert b["messages"][1]["content"] == ("The learner is looking at slide [part4/s5] stage 2.\n\nQUESTION: Why two waves?\n\n" + PICK_INSTRUCTION)
    assert '{"slide_id": "<part/slide>", "stage": <number>}' in PICK_INSTRUCTION
    assert pick_body("m", "S", None, 1, [], "x")["messages"][1]["content"].startswith("The learner is not on a slide in these parts.\n\n")


def test_answer_body(P, P3):
    s5, an = P.slide("s5"), P3.slide("anatomy")
    b = answer_body("gemma4", "SYS", [("part4", s5, s5.stages[1], "data:1"), ("part3", an, an.stages[0], "data:2")],
                    ("part4", "s5"), [], "Why?", None, True)
    assert (b["temperature"], b["max_tokens"]) == (0.2, 400)
    assert b["response_format"]["json_schema"] == {"name": "grounded_answer", "schema": answer_schema(True), "strict": True}
    c = b["messages"][1]["content"]
    assert [x["type"] for x in c] == ["image_url", "image_url", "text"]
    assert c[2]["text"] == ("PICTURES: picture 1 is slide [part4/s5] stage 2, the slide the learner is looking at. "
                            "picture 2 is slide [part3/anatomy] stage 1.\n\nQUESTION: Why?")


def test_caption_needs_module_and_id(P3):
    s = P3.slide("s0a")
    assert answer_user_text([("part3", s, s.stages[0])], ("part4", "s0a"), [], "Q", None) == (
        "PICTURES: picture 1 is slide [part3/s0a] stage 1.\n\nQUESTION: Q")


def test_learner_in_line():
    assert answer_user_text([], None, [{"question": "q", "answer": "a"}], "Why?", ("Part 5", "part5")) == (
        "PICTURES: none.\n\nEARLIER IN THIS CONVERSATION:\nQ: q\nA: a\n\nTHE LEARNER IS IN: Part 5 (part5).\n\nQUESTION: Why?")


def test_data_url(built_pack):
    assert data_url(built_pack / "img/s5-2.jpg").startswith("data:image/jpeg;base64,/9j/")
