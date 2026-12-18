import json
import math
import re
from pathlib import Path

import pytest

import voice_eval

EVAL = Path(__file__).resolve().parents[1] / "eval"
DETERMINISTIC = ("invented_number", "changed_number", "invented_name", "source_talk", "over_cap", "canary")


def seeded_results():
    out = []
    voice_eval.run_seeded(json.loads((EVAL / "voice_seeded.json").read_text())["items"], out.append, judge=None)
    return out


def test_seeded_set_shape():
    items = json.loads((EVAL / "voice_seeded.json").read_text())["items"]
    counts = {c: sum(i["cat"] == c for i in items) for c in {i["cat"] for i in items}}
    assert counts == {"clean": 40, "invented_number": 15, "changed_number": 10, "invented_name": 15, "source_talk": 10, "over_cap": 5, "canary": 5, "semantic_flip": 15}
    assert len({i["id"] for i in items}) == 115


def test_seeded_recall_is_total_and_clean_items_pass():
    res = seeded_results()
    assert all(r["status"] is None for r in res if r["cat"] == "clean")
    assert all(r["status"] is not None for r in res if r["cat"] in DETERMINISTIC)
    assert all(r["status"] == "check_canary" for r in res if r["cat"] == "canary")


def test_summary_v1_formulas():
    recs = [{"event": "voice", "status": "ok", "ms_rewrite": 1000, "ms_first_chunk": 2000, "reveal_ms": 3000, "body_words": 50, "retried": False,
             "shortened": False, "chunk_ready_ms": [2000, 4500], "chunk_seconds": [2.0, 3.0], "chunk_render_ms": [1000, 1000], "chunk_chars": [40, 120]}]
    s = voice_eval.summarize(recs)
    assert s["V1"]["joins_ok_pct"] == 0.0 and s["V1"]["rtf"] == 2.5 and s["V1"]["max_chunk_chars"] == 120   # gap = 4500 - (2000 + 2000) = 500 > 300
    assert s["V2"]["pass"] is True and voice_eval.pct([1, 2, 3, 4], 0.5) == 2


def test_packet_refuses_public_path(tmp_path):
    (tmp_path / "r.jsonl").write_text("")
    with pytest.raises(SystemExit) as e:
        voice_eval.main(["--packet", str(tmp_path / "x.md"), "--summarize-input", str(tmp_path / "r.jsonl")])
    assert e.value.code == 2 and not (tmp_path / "x.md").exists()


def test_emit_program_embeds_only_needed_fields(tmp_path):
    e2 = tmp_path / "e2.jsonl"
    e2.write_text("\n".join(json.dumps(r) for r in [{"event": "start"}, {"event": "result", "pass": 1, "id": "in-01", "module": "part4", "basis": "slides",
        "answer": "A.", "citations": ["part4/s5"], "leaked": False, "raw_calls": [{"raw": "X"}]}, {"event": "result", "pass": 2, "id": "in-01", "answer": "B."}]))
    prog = voice_eval.emit_program(EVAL, e2)
    assert "raw_calls" not in prog and '"B."' not in prog and '"in-01"' in prog and "from __future__" not in prog
    assert not re.search(r"^(from|import) ask_service", Path(voice_eval.__file__).read_text(), re.M)
