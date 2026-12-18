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


REC = {"event": "voice", "status": "ok", "ms_rewrite": 1000, "ms_first_audio": 1400, "ms_first_chunk": 2000, "ms_done": 7000,
       "reveal_ms": 3000, "body_words": 50, "retried": False, "shortened": False, "rate": 24000, "audio_s": 20.0, "render_ms": 6000,
       "frame_ms": [1400, 2000, 3000], "frame_samples": [24000, 48000, 480000], "chars": 300}


def test_summary_v1_formulas():
    s = voice_eval.summarize([REC])["V1"]
    assert (s["rtf"], s["underrun_free_pct"], s["max_chars"], s["pass"]) == (3.333, 100.0, 300, True)
    late = {**REC, "frame_ms": [1400, 2000, 3600]}   # 3600 + 500 > 2000 + 1000 * 48000 / 24000 = 4000
    assert voice_eval.summarize([late])["V1"]["underrun_free_pct"] == 0.0
    assert voice_eval.summarize([REC])["V2"]["pass"] is True and voice_eval.pct([1, 2, 3, 4], 0.5) == 2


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


def _top(n, key, value, total=1000):
    recs = [dict(REC) for _ in range(total)]
    for r in recs[:n]:
        r[key] = value
    return voice_eval.summarize(recs)["V1"]


@pytest.mark.parametrize("key,limit,q", [("ms_rewrite", 1200, 0.5), ("ms_rewrite", 2000, 0.95), ("ms_first_audio", 3000, 0.95),
                                         ("ms_first_chunk", 2500, 0.5), ("ms_first_chunk", 3500, 0.95),
                                         ("ms_done", 8000, 0.5), ("ms_done", 11000, 0.95)])
def test_percentile_limits_are_pinned(key, limit, q):
    n = 1000 - math.ceil(q * 1000) + 1       # the top (1 - q) share plus one lands on the percentile index
    extra = {"reveal_ms": 10 ** 6} if key == "ms_first_chunk" else {}
    def run(v):
        recs = [{**REC, **extra} for _ in range(1000)]
        for r in recs[:n]:
            r[key] = v
        return voice_eval.summarize(recs)["V1"]["pass"]
    assert run(limit) is True and run(limit + 1) is False


def test_rtf_edge():
    assert voice_eval.summarize([{**REC, "audio_s": 15.0}])["V1"]["pass"] is True        # 15 / 6 = 2.5
    assert voice_eval.summarize([{**REC, "audio_s": 14.99}])["V1"]["pass"] is False


def test_rtf_skips_records_missing_either_field():
    s = voice_eval.summarize([REC, {**REC, "render_ms": None}, {**REC, "audio_s": None}])["V1"]
    assert s["rtf"] == 3.333


def test_underrun_bound_is_inclusive():
    on = {**REC, "frame_ms": [1400, 2000, 3500]}    # 3500 + 500 == 2000 + 1000 * 48000 / 24000
    assert voice_eval.summarize([on])["V1"]["underrun_free_pct"] == 100.0
    assert voice_eval.summarize([{**on, "frame_ms": [1400, 2000, 3501]}])["V1"]["underrun_free_pct"] == 0.0


def test_gates_use_raw_counts_not_rounded_ratios():
    def v1(n_late, key, value):
        recs = [dict(REC) for _ in range(1000)]
        for r in recs[:n_late]: r[key] = value
        return voice_eval.summarize(recs)["V1"]["pass"]
    assert v1(100, "reveal_ms", 1000) is True and v1(101, "reveal_ms", 1000) is False      # 90.0% passes, 89.9% fails
    assert v1(50, "frame_ms", [1400, 2000, 3600]) is True and v1(51, "frame_ms", [1400, 2000, 3600]) is False   # 95.0% / 94.9%
    seeded = [{"event": "seeded", "id": str(i), "cat": "invented_number", "status": "check_numbers"} for i in range(3000)]
    seeded.append({"event": "seeded", "id": "x", "cat": "invented_number", "status": None})
    assert voice_eval.summarize(seeded)["V3_seeded"]["pass"] is False


def test_missing_ms_done_counts_against_done_gate():
    ok = _top(50, "ms_done", None)                       # 5% incomplete: p95 index still a real value
    assert ok["pass"] is True and ok["n_done"] == 950 and ok["done_incomplete"] == 50
    bad = _top(51, "ms_done", None)
    assert bad["pass"] is False and bad["ms_done_p95"] is None and bad["done_incomplete"] == 51
    json.dumps(bad, allow_nan=False)


def test_max_chars_covers_failed_renders():
    failed = {"event": "voice", "status": "render_failed", "chars": 450}
    assert voice_eval.summarize([REC, failed])["V1"]["max_chars"] == 450
