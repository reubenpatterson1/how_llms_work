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


def _voice(i, status, spoken="Spoken text."):
    return {"event": "voice", "id": f"in-{i:02d}", "status": status, "spoken": spoken}


def test_packet_requires_answers_after_path_guard(tmp_path, capsys):
    (tmp_path / "r.jsonl").write_text("")
    private = EVAL / "private"
    target = private / "pytest_no_answers.md"
    with pytest.raises(SystemExit) as e:
        voice_eval.main(["--packet", str(target), "--summarize-input", str(tmp_path / "r.jsonl")])
    assert e.value.code == 2 and not target.exists()
    assert "--answers" in capsys.readouterr().err


def test_packet_sections_use_check_rejections_and_ok_or_partial(tmp_path):
    recs = [_voice(1, "check_names"), _voice(2, "busy"), _voice(3, "render_failed"), _voice(4, "timeout"),
            _voice(5, "rewrite_failed"), _voice(6, "partial"), _voice(7, "ok")]
    inp, ans = tmp_path / "r.jsonl", tmp_path / "a.jsonl"
    inp.write_text("\n".join(json.dumps(r) for r in recs))
    ans.write_text("\n".join(json.dumps({"event": "result", "pass": 1, "id": r["id"], "answer": "W."}) for r in recs))
    out = EVAL / "private" / "pytest_sections.md"
    try:
        voice_eval.write_packet(out, inp, ans)
        text = out.read_text()
    finally:
        out.unlink(missing_ok=True)
    rejected, passed = text.split("## Passed")
    assert "in-01" in rejected and all(f"in-0{n}" not in rejected for n in range(2, 8))
    assert "in-06" in passed and "in-07" in passed and "in-02" not in passed and "Written: W." in passed


def test_gates_use_raw_counts_not_rounded_ratios():
    base = {"event": "voice", "status": "ok", "ms_rewrite": 1000, "ms_first_chunk": 2000, "reveal_ms": 3000, "body_words": 50,
            "retried": False, "shortened": False, "chunk_ready_ms": [2000], "chunk_seconds": [3.0], "chunk_render_ms": [1000],
            "chunk_chars": [40]}
    recs = [dict(base) for _ in range(1000)]
    for r in recs[:101]:
        r["reveal_ms"] = 1000          # 101 of 1000 late: 89.9% on time, rounds to 89.9 (not 90)
    assert voice_eval.summarize(recs)["V1"]["pass"] is False
    seeded = [{"event": "seeded", "id": str(i), "cat": "invented_number", "status": "check_numbers"} for i in range(3000)]
    seeded.append({"event": "seeded", "id": "x", "cat": "invented_number", "status": None})
    assert voice_eval.summarize(seeded)["V3_seeded"]["pass"] is False
