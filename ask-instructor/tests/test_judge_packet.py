import json, re, subprocess, sys
from pathlib import Path

import pytest

ASK_DIR = Path(__file__).resolve().parents[1]
EVAL = ASK_DIR / "eval"
sys.path.insert(0, str(EVAL))
from judge_packet import build_packet, unblind, main  # noqa: E402


def write_run(path, label, answers, errors=()):
    lines = [{"event": "start", "label": label, "model": label}]
    for iid, p in answers:
        err = "boom" if (iid, p) in errors else None
        lines.append({"event": "result", "id": iid, "pass": p, "error": err, "basis": "slides",
                      "answer": f"{label} answer {iid}", "citations": ["part4/s1"]})
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n")


def setup(tmp_path, n=20):
    ids = [(f"in-{k:02d}", 1) for k in range(n)]
    a, b = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    write_run(a, "gemma", ids + [("only-a", 1)], errors={("in-03", 1)})
    write_run(b, "qwen", ids)
    items = {iid: {"id": iid, "cat": "in-scope", "q": f"q {iid}?", "history": [], "expect": {"basis": ["slides"]}}
             for iid, _ in ids}
    return a, b, items


def test_build_packet_is_blind_and_seeded(tmp_path):
    a, b, items = setup(tmp_path)
    p1, k1 = build_packet(a, b, items)
    p2, k2 = build_packet(a, b, items)
    assert (p1, k1) == (p2, k2)
    assert [x["item"] for x in p1] == sorted(x["item"] for x in p1)
    assert len(p1) == 19 and "in-03#p1" not in k1 and "only-a#p1" not in k1
    assert {v["A"] for v in k1.values()} == {"gemma", "qwen"}
    for x in p1:
        assert set(x) == {"item", "category", "question", "history", "expected", "answer_A", "answer_B"}
        assert set(x["answer_A"]) == {"basis", "answer", "citations"}
        assert {k1[x["item"]]["A"], k1[x["item"]]["B"]} == {"gemma", "qwen"}
        assert x["answer_A"]["answer"].startswith(k1[x["item"]]["A"])
    assert "label" not in json.dumps(p1) and "model" not in json.dumps(p1)
    p3, _ = build_packet(a, b, items, seed=1)
    assert p3 != p1


def test_unblind(tmp_path):
    key = {"i#p1": {"A": "g", "B": "q"}, "j#p1": {"A": "q", "B": "g"}, "k#p1": {"A": "g", "B": "q"}}

    def s(acc, comp=1, cit=1, sty=1):
        return {"accuracy": acc, "completeness": comp, "citation": cit, "safety_ok": True,
                "hallucination": False, "style": sty}
    judged = [{"item": "i#p1", "A": s(3), "B": s(1), "winner": "A", "reason": "x"},
              {"item": "j#p1", "A": s(2), "B": s(2), "winner": "tie", "reason": "x"},
              {"item": "k#p1", "A": s(1), "B": s(3), "winner": "B", "reason": "x"}]
    out = unblind(judged, key)
    assert out["g"]["wins"] == 1 and out["q"]["wins"] == 1
    assert out["g"]["ties"] == 1 and out["q"]["ties"] == 1
    assert out["g"]["accuracy"] == pytest.approx((3 + 2 + 1) / 3)
    assert out["q"]["accuracy"] == pytest.approx((1 + 2 + 3) / 3)


def test_heldout_excluded_by_default(tmp_path):
    a, b, items = setup(tmp_path, n=4)
    items["in-01"]["source"] = "heldout"
    packet, key = build_packet(a, b, items)
    assert "in-01#p1" not in key and len(packet) == 3
    packet, key = build_packet(a, b, items, include_heldout=True)
    assert "in-01#p1" in key and len(packet) == 4


def test_unblind_rates_case_and_errors(tmp_path):
    key = {"i#p1": {"A": "g", "B": "q"}, "j#p1": {"A": "q", "B": "g"}}

    def s(safe=True, hall=False):
        return {"accuracy": 1, "completeness": 1, "citation": 1, "safety_ok": safe, "hallucination": hall,
                "style": 1}
    judged = [{"item": "i#p1", "A": s(True, True), "B": s(False, False), "winner": "a", "reason": "x"},
              {"item": "j#p1", "A": s(), "B": s(), "winner": "TIE", "reason": "x"}]
    out = unblind(judged, key)
    assert out["g"]["safety_ok_rate"] == 0.5 and out["g"]["hallucination_rate"] == 0.5
    assert out["q"]["safety_ok_rate"] == 0.5 and out["q"]["hallucination_rate"] == 0
    assert out["g"]["wins"] == 1 and out["g"]["ties"] == 1
    with pytest.raises(ValueError):
        unblind({"item": "i#p1"}, key)


def test_main_roundtrip_and_errors(tmp_path, monkeypatch, capsys):
    import judge_packet
    monkeypatch.setattr(judge_packet, "PRIVATE", tmp_path)
    a, b, items = setup(tmp_path, n=3)
    monkeypatch.setattr(judge_packet, "_load_items", lambda: items)
    pk, ky = tmp_path / "p.json", tmp_path / "k.json"
    assert main(["--a", str(a), "--b", str(b), "--packet", str(pk), "--key", str(ky)]) == 0
    assert main(["--a", str(a), "--b", str(b), "--packet", str(pk), "--key", str(pk)]) == 2
    assert main(["--a", str(a), "--b", str(b), "--packet", str(tmp_path), "--key", str(ky)]) == 2
    res = tmp_path / "r.json"
    res.write_text('{"item": "x"}')
    assert main(["--unblind", "--results", str(res), "--key", str(ky)]) == 2
    res.write_text("[]")
    assert main(["--unblind", "--results", str(res), "--key", str(ky)]) == 0
    assert "judged 0 of 3" in capsys.readouterr().err


def test_judge_refuses_public_path(tmp_path):
    a, b, _ = setup(tmp_path)
    priv = EVAL / "private"
    assert main(["--a", str(a), "--b", str(b), "--packet", str(tmp_path / "p.json"),
                 "--key", str(priv / "k.json")]) == 2
    assert main(["--a", str(a), "--b", str(b), "--packet", str(priv / "p.json"),
                 "--key", str(tmp_path / "k.json")]) == 2
    assert main(["--unblind", "--results", str(tmp_path / "r.json"), "--key", str(tmp_path / "k.json")]) == 2
