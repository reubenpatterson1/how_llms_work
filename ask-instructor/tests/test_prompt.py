from ask_service.prompt import (ANSWER_SCHEMA, PICK_SCHEMA, answer_body, data_url,
                                history_text, pick_body, system_text)


def test_system_text_static(P):
    a = system_text("Rules for {label}.\n", P)
    assert a == system_text("Rules for {label}.\n", P)
    assert a.startswith("Rules for Module 4.\n\nSOURCES: all slides of Module 4.\n\n[s0a] Slide 1:")


def test_history_text():
    h = [{"question": f"q{i}", "answer": f"a{i}"} for i in range(5)]
    assert history_text(h) == "Q: q2\nA: a2\n\nQ: q3\nA: a3\n\nQ: q4\nA: a4"
    assert history_text([]) == ""
    assert history_text([{"question": "q" * 600, "answer": "a" * 1300}]) == "Q: " + "q" * 500 + "\nA: " + "a" * 1200


def test_pick_body(P):
    b = pick_body("gemma4", "SYS", P.slide("s5"), 2, [], "Why two waves?")
    assert (b["model"], b["temperature"], b["max_tokens"], b["stream"], b["top_p"], b["top_k"]) == ("gemma4", 0, 40, False, 0.95, 64)
    assert b["chat_template_kwargs"] == {"enable_thinking": False}
    assert b["response_format"] == {"type": "json_schema", "json_schema": {"name": "extra_picture", "schema": PICK_SCHEMA, "strict": True}}
    assert b["messages"][0] == {"role": "system", "content": "SYS"}
    assert b["messages"][1]["role"] == "user"
    u = b["messages"][1]["content"]
    assert u.startswith("The learner is looking at slide [s5] stage 2.\n\nQUESTION: Why two waves?\n\nName ONE other slide")
    h = pick_body("gemma4", "SYS", None, 1, [{"question": "q", "answer": "a"}], "x")["messages"][1]["content"]
    assert h.startswith("The learner is not on a slide.\n\nEARLIER IN THIS CONVERSATION:\nQ: q\nA: a\n\nQUESTION: x\n\nName ONE")


def test_answer_body(P):
    s5 = P.slide("s5")
    s0 = P.slide("s0a")
    b = answer_body("gemma4", "SYS", [(s5, s5.stages[1], "data:1"), (s0, s0.stages[0], "data:2")], "s5", [{"question": "q", "answer": "a"}], "Why?")
    assert (b["temperature"], b["max_tokens"]) == (0.2, 400)
    assert b["response_format"]["json_schema"] == {"name": "grounded_answer", "schema": ANSWER_SCHEMA, "strict": True}
    c = b["messages"][1]["content"]
    assert [x["type"] for x in c] == ["image_url", "image_url", "text"]
    assert c[0]["image_url"]["url"] == "data:1"
    assert c[2]["text"] == ("PICTURES: picture 1 is slide [s5] stage 2, the slide the learner is looking at. "
                            "picture 2 is slide [s0a] stage 1.\n\nEARLIER IN THIS CONVERSATION:\nQ: q\nA: a\n\nQUESTION: Why?")


def test_answer_body_without_learner_slide(P):
    s0 = P.slide("s0a")
    c = answer_body("gemma4", "SYS", [(s0, s0.stages[0], "data:2")], None, [], "Why?")["messages"][1]["content"]
    assert c[-1]["text"] == "PICTURES: picture 1 is slide [s0a] stage 1.\n\nQUESTION: Why?"
    assert answer_body("gemma4", "SYS", [], None, [], "Why?")["messages"][1]["content"] == [{"type": "text", "text": "PICTURES: none.\n\nQUESTION: Why?"}]


def test_data_url(built_pack):
    assert data_url(built_pack / "img/s5-2.jpg").startswith("data:image/jpeg;base64,/9j/")
