import json, re, subprocess, sys
from pathlib import Path

import pytest

ASK_DIR = Path(__file__).resolve().parents[1]
EVAL = ASK_DIR / "eval"
sys.path.insert(0, str(EVAL))
from heldout_from_log import extract, main  # noqa: E402

from ask_service.logdb import LogDB  # noqa: E402


def make_db(tmp_path):
    db = LogDB(tmp_path / "log.sqlite3")
    db.add(invite_name="A", module="part4", slide_id="s1", question="How do   I deploy?", in_scope=False)
    db.add(invite_name="A", module="part4", slide_id="s2", question="how do i DEPLOY?", in_scope=False)
    db.add(invite_name="A", module="part4", slide_id="s3", question="Why is the sky blue?", in_scope=False)
    db.add(invite_name="A", module="part4", question="Scoped question", in_scope=True)
    db.add(invite_name="A", module="part4", question="Errored question", in_scope=False, error="timeout")
    db.add(invite_name="A", module="part3", question="Other module question", in_scope=False)
    db.add(invite_name="A", module="part4", question="what is the  capital of France?", in_scope=False)
    return tmp_path / "log.sqlite3"


def make_questions(tmp_path):
    q = tmp_path / "q.json"
    q.write_text(json.dumps({"questions": [{"id": "x-01", "cat": "none", "module": "part4",
                                            "q": "What is the capital of France?", "expect": {}}]}))
    return q


def test_extract(tmp_path):
    db = make_db(tmp_path)
    items = extract(db, make_questions(tmp_path))
    assert [i["q"] for i in items] == ["Why is the sky blue?", "how do i DEPLOY?"]
    assert items[0] == {"id": "h-01", "cat": "heldout", "module": "part4", "q": "Why is the sky blue?",
                        "slide_id": "s3", "expect": {}}
    assert items[1]["id"] == "h-02"
    assert len(extract(db, make_questions(tmp_path), limit=1)) == 1


def test_heldout_main_writes_private(tmp_path, monkeypatch):
    db = make_db(tmp_path)
    import heldout_from_log
    monkeypatch.setattr(heldout_from_log, "PRIVATE", tmp_path / "private")
    out = tmp_path / "private" / "h.json"
    assert main(["--db", str(db), "--out", str(out), "--questions", str(make_questions(tmp_path))]) == 0
    assert len(json.loads(out.read_text())["questions"]) == 2
    assert main(["--db", str(db), "--out", str(tmp_path / "private"),
                 "--questions", str(make_questions(tmp_path))]) == 2


def test_extract_odd_path(tmp_path):
    d = tmp_path / "we ird#dir%20?x"
    d.mkdir()
    db = make_db(d)
    assert len(extract(db, make_questions(tmp_path))) == 2


def test_heldout_refuses_public_path(tmp_path):
    db = make_db(tmp_path)
    assert main(["--db", str(db), "--out", str(EVAL / "heldout.json")]) == 2
    assert main(["--db", str(db), "--out", str(tmp_path / "h.json")]) == 2
    assert not (EVAL / "heldout.json").exists()


def test_baseline_copies_have_no_raw_calls():
    files = sorted((EVAL / "results").glob("2026-12-16-baseline-*.jsonl"))
    assert [f.name for f in files] == ["2026-12-16-baseline-gemma4.jsonl", "2026-12-16-baseline-qwen4.jsonl"]
    for f in files:
        lines = f.read_text().splitlines()
        assert len(lines) == 70 and all("raw_calls" not in json.loads(l) for l in lines)
        assert not re.search(r"[0-9a-f]{32}", f.read_text())


@pytest.mark.parametrize("tool", ["eval/heldout_from_log.py", "eval/judge_packet.py"])
def test_cli_runs_outside_pytest(tool):
    r = subprocess.run([sys.executable, tool, "--help"], cwd=ASK_DIR, capture_output=True)
    assert r.returncode == 0, r.stderr
