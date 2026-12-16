import pytest

from ask_service.router import (ROUTER_INSTRUCTION, build_index, current_part_line, gist, parse_route,
                                route_body)


def test_gist():
    assert gist("Anatomy of the Window", "Anatomy of the Window:  The window\n holds text") == "The window holds text"
    assert gist("T", "T — — x") == "x"
    assert gist("T", "(no visible text)") == "" and gist("T", "") == ""
    assert gist("Z", " ".join(["word"] * 40)) == " ".join(["word"] * 28) + "…"
    assert gist("Z", "x" * 200) == "x" * 140 + "…"
    assert gist("Z", "some text", limit=0) == ""


INDEX = ("== part3 | Part 3: Context & Sessions | also called: Module 3 ==\n"
         "[part3/anatomy] 1. Anatomy of the Window — Anatomy text\n"
         "[part3/s0a] 2. Shared Id Slide — Shared text\n\n"
         "== part4 | Module 4 ==\n"
         "[part4/s0a] 1. The Deployment Stack — Stack text\n"
         "[part4/s5] 2. The Build Agent's Pipeline — Parse text")


def test_index(P, P3):
    assert build_index({"part4": P, "part3": P3}) == INDEX       # sorted, no-ask left out


def test_index_cap(P, P3, caplog):
    bare = build_index({"part3": P3, "part4": P}, cap=len(INDEX) - 1)
    assert " — " not in bare and "[part4/s5] 2. The Build Agent's Pipeline" in bare
    assert any("router index" in r.getMessage() for r in caplog.records)
    with pytest.raises(RuntimeError):
        build_index({"part3": P3, "part4": P}, cap=10)


def test_route_body(P):
    b = route_body("gemma4", "IDX", current_part_line("part4", "Module 4", None), ("part4", P.slide("s5")),
                   [{"question": "q" * 400, "answer": "a" * 400}], "Why?", ["part4", "part3"])
    assert (b["temperature"], b["max_tokens"], b["response_format"]["json_schema"]["name"]) == (0, 40, "route_parts")
    assert b["response_format"]["json_schema"]["schema"] == {"type": "object", "additionalProperties": False, "required": ["parts"],
        "properties": {"parts": {"type": "array", "items": {"type": "string", "enum": ["part3", "part4"]}}}}
    assert b["messages"][0]["content"] == ROUTER_INSTRUCTION + "\n\nCOURSE INDEX:\nIDX"
    assert b["messages"][1]["content"] == ("LEARNER'S CURRENT PART: part4 (Module 4)\n\n"
        "LEARNER'S CURRENT SLIDE: [part4/s5] The Build Agent's Pipeline\n\n"
        "EARLIER IN THIS CONVERSATION:\nQ: " + "q" * 300 + "\nA: " + "a" * 300 + "\n\nQUESTION: Why?")


def test_packless_lines():
    assert current_part_line("part5", "Part 5", "part4") == ("LEARNER'S CURRENT PART: part5 (Part 5), which has no slides "
                                                             "in the index; treat part4 as the learner's current part.")
    u = route_body("m", "I", "L", None, [], "Q", ["part4"])["messages"][1]["content"]
    assert u == "L\n\nLEARNER'S CURRENT SLIDE: none\n\nQUESTION: Q"


@pytest.mark.parametrize("content,want", [
    ('{"parts": ["part3"]}', ("part3",)), ('{"parts": ["part9", "part4", "part4", "part1", "part3"]}', ("part4", "part1")),
    ('{"parts": []}', None), ('{"parts": ["part9"]}', None), ("not json", None), ("[]", None),
    ('{"parts": "part3"}', None), ('{"parts": ["part3", 4]}', None), ('{}', None)])
def test_parse_route(content, want):
    assert parse_route(content, {"part1", "part3", "part4"}) == want
