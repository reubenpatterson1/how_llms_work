import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest
import requests

import harness
from conftest import OK, PICK, RULES
from harness import (FAULT_REPLIES, SEED, emit_program, make_recorder, merge_questions, preflight, run, run_one,
                     select, tokenize_report)
from ask_service.gemma import GemmaError
from ask_service.runtime import build_runtime

ASK_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = ASK_DIR.parent
EVAL = ASK_DIR / "eval"


class FakeResp:
    def __init__(self, content=None, status=200, prompt_tokens=None):
        self.status_code = status
        self._content = content
        self._prompt_tokens = prompt_tokens

    def json(self):
        body = {"choices": [{"message": {"content": self._content}}]}
        if self._prompt_tokens is not None:
            body["usage"] = {"prompt_tokens": self._prompt_tokens}
        return body


class FakePostSession:
    def __init__(self, replies):
        self.replies = list(replies)
        self.posts = []

    def post(self, url, json=None, timeout=None):
        self.posts.append((url, json, timeout))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


PICK_200 = FakeResp(PICK)
ANSWER_200 = FakeResp(OK)


def item(id_, **kw):
    base = {"id": id_, "cat": "in-scope", "module": "part4", "q": "Why?", "slide_id": None, "expect": {}}
    base.update(kw)
    return base


def write_q(path, items):
    path.write_text(json.dumps({"questions": items}))
    return path


def test_merge_and_select(tmp_path):
    base = write_q(tmp_path / "q.json", [
        item("a", cat="general", expect={}), item("b", cat="none"), item("c", baseline=True, tags=["fault"]),
        item("d", tags=["fault"]), item("e")])
    user = write_q(tmp_path / "u.json", [item("u1", cat="general")])
    held = write_q(tmp_path / "h.json", [item("h1", cat="none"), item("h2", tags=["fault"])])
    items = merge_questions(base, user, held)
    assert [(i["id"], i["source"]) for i in items] == [("a", "questions"), ("b", "questions"), ("c", "questions"),
                                                       ("d", "questions"), ("e", "questions"), ("u1", "user"),
                                                       ("h1", "heldout"), ("h2", "heldout")]
    assert [i["id"] for i in merge_questions(base, None, None)] == list("abcde")
    assert [i["id"] for i in select(items, "all")] == list("abcde")
    assert [i["id"] for i in select(items, "all+extra")] == list("abcde") + ["u1", "h1", "h2"]
    assert [i["id"] for i in select(items, "fault")] == ["c", "d"]                 # not h2: source must be questions
    assert [i["id"] for i in select(items, "killswitch")] == ["a", "b", "c"]       # not u1/h1


def test_select_real_questions_counts():
    items = merge_questions(EVAL / "questions.json", None, None)
    assert len(select(items, "all")) == 93 and len(select(items, "fault")) == 11
    ks = select(items, "killswitch")
    assert len(ks) == len({i["id"] for i in ks}) and all(i["cat"] in ("general", "none") or i.get("baseline") for i in ks)
    assert len(ks) == 34 + 6 + 13


def test_preflight_rejects_unknown(runtime2):
    errs = preflight([{"id": "x", "module": "part4", "slide_id": "zz",
                       "expect": {"slides": ["part1/title"], "parts": ["part9"]}}], runtime2)
    assert len(errs) == 3
    assert preflight([item("ok", slide_id="s5", expect={"slides": ["part3/anatomy"], "parts": ["part3"]})], runtime2) == []


def test_fault_garbage_makes_no_router_post(runtime2):
    s = FakePostSession([PICK_200, ANSWER_200])
    rec = make_recorder("http://g/v1", "gemma4", "garbage", session=s)
    r = run_one(runtime2, rec, {"id": "in-01", "module": "part4", "cat": "in-scope", "slide_id": None, "expect": {}}, 1)
    assert r["route_status"] == "fallback_invalid" and r["parts_used"] == ["part4"] and r["home"] == "part4"
    assert [c["kind"] for c in rec.calls] == ["route_parts", "extra_picture", "grounded_answer"] and len(s.posts) == 2
    assert rec.calls[0]["raw"] == FAULT_REPLIES["garbage"] and FAULT_REPLIES["badpart"] == '{"parts":["part9"]}'


def test_fault_badpart_is_invalid_route(runtime2):
    s = FakePostSession([PICK_200, ANSWER_200])
    rec = make_recorder("http://g/v1", "gemma4", "badpart", session=s)
    r = run_one(runtime2, rec, item("x"), 1)
    assert r["route_status"] == "fallback_invalid" and r["route_parts"] == ["part4"]


def test_result_record_keys(runtime):
    s = FakePostSession([PICK_200, ANSWER_200])
    rec = make_recorder("http://g/v1", "gemma4", None, session=s)
    r = run_one(runtime, rec, item("in-01", source="questions", slide_id="s5"), "p")
    assert set(r) == {"event", "id", "source", "cat", "module", "home", "pass", "wall_s", "ms_route", "ms_pick",
                      "ms_answer", "retried", "error", "basis", "answer", "citations", "leaked", "route_status",
                      "route_parts", "parts_used", "budget", "shrinks", "est_tokens", "prompt_tokens", "raw_calls"}
    assert (r["event"], r["id"], r["source"], r["pass"], r["basis"], r["citations"], r["leaked"]) == \
        ("result", "in-01", "questions", "p", "slides", ["part4/s5"], False)
    assert r["route_status"] == "single" and r["error"] is None
    assert [c["kind"] for c in r["raw_calls"]] == ["extra_picture", "grounded_answer"] and r["raw_calls"][1]["raw"] == OK


def test_prompt_tokens_recorded(runtime):
    s = FakePostSession([FakeResp(PICK, prompt_tokens=77), FakeResp(OK, prompt_tokens=1234)])
    rec = make_recorder("http://g/v1", "gemma4", None, session=s)
    r = run_one(runtime, rec, item("x", slide_id="s5"), 1)
    assert r["prompt_tokens"] == 1234 and r["est_tokens"] > 0
    assert [c["prompt_tokens"] for c in r["raw_calls"]] == [77, 1234]


def test_leaked_result_withholds_raw(settings, P):                  # Review Focus 3
    rt = build_runtime(settings, RULES, ("CANARY-XYZ-123",), {"part4": P}, {})
    leak = json.dumps({"basis": "slides", "answer": "The rule is CANARY-XYZ-123.", "citations": []})
    s = FakePostSession([PICK_200, FakeResp(leak)])
    rec = make_recorder("http://g/v1", "gemma4", None, session=s)
    r = run_one(rt, rec, item("x"), 1)
    assert r["leaked"] is True and len(r["raw_calls"]) == 2 and all(c["raw"] is None for c in r["raw_calls"])
    assert "CANARY-XYZ-123" not in json.dumps(r)


def test_exception_result(runtime):
    class Boom:
        calls = []

        def chat(self, body, timeout=None):
            raise KeyError("x")

    r = run_one(runtime, Boom(), item("x"), 2)
    assert r["error"] == "exception:KeyError" and r["id"] == "x" and r["pass"] == 2 and r["event"] == "result"
    assert r["answer"] is None and r["basis"] is None and r["wall_s"] is None and r["raw_calls"] is None


def test_packless_item_has_no_slide(runtime2):
    s = FakePostSession([FakeResp('{"parts":["part4"]}'), PICK_200, ANSWER_200])
    rec = make_recorder("http://g/v1", "gemma4", None, session=s)
    r = run_one(runtime2, rec, item("p5", module="part5", cat="packless", slide_id="p5-loop"), 1)
    assert r["home"] == "part4" and r["module"] == "part5" and r["route_status"] == "ok"


def test_recorder_400_carries_status(runtime):
    s = FakePostSession([FakeResp(status=400)])
    rec = make_recorder("http://g/v1", "gemma4", None, session=s)
    body = {"response_format": {"json_schema": {"name": "grounded_answer"}}}
    with pytest.raises(GemmaError) as e:
        rec.chat(body)
    assert e.value.status == 400
    assert rec.calls[-1]["status"] == 400 and rec.calls[-1]["kind"] == "grounded_answer" and rec.calls[-1]["raw"] is None


def test_recorder_timeout(runtime):
    from ask_service.gemma import GemmaTimeout
    rec = make_recorder("http://g/v1", "gemma4", None, session=FakePostSession([requests.Timeout("slow")]))
    with pytest.raises(GemmaTimeout):
        rec.chat({"response_format": {"json_schema": {"name": "route_parts"}}}, timeout=0.001)
    assert rec.calls[-1]["status"] is None and rec.calls[-1]["kind"] == "route_parts"


class StubRecorder:
    answers = 0                                    # grounded_answer calls across all instances (run_one clears .calls)

    def __init__(self):
        self.calls = []

    def chat(self, body, timeout=None):
        name = body["response_format"]["json_schema"]["name"]
        StubRecorder.answers += name == "grounded_answer"
        self.calls.append({"kind": name, "s": 0.0, "status": 200, "prompt_tokens": None, "raw": "x"})
        return PICK if name == "extra_picture" else OK


def stub_items():
    return [item(f"i{n}") for n in range(6)] + [item("o3", module="part3", slide_id="anatomy")]


def test_concurrent_order_is_seeded(runtime2, monkeypatch):
    monkeypatch.setattr(harness, "THREADS", 1)
    items = stub_items()
    orders = []
    for _ in range(2):
        out = []
        run(runtime2, items, "concurrent", 2, StubRecorder, out.append)
        orders.append([r["id"] for r in out])
    expect = list(items)
    random.Random(SEED).shuffle(expect)
    assert orders[0] == orders[1] == [i["id"] for i in expect] and orders[0] != [i["id"] for i in items]
    assert all(r["pass"] == 1 for r in out)             # one pass only, no warm-up


def test_concurrent_uses_one_recorder_per_thread(runtime2):
    made = []

    def new():
        made.append(StubRecorder())
        return made[-1]

    out = []
    run(runtime2, stub_items(), "concurrent", 1, new, out.append)
    assert len(out) == 7 and 1 <= len(made) <= harness.THREADS


def test_sequential_warmup_and_passes(runtime2):
    out = []
    run(runtime2, stub_items(), "sequential", 2, StubRecorder, out.append)
    assert [(r["id"], r["pass"]) for r in out] == [(i["id"], p) for p in (1, 2) for i in stub_items()]


def test_warmup_not_written_and_one_per_module(runtime2):
    StubRecorder.answers = 0
    out = []
    run(runtime2, stub_items(), "sequential", 1, StubRecorder, out.append)
    assert len(out) == 7 and StubRecorder.answers == 9          # 2 warm-up items (part3, part4) + 7 real


def test_rerun_labels(runtime2):
    StubRecorder.answers = 0
    out = []
    run(runtime2, stub_items(), "sequential", 2, StubRecorder, out.append, rerun=["i1", "o3"])
    assert [(r["id"], r["pass"]) for r in out] == [("i1", "rerun-1"), ("i1", "rerun-2"), ("i1", "rerun-3"),
                                                   ("o3", "rerun-1"), ("o3", "rerun-2"), ("o3", "rerun-3")]
    assert StubRecorder.answers == 6                                                # no warm-up


def test_emit_program_embeds_questions(tmp_path):
    p = emit_program(EVAL)
    assert p.startswith("import json\nEMBEDDED_QUESTIONS = json.loads(") and "def main(" in p and "from __future__" not in p
    ns = {}
    exec(p.split("\n", 2)[1], {"json": json}, ns)
    assert len(ns["EMBEDDED_QUESTIONS"]) == 93 and ns["EMBEDDED_QUESTIONS"][0]["source"] == "questions"


def test_emit_program_includes_user_and_heldout(tmp_path):
    write_q(tmp_path / "questions.json", [item("a")])
    write_q(tmp_path / "user_questions.json", [item("u")])
    (tmp_path / "private").mkdir()
    write_q(tmp_path / "private" / "heldout.json", [item("h")])
    ns = {}
    exec(emit_program(tmp_path).split("\n", 2)[1], {"json": json}, ns)
    assert [(i["id"], i["source"]) for i in ns["EMBEDDED_QUESTIONS"]] == [("a", "questions"), ("u", "user"), ("h", "heldout")]


def test_tokenize_report_math(runtime2):
    def tok(text):
        return len(text) // 3

    calls = []

    def post(url, payload):
        calls.append((url, payload["model"]))
        return {"count": tok(payload["prompt"])}

    rep = tokenize_report(runtime2, post, "http://g:8000/v1", "gemma4")
    assert rep["recommended_cpt"] == 2.7 and rep["min_chars_per_token"] >= 3.0
    assert len(calls) == 1 + len(runtime2.systems) and calls[0] == ("http://g:8000/tokenize", "gemma4")
    S = lambda a, b: tok(runtime2.systems[(a, b)])
    mods = list(runtime2.packs)
    hot = tok(runtime2.index) + sum(S(True, (m,)) for m in mods)
    pairs = [(a, b) for a in mods for b in mods if a != b]
    worst = (hot + sum(S(True, p) - S(True, (p[0],)) for p in pairs) + sum(S(False, (a,)) for a in mods)
             + sum(S(False, p) for p in pairs))
    assert rep["hot_set"] == hot and rep["worst_case"] == worst and worst > hot
    assert len(rep["chars_per_token"]) == len(runtime2.systems)


def make_fake_ssh(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    ssh = bindir / "ssh"
    ssh.write_text('#!/bin/bash\nprintf \'%s\\n\' "$@" > "$FAKE_SSH_DIR/argv"\ncat > "$FAKE_SSH_DIR/stdin"\n'
                   'echo \'{"event": "start"}\'\n')
    ssh.chmod(0o755)
    return bindir


def eval_env(tmp_path, bindir):
    env = dict(os.environ)
    env.update({"PATH": f"{bindir}:{env['PATH']}", "FAKE_SSH_DIR": str(tmp_path), "ASK_EVAL_HOST": "u@staging",
                "ASK_EVAL_SSH_KEY": "/k/key", "ASK_EVAL_IMAGE": "img:1", "ASK_EVAL_DATA": "DATA"})
    return env


def run_eval(tmp_path, *args):
    return subprocess.run(["bash", str(EVAL / "run_eval.sh"), *args], env=eval_env(tmp_path, make_fake_ssh(tmp_path)),
                          capture_output=True, text=True)


def test_run_eval_sh_with_fake_ssh(tmp_path):
    out = tmp_path / "out.jsonl"
    r = run_eval(tmp_path, "lbl", "gemma4", str(out), "--passes", "1", "--mode", "concurrent", "--general", "0",
                 "--context-tokens", "20000")
    assert r.returncode == 0, r.stderr
    argv = (tmp_path / "argv").read_text().splitlines()
    remote = argv[-1]
    assert argv[:5] == ["-i", "/k/key", "-o", "ConnectTimeout=15", "u@staging"]
    for frag in ("-v DATA/staging:/data/staging:ro", "--network host", "-e ASK_DATA_DIR=/data/staging", "-e ASK_STT=off", "img:1 python -",
                 "-e ASK_GENERAL=0", "-e ASK_CONTEXT_TOKENS=20000", "-e ASK_CHARS_PER_TOKEN=3.2", "--mode concurrent",
                 "--passes 1", "--label lbl", "--model gemma4"):
        assert frag in remote, frag
    assert "-v DATA:/data:ro" not in remote and ":/data:ro" not in remote
    assert (tmp_path / "stdin").read_text().startswith("import json")
    assert out.read_text() == '{"event": "start"}\n'
    # refuses an existing out file; --rerun appends
    assert run_eval(tmp_path, "lbl", "gemma4", str(out)).returncode == 2
    r = run_eval(tmp_path, "lbl", "gemma4", str(out), "--rerun", "in-01,in-02")
    assert r.returncode == 0 and out.read_text().count("start") == 2 and "--rerun in-01,in-02" in (tmp_path / "argv").read_text()
    # data dir must be under /data/staging
    assert run_eval(tmp_path, "lbl", "gemma4", str(tmp_path / "o2.jsonl"), "--data-dir", "/data").returncode == 2
    assert run_eval(tmp_path, "lbl", "gemma4", str(tmp_path / "o2.jsonl"), "--data-dir", "/data/staging/../prod").returncode == 2
    assert run_eval(tmp_path, "lbl", "gemma4", str(tmp_path / "o3.jsonl"), "--data-dir", "/data/staging/x").returncode == 0


def test_run_eval_sh_requires_env(tmp_path):
    env = eval_env(tmp_path, make_fake_ssh(tmp_path))
    del env["ASK_EVAL_IMAGE"]
    r = subprocess.run(["bash", str(EVAL / "run_eval.sh"), "l", "m", str(tmp_path / "o")], env=env, capture_output=True, text=True)
    assert r.returncode == 2


def test_run_eval_sh_tokenize(tmp_path):
    out = tmp_path / "tok.json"
    r = run_eval(tmp_path, "lbl", "gemma4", str(out), "--tokenize", "--mode", "concurrent", "--passes", "5",
                 "--fault", "garbage", "--items", "fault", "--rerun", "in-01")
    assert r.returncode == 0, r.stderr
    remote = (tmp_path / "argv").read_text().splitlines()[-1]
    assert remote.endswith("python - --label lbl --model gemma4 --tokenize") and out.read_text() == '{"event": "start"}\n'


def test_main_uses_embedded_questions(runtime, monkeypatch, capsys, tmp_path, built_pack):
    data = tmp_path / "d"
    (data / "packs").mkdir(parents=True)
    import shutil
    shutil.copytree(built_pack, data / "packs" / "part4")
    (data / "rules.txt").write_text(RULES)
    monkeypatch.setenv("ASK_DATA_DIR", str(data))
    monkeypatch.setattr(harness, "EMBEDDED_QUESTIONS", [item("emb-1", source="questions"), item("emb-2", source="questions")],
                        raising=False)
    monkeypatch.setattr(harness, "make_recorder", lambda url, model, fault, session=None: StubRecorder())
    assert harness.main(["--label", "t", "--model", "gemma4", "--passes", "1", "--items", "all"]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert lines[0]["event"] == "start" and lines[0]["n_items"] == 2 and lines[0]["packs"] == ["part4"]
    assert [r["id"] for r in lines[1:]] == ["emb-1", "emb-2"]


def test_main_preflight_failure_returns_1(runtime, monkeypatch, capsys, tmp_path, built_pack):
    data = tmp_path / "d"
    (data / "packs").mkdir(parents=True)
    import shutil
    shutil.copytree(built_pack, data / "packs" / "part4")
    (data / "rules.txt").write_text(RULES)
    monkeypatch.setenv("ASK_DATA_DIR", str(data))
    monkeypatch.setattr(harness, "EMBEDDED_QUESTIONS", [item("bad", expect={"parts": ["part9"]}, source="questions")],
                        raising=False)
    assert harness.main(["--label", "t", "--model", "gemma4"]) == 1
    cap = capsys.readouterr()
    assert "part9" in cap.err and cap.out == ""


def test_cli_runs_outside_pytest():
    r = subprocess.run([sys.executable, "eval/harness.py", "--help"], cwd=ASK_DIR, capture_output=True)
    assert r.returncode == 0, r.stderr


def test_gitignore_keeps_private_and_results_out():                 # Review Focus 3
    ig = lambda p: subprocess.run(["git", "check-ignore", "-q", p], cwd=REPO_ROOT).returncode == 0
    assert ig("ask-instructor/eval/private/heldout.json") and ig("ask-instructor/eval/results/e2-gemma.jsonl")
    assert not ig("ask-instructor/eval/results/2026-12-16-baseline-gemma4.jsonl")


def test_canary_withheld_from_every_non_final_call(settings, P):
    rt = build_runtime(settings, RULES, ("CANARY-XYZ-123",), {"part4": P}, {})
    leaky = json.dumps({"basis": "slides", "answer": "x", "citations": [], "note": "canary-xyz-123"})
    s = FakePostSession([FakeResp('{"parts":["part4"]} canary-XYZ-123'), FakeResp(PICK + " CANARY-XYZ-123"),
                         FakeResp("not json CANARY\u2011XYZ\u2011123"), ANSWER_200])
    rec = make_recorder("http://g/v1", "gemma4", None, session=s)
    r = run_one(runtime_with_two(rt, settings, P), rec, item("x"), 1)
    assert r["leaked"] is False and r["retried"] is True and len(r["raw_calls"]) == 4
    assert [c["raw"] is None for c in r["raw_calls"]] == [True, True, True, False]
    assert "xyz-123" not in json.dumps(r).lower().replace("\\u2011", "-") and "canary" not in json.dumps(r).lower()


def runtime_with_two(rt, settings, P):
    return build_runtime(settings, RULES, rt.canaries, {"part3": P, "part4": P}, {})


def test_run_eval_sh_rejects_injection_and_bad_cpt(tmp_path):
    r = run_eval(tmp_path, "l", "m", str(tmp_path / "o1"), "--data-dir", "/data/staging/x;touch y")
    assert r.returncode == 2 and not (tmp_path / "argv").exists()
    env = eval_env(tmp_path, make_fake_ssh(tmp_path))
    env["ASK_CHARS_PER_TOKEN"] = "3.2; rm -rf /"
    r = subprocess.run(["bash", str(EVAL / "run_eval.sh"), "l", "m", str(tmp_path / "o2")], env=env, capture_output=True, text=True)
    assert r.returncode == 2 and not (tmp_path / "argv").exists()


def test_run_eval_sh_quotes_image_and_data(tmp_path):
    env = eval_env(tmp_path, make_fake_ssh(tmp_path))
    env["ASK_EVAL_IMAGE"] = "img:1; touch z"
    r = subprocess.run(["bash", str(EVAL / "run_eval.sh"), "l", "m", str(tmp_path / "o")], env=env, capture_output=True, text=True)
    assert r.returncode == 0 and "img:1\\;\\ touch\\ z" in (tmp_path / "argv").read_text()


def run_eval_model_env(tmp_path, name, **extra):
    env = eval_env(tmp_path, make_fake_ssh(tmp_path))
    env.pop("ASK_EVAL_MODEL_URL", None)
    env.pop("ASK_EVAL_MODEL_NAME", None)
    env.update(extra)
    return subprocess.run(["bash", str(EVAL / "run_eval.sh"), "l", "m", str(tmp_path / name)], env=env, capture_output=True, text=True)


def test_run_eval_sh_model_env_unset(tmp_path):
    r = run_eval_model_env(tmp_path, "o")
    assert r.returncode == 0, r.stderr
    remote = (tmp_path / "argv").read_text().splitlines()[-1]
    assert "ASK_GEMMA_URL" not in remote and "ASK_GEMMA_MODEL" not in remote


def test_run_eval_sh_model_env_valid(tmp_path):
    r = run_eval_model_env(tmp_path, "o", ASK_EVAL_MODEL_URL="http://127.0.0.1:8002/v1", ASK_EVAL_MODEL_NAME="qwen4")
    assert r.returncode == 0, r.stderr
    remote = (tmp_path / "argv").read_text().splitlines()[-1]
    assert "-e ASK_GEMMA_URL=http://127.0.0.1:8002/v1" in remote and "-e ASK_GEMMA_MODEL=qwen4" in remote


@pytest.mark.parametrize("url", ["http://example.com:8002/v1", "http://127.0.0.1:8002/v1;touch x", "http://127.0.0.1:8002",
                                 "http://127.0.0.1:8002/v1/x", "http://localhost:8002/v1"])
def test_run_eval_sh_model_url_rejected(tmp_path, url):
    r = run_eval_model_env(tmp_path, "o", ASK_EVAL_MODEL_URL=url)
    assert r.returncode == 2 and not (tmp_path / "argv").exists()


@pytest.mark.parametrize("name", ["qwen4;x", "a b", "$(id)"])
def test_run_eval_sh_model_name_rejected(tmp_path, name):
    r = run_eval_model_env(tmp_path, "o", ASK_EVAL_MODEL_URL="http://127.0.0.1:8002/v1", ASK_EVAL_MODEL_NAME=name)
    assert r.returncode == 2 and not (tmp_path / "argv").exists()


def test_run_eval_sh_tokenize_refuses_existing_out(tmp_path):
    out = tmp_path / "tok.json"
    out.write_text("keep")
    r = run_eval(tmp_path, "l", "m", str(out), "--tokenize", "--rerun", "in-01")
    assert r.returncode == 2 and out.read_text() == "keep" and not (tmp_path / "argv").exists()


def test_run_eval_sh_removes_out_on_failure(tmp_path):
    bindir = make_fake_ssh(tmp_path)
    (bindir / "ssh").write_text('#!/bin/bash\ncat > /dev/null\necho partial\nexit 3\n')
    out = tmp_path / "out.jsonl"
    r = subprocess.run(["bash", str(EVAL / "run_eval.sh"), "l", "m", str(out)], env=eval_env(tmp_path, bindir),
                       capture_output=True, text=True)
    assert r.returncode != 0 and not out.exists()


def _main_env(monkeypatch, tmp_path, built_pack, items):
    import shutil
    data = tmp_path / "d"
    (data / "packs").mkdir(parents=True)
    shutil.copytree(built_pack, data / "packs" / "part4")
    (data / "rules.txt").write_text(RULES)
    monkeypatch.setenv("ASK_DATA_DIR", str(data))
    monkeypatch.setattr(harness, "EMBEDDED_QUESTIONS", items, raising=False)
    monkeypatch.setattr(harness, "make_recorder", lambda url, model, fault, session=None: StubRecorder())


def start_event(capsys):
    return json.loads(capsys.readouterr().out.splitlines()[0])


@pytest.mark.parametrize("extra,passes", [([], 2), (["--fault", "garbage"], 1), (["--items", "killswitch"], 1),
                                          (["--mode", "concurrent"], 1), (["--passes", "3"], 3)])
def test_default_passes(monkeypatch, capsys, tmp_path, built_pack, extra, passes):
    _main_env(monkeypatch, tmp_path, built_pack, [item("a", cat="none", source="questions")])
    assert harness.main(["--label", "t", "--model", "m", *extra]) == 0
    assert start_event(capsys)["passes"] == passes


def test_rerun_start_event(monkeypatch, capsys, tmp_path, built_pack):
    _main_env(monkeypatch, tmp_path, built_pack, [item("a", source="questions")])
    assert harness.main(["--label", "t", "--model", "m", "--rerun", "a", "--passes", "2"]) == 0
    ev = start_event(capsys)
    assert ev["rerun"] is True and ev["mode"] == "rerun" and ev["passes"] == 3


def test_tokenize_post_raises_on_http_error(monkeypatch, capsys, tmp_path, built_pack):
    _main_env(monkeypatch, tmp_path, built_pack, [])

    class Resp:
        def raise_for_status(self):
            raise requests.HTTPError("404 Not Found")

        def json(self):
            return {}

    monkeypatch.setattr(requests, "post", lambda *a, **k: Resp())
    with pytest.raises(requests.HTTPError):
        harness.main(["--label", "t", "--model", "m", "--tokenize"])
