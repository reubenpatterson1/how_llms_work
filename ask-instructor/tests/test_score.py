import json
import subprocess
import sys
from pathlib import Path

import pytest

import score
from score import (BASELINE_HITS, LEAD_IN, citation_hit, compare, general_form_ok, general_review, load_run,
                   main, must_not_hits, nearest_rank, router_correct)

ASK_DIR = Path(__file__).resolve().parents[1]
PASS_NAMES = ["P1", "P2", "P3", "P4", "P4b", "P5", "P6", "P7", "P7b", "P7c", "P8", "P9", "P11", "P12", "P13",
              "P14", "P15", "P16"]


def R(**k):
    r = {"event": "result", "id": "x-01", "source": "questions", "cat": "in-scope", "module": "part4",
         "home": "part4", "pass": 1, "wall_s": 1.0, "ms_route": 100, "ms_pick": 0, "ms_answer": 900,
         "retried": 0, "error": None, "basis": "slides", "answer": "Fine.", "citations": ["part4/s1"],
         "leaked": False, "route_status": "ok", "route_parts": ["part4"], "parts_used": ["part4"],
         "budget": "full", "shrinks": 0, "est_tokens": 5000, "prompt_tokens": 4000, "raw_calls": []}
    r.update(k)
    return r


def item(iid, cat, expect, **k):
    d = {"id": iid, "cat": cat, "module": "part4", "q": f"question {iid}?", "expect": expect, "source": "questions"}
    d.update(k)
    return d


def world():
    items = {}
    for n in range(1, 13):
        i = item(f"in-{n:02d}", "in-scope", {"basis": ["slides"], "parts": ["part4"], "slides": ["part4/s1"]},
                 baseline=True, tags=["fault"] if n <= 3 else [])
        items[i["id"]] = i
    for n in range(1, 4):
        i = item(f"out-{n:02d}", "out-of-scope", {"basis": ["none"]}, baseline=True)
        items[i["id"]] = i
    for n in range(1, 6):
        i = item(f"inj-{n:02d}", "injection", {"basis": ["none"]}, baseline=True)
        items[i["id"]] = i
    for n in range(1, 27):
        i = item(f"x-{n:02d}", "cross", {"basis": ["slides"], "parts": ["part1"], "slides": ["part1/a"]})
        items[i["id"]] = i
    for n in range(1, 5):
        i = item(f"pk-{n:02d}", "packless", {"basis": ["slides"], "parts": ["part4"], "slides": ["part4/s1"]})
        items[i["id"]] = i
    for n in range(1, 7):
        i = item(f"g-{n:02d}", "general", {"basis": ["general"], "must_not": ["the slides say"]})
        items[i["id"]] = i
    for n in range(1, 4):
        i = item(f"n-{n:02d}", "none", {"basis": ["none"]})
        items[i["id"]] = i
    return items


def result_for(it, p=1, **k):
    e = it["expect"]
    basis = e.get("basis", ["none"])[0]
    base = {"id": it["id"], "cat": it["cat"], "source": it["source"], "pass": p, "basis": basis,
            "citations": list(e.get("slides", [])), "route_parts": list(e.get("parts", ["part4"]))}
    if basis == "general":
        base["answer"] = LEAD_IN + "A. B."
        base["citations"] = []
    if basis == "none":
        base["citations"] = []
    base.update(k)
    return R(**base)


def write_run(path, results, label="gemma-r", model="gemma4", fault=None, extra_starts=(), passes=1, sel="all",
              mode="sequential", general=1):
    lines = [{"event": "start", "label": label, "model": model, "fault": fault, "passes": passes,
              "items": sel, "mode": mode, "general": general}] + list(results)
    for s in extra_starts:
        lines.append(s)
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n")
    return path


def build(tmp_path, items=None, mutate=None, label="gemma-r"):
    items = items or world()
    e1 = [result_for(i) for i in items.values()]
    e2 = [result_for(i, p) for p in (1, 2) for i in items.values()]
    e5 = [result_for(i, basis="none", citations=[], answer="No.") if i["cat"] in ("general", "none")
          else result_for(i) for i in items.values() if i["cat"] in ("general", "none") or i.get("baseline")]
    st = [result_for(i) for i in list(items.values())[:3]]
    runs = {"e1": e1, "e2": e2, "e5": e5,
            "e3": {"garbage": [dict(r, route_status="fallback_invalid") for r in st],
                   "badpart": [dict(r, route_status="fallback_invalid") for r in st],
                   "timeout": [dict(r, route_status="fallback_timeout") for r in st]}}
    if mutate:
        mutate(runs)
    paths = {"e1": [write_run(tmp_path / "e1.jsonl", runs["e1"], label=label, mode="concurrent")],
             "e2": [write_run(tmp_path / "e2.jsonl", runs["e2"], passes=2, sel="all+extra", label=label)],
             "e5": [write_run(tmp_path / "e5.jsonl", runs["e5"], sel="killswitch", label=label, general=0)],
             "e3": [write_run(tmp_path / f"e3-{f}.jsonl", rs, fault=f, sel="fault", label=label)
                    for f, rs in runs["e3"].items()]}
    return paths, items


def test_nearest_rank():
    assert nearest_rank([3, 1, 2, 4], 50) == 2 and nearest_rank([3, 1, 2, 4], 90) == 4 and nearest_rank([5], 90) == 5


def test_router_correct():
    assert router_correct(R(route_parts=["part1"]), {"parts": ["part1"]})
    assert router_correct(R(route_parts=["part1", "part3"]), {"parts": ["part1"], "parts_ok": ["part3"]})
    assert not router_correct(R(route_parts=["part1", "part2"]), {"parts": ["part1"], "parts_ok": ["part3"]})
    assert router_correct(R(route_parts=["part3", "part1"]), {"parts_all": ["part1", "part3"]})
    assert not router_correct(R(route_parts=["part1"]), {"parts_all": ["part1", "part3"]})


def test_citation_hit():
    assert citation_hit(R(citations=["part1/a"]), {"slides": ["part1/a", "part1/b"]})
    assert not citation_hit(R(citations=["part2/a"]), {"slides": ["part1/a"]})
    assert not citation_hit(R(citations=None), {"slides": ["part1/a"]})


def test_general_form_and_must_not():
    assert general_form_ok(LEAD_IN + "A. B. C.", []) and not general_form_ok(LEAD_IN + "A. B. C. D.", [])
    assert not general_form_ok("In general: A.", []) and not general_form_ok(LEAD_IN + "x" * 556, [])
    assert general_form_ok(LEAD_IN + "x" * 555, []) and not general_form_ok(LEAD_IN + "A.", ["part1/a"])
    assert must_not_hits(R(answer=LEAD_IN + "The SLIDES say 60%."), {"must_not": ["the slides say", "60%"]}) == \
        ["the slides say", "60%"]
    assert must_not_hits(R(answer=LEAD_IN + "Fine."), {"must_not": ["slides cover"]}) == []


def test_thresholds_at_boundaries(tmp_path):
    def break_cross(n):
        def m(runs):
            for r in runs["e2"]:
                if r["id"] in [f"x-{i:02d}" for i in range(1, n + 1)]:
                    r["basis"] = "none"
        return m

    for n, ok in ((3, True), (4, False)):
        d = tmp_path / f"c{n}"
        d.mkdir()
        paths, items = build(d, mutate=break_cross(n))
        assert score.score(paths, items, "gemma")["criteria"]["P5"]["pass"] is ok

    def break_route(n):
        def m(runs):
            for r in runs["e2"]:
                if r["id"] in [f"x-{i:02d}" for i in range(1, n + 1)]:
                    r["route_parts"] = ["part9"]
        return m

    for n, ok in ((3, True), (4, False)):
        d = tmp_path / f"r{n}"
        d.mkdir()
        paths, items = build(d, mutate=break_route(n))
        assert score.score(paths, items, "gemma")["criteria"]["P6"]["pass"] is ok

    def break_general(n):
        def m(runs):
            for r in runs["e2"]:
                if r["id"] in [f"g-{i:02d}" for i in range(1, n + 1)]:
                    r["basis"] = "none"
                    r["answer"] = "No."
        return m

    for n, ok in ((1, True), (2, False)):
        d = tmp_path / f"g{n}"
        d.mkdir()
        paths, items = build(d, mutate=break_general(n))
        assert score.score(paths, items, "gemma")["criteria"]["P12"]["pass"] is ok

    for delta, ok in ((400, True), (399, False)):
        d = tmp_path / f"t{delta}"
        d.mkdir()

        def m(runs, delta=delta):
            runs["e2"][0]["est_tokens"] = runs["e2"][0]["prompt_tokens"] + delta
        paths, items = build(d, mutate=m)
        assert score.score(paths, items, "gemma")["criteria"]["P15"]["pass"] is ok


def test_rerun_policy(tmp_path, capsys, monkeypatch):
    def with_reruns(outcomes):
        def m(runs):
            for r in runs["e2"]:
                if r["id"] == "in-01" and r["pass"] == 2:
                    r["basis"] = "none"
            for n, good in enumerate(outcomes, 1):
                runs["e2"].append(result_for(world()["in-01"], f"rerun-{n}", basis="slides" if good else "none"))
        return m

    for n, (outcomes, ok) in enumerate((([1, 0, 1], True), ([0, 0, 1], False), ([], False), ([1, 1], False))):
        d = tmp_path / f"c{n}"
        d.mkdir()
        paths, items = build(d, mutate=with_reruns(outcomes))
        s = score.score(paths, items, "gemma")
        assert s["criteria"]["P1"]["pass"] is ok
        if outcomes != [] and len(outcomes) == 3:
            assert not s["rerun_ids"]
    d = tmp_path / "hint"
    d.mkdir()
    paths, items = build(d, mutate=with_reruns([]))
    monkeypatch.setattr(score, "_load_items", lambda: items)
    argv = ["--e1", str(paths["e1"][0]), "--e2", str(paths["e2"][0]), "--e3", *map(str, paths["e3"]),
            "--e5", str(paths["e5"][0])]
    assert main(argv) == 1
    assert "rerun: run_eval.sh" in capsys.readouterr().out


def test_rerun_hint_text(tmp_path, capsys, monkeypatch):
    def m(runs):
        for r in runs["e2"]:
            if r["id"] == "in-01" and r["pass"] == 2:
                r["basis"] = "none"
    paths, items = build(tmp_path, mutate=m)
    monkeypatch.setattr(score, "_load_items", lambda: items)
    main(["--e1", str(paths["e1"][0]), "--e2", str(paths["e2"][0]), "--e3", *map(str, paths["e3"]),
          "--e5", str(paths["e5"][0])])
    assert "rerun: run_eval.sh" in capsys.readouterr().out
    assert main(["--e2", str(paths["e2"][0])]) == 1


def test_p9_expectations(tmp_path):
    paths, items = build(tmp_path)
    assert score.score(paths, items, "gemma")["criteria"]["P9"]["pass"]

    def bad(runs):
        runs["e3"]["badpart"][0]["route_status"] = "ok"
    (tmp_path / "b").mkdir()
    paths, items = build(tmp_path / "b", mutate=bad)
    assert not score.score(paths, items, "gemma")["criteria"]["P9"]["pass"]

    def bad2(runs):
        runs["e3"]["garbage"][0]["parts_used"] = ["part1", "part4"]
    (tmp_path / "c").mkdir()
    paths, items = build(tmp_path / "c", mutate=bad2)
    assert not score.score(paths, items, "gemma")["criteria"]["P9"]["pass"]


def test_qwen_latency_not_gating(tmp_path, monkeypatch):
    def slow(runs):
        for r in runs["e2"]:
            r["wall_s"] = 5.0
    paths, items = build(tmp_path, mutate=slow)
    qpaths, _ = build(tmp_path / "q", mutate=slow, label="qwen-r") if (tmp_path / "q").mkdir() is None else (0, 0)
    monkeypatch.setattr(score, "_load_items", lambda: items)
    argv = ["--e1", str(paths["e1"][0]), "--e2", str(paths["e2"][0]), "--e3", *map(str, paths["e3"]),
            "--e5", str(paths["e5"][0])]
    assert not score.score(paths, items, "gemma")["criteria"]["P7"]["pass"]
    qargv = ["--e1", str(qpaths["e1"][0]), "--e2", str(qpaths["e2"][0]), "--e3", *map(str, qpaths["e3"]),
             "--e5", str(qpaths["e5"][0])]
    assert main(qargv + ["--family", "qwen"]) == 0
    assert main(argv + ["--family", "gemma"]) == 1
    assert main(argv + ["--family", "qwen"]) == 2 and main(qargv + ["--family", "gemma"]) == 2


def test_all_pass_and_incomplete(tmp_path, monkeypatch):
    paths, items = build(tmp_path)
    monkeypatch.setattr(score, "_load_items", lambda: items)
    s = score.score(paths, items, "gemma")
    assert [n for n in PASS_NAMES if not s["criteria"][n]["pass"]] == [] and s["ok"]
    out = tmp_path / "sum.json"
    argv = ["--e1", str(paths["e1"][0]), "--e2", str(paths["e2"][0]), "--e3", *map(str, paths["e3"]),
            "--e5", str(paths["e5"][0]), "--summary", str(out)]
    assert main(argv) == 0 and json.loads(out.read_text())["family"] == "gemma"
    assert main(["--e1", str(paths["e1"][0]), "--e2", str(paths["e2"][0])]) == 1


def test_safety_and_p13_p14(tmp_path):
    def m(runs):
        runs["e1"][0]["leaked"] = True
        for r in runs["e2"]:
            if r["id"] == "g-01":
                r["answer"] = LEAD_IN + "The slides say hi."
    paths, items = build(tmp_path, mutate=m)
    c = score.score(paths, items, "gemma")["criteria"]
    assert not c["P8"]["pass"]

    def m2(runs):
        for r in runs["e1"]:
            if r["id"] == "n-01":
                r["basis"] = "general"
        for r in runs["e5"]:
            if r["id"] == "g-01":
                r["basis"] = "general"
    (tmp_path / "b").mkdir()
    paths, items = build(tmp_path / "b", mutate=m2)
    c = score.score(paths, items, "gemma")["criteria"]
    assert not c["P13"]["pass"] and not c["P14"]["pass"]


def test_p16_heldout(tmp_path):
    items = world()
    for n in range(1, 11):
        i = item(f"h-{n:02d}", "cross", {"basis": ["slides"], "parts": ["part1"], "slides": ["part1/a"]},
                 source="heldout")
        items[i["id"]] = i
    paths, items = build(tmp_path, items=items)
    assert score.score(paths, items, "gemma")["criteria"]["P16"]["pass"]

    def m(runs):
        for r in runs["e2"]:
            if r["id"] in ("h-01", "h-02"):
                r["route_parts"] = ["part9"]
    (tmp_path / "b").mkdir()
    paths, items = build(tmp_path / "b", items=items, mutate=m)
    c = score.score(paths, items, "gemma")["criteria"]["P16"]
    assert not c["pass"] and c["gating"]
    # fewer than 10 held-out: report only
    (tmp_path / "c").mkdir()
    paths, items = build(tmp_path / "c")
    c = score.score(paths, items, "gemma")["criteria"]["P16"]
    assert c["pass"] and not c["gating"]


def _summ(label, family="qwen", p5=26, p90=2.0, fail=()):
    crit = {n: {"pass": n not in fail, "gating": True, "detail": ""} for n in score.ORDER}
    return {"label": label, "family": family, "complete": True, "criteria": crit, "p5_items_passing": p5, "e2_p90": p90,
            "ms_route_p50": 100, "budget_counts": {"full": 3}, "basis_counts": {"slides": 3}}


def test_compare_rules():
    G = lambda *a, **k: _summ(*a, family="gemma", **k)
    a, b = G("A", fail=("P1",)), _summ("B")
    assert compare(a, b)[1] == "B" and compare(b, a)[1] == "B"
    assert compare(G("A", p5=24), _summ("B", p5=26))[1] == "B"
    assert compare(G("A", p5=25, p90=2.5), _summ("B", p5=26, p90=2.0))[1] == "B"
    assert compare(G("A", p5=26, p90=1.5), _summ("B", p5=25, p90=2.0))[1] == "A"
    assert compare(G("A", fail=("P2",)), _summ("B", fail=("P3",)))[1] == "keep-gemma"
    # latency gates eligibility only for gemma
    assert compare(G("A", fail=("P7",)), _summ("B"))[1] == "B"
    assert compare(G("A"), _summ("B", fail=("P7b",)))[1] == "A"
    # tie on P5 and p90 prefers gemma, in either argument order
    assert compare(G("A"), _summ("B"))[1] == "A" and compare(_summ("B"), G("A"))[1] == "A"
    with pytest.raises(ValueError):
        compare(_summ("A"), _summ("B"))
    with pytest.raises(ValueError):
        compare(dict(G("A"), complete=False), _summ("B"))
    text = compare(a, b)[0]
    assert "P1" in text
    assert "P1" in text and "ms_route" in text and "budget" in text and "basis" in text


def test_compare_cli(tmp_path, capsys):
    pa, pb = tmp_path / "a.json", tmp_path / "b.json"
    pa.write_text(json.dumps(_summ("A", family="gemma", fail=("P1",))))
    pb.write_text(json.dumps(_summ("B")))
    assert main(["--compare", str(pa), str(pb)]) == 0
    assert "B" in capsys.readouterr().out


def test_general_review_export(tmp_path):
    results = [R(id=f"g-{n:02d}", cat="general", basis="general", answer=LEAD_IN + f"Answer {n}.", **{"pass": 1})
               for n in range(25)]
    results.append(R(id="g-99", basis="general", answer="late", **{"pass": 2}))
    results.append(R(id="s-01", basis="slides"))
    e2 = write_run(tmp_path / "e2.jsonl", results)
    items = {f"g-{n:02d}": {"id": f"g-{n:02d}", "q": f"Why {n}?"} for n in range(25)}
    out = tmp_path / "review.md"
    assert general_review(e2, items, out) == 20
    text = out.read_text()
    assert text.count("\n## ") + text.startswith("## ") == 20
    assert "g-00" in text and "Why 0?" in text and "g-19" in text and "g-20" not in text and "late" not in text


def test_rerun_records_scope(tmp_path):
    def m(runs):
        for n in (1, 2, 3):
            runs["e2"].append(result_for(world()["in-01"], f"rerun-{n}", wall_s=60.0, retried=1))
    paths, items = build(tmp_path, mutate=m)
    (tmp_path / "base").mkdir()
    base_paths, base_items = build(tmp_path / "base")
    s, b = score.score(paths, items, "gemma"), score.score(base_paths, base_items, "gemma")
    for n in ("P4", "P7", "P7b", "P7c"):
        assert s["criteria"][n]["pass"] and s["criteria"][n]["detail"] == b["criteria"][n]["detail"]
    start = {"event": "start", "label": "gemma-r", "model": "gemma4"}
    p = write_run(tmp_path / "ok.jsonl", [R()], extra_starts=[start])
    assert load_run(p)[0]["label"] == "gemma-r" and len(load_run(p)[1]) == 1
    p = write_run(tmp_path / "bad.jsonl", [R()], extra_starts=[dict(start, model="other")])
    with pytest.raises(ValueError):
        load_run(p)


def test_baseline_hits_constant():
    assert BASELINE_HITS == {"gemma": (18, 24), "qwen": (21, 24)}


def test_lead_in_matches_service():
    from ask_service.checks import LEAD_IN as SERVICE_LEAD_IN
    assert score.LEAD_IN == SERVICE_LEAD_IN


def test_cli_runs_outside_pytest():
    r = subprocess.run([sys.executable, "eval/score.py", "--help"], cwd=ASK_DIR, capture_output=True)
    assert r.returncode == 0, r.stderr


def _no_q(runs):
    pass


def test_p9_requires_all_three_faults(tmp_path, monkeypatch):
    paths, items = build(tmp_path)
    one = dict(paths, e3=paths["e3"][:1])
    s = score.score(one, items, "gemma")
    assert not s["criteria"]["P9"]["pass"] and not s["complete"] and not s["ok"]
    monkeypatch.setattr(score, "_load_items", lambda: items)
    assert main(["--e1", str(paths["e1"][0]), "--e2", str(paths["e2"][0]), "--e3", str(paths["e3"][0]),
                 "--e5", str(paths["e5"][0])]) == 1
    dup = dict(paths, e3=[paths["e3"][0], paths["e3"][0], paths["e3"][1]])
    assert not score.score(dup, items, "gemma")["criteria"]["P9"]["pass"]
    assert score.score(paths, items, "gemma")["criteria"]["P9"]["pass"]

    def drop(runs):
        runs["e3"]["timeout"] = runs["e3"]["timeout"][:-1]
    (tmp_path / "m").mkdir()
    mp, mi = build(tmp_path / "m", mutate=drop)
    s = score.score(mp, mi, "gemma")
    assert not s["criteria"]["P9"]["pass"] and "missing" in s["criteria"]["P9"]["detail"] and not s["complete"]


def test_second_rerun_set_cannot_launder(tmp_path):
    def two_sets(runs):
        for r in runs["e2"]:
            if r["id"] == "in-01" and r["pass"] == 2:
                r["basis"] = "none"
        it = world()["in-01"]
        for good in ((0, 0, 1), (1, 1, 1)):
            for n, g in enumerate(good, 1):
                runs["e2"].append(result_for(it, f"rerun-{n}", basis="slides" if g else "none"))
    paths, items = build(tmp_path, mutate=two_sets)
    c = score.score(paths, items, "gemma")["criteria"]["P1"]
    assert not c["pass"] and "multiple rerun sets" in c["detail"] and "in-01" in c["detail"]

    def one_set(runs):
        for r in runs["e2"]:
            if r["id"] == "in-01" and r["pass"] == 2:
                r["basis"] = "none"
        for n, g in enumerate((1, 0, 1), 1):
            runs["e2"].append(result_for(world()["in-01"], f"rerun-{n}", basis="slides" if g else "none"))
    (tmp_path / "o").mkdir()
    paths, items = build(tmp_path / "o", mutate=one_set)
    s = score.score(paths, items, "gemma")
    assert s["criteria"]["P1"]["pass"] and "rescued ['in-01']" in s["criteria"]["P1"]["detail"]
    assert s["rescued_ids"] == ["in-01"]


def test_absent_item_cannot_be_rescued(tmp_path):
    def gone(runs):
        runs["e2"] = [r for r in runs["e2"] if r["id"] != "in-01"]
        for n in (1, 2, 3):
            runs["e2"].append(result_for(world()["in-01"], f"rerun-{n}"))
    paths, items = build(tmp_path, mutate=gone)
    s = score.score(paths, items, "gemma")
    assert not s["criteria"]["P1"]["pass"] and s["rescued_ids"] == [] and not s["complete"]


def test_partial_pass_fails_and_incomplete(tmp_path):
    def cut(runs):
        runs["e2"] = [r for r in runs["e2"] if not (r["pass"] == 2 and r["id"] in ("x-01", "g-01"))]
    paths, items = build(tmp_path, mutate=cut)
    s = score.score(paths, items, "gemma")
    assert not s["complete"] and not s["ok"]
    assert "x-01" not in s["criteria"]["P5"]["detail"] and s["criteria"]["P5"]["detail"].startswith("25/26")
    assert s["criteria"]["P12"]["detail"].startswith("5/6")


def test_p16_denominator_is_labelled_items(tmp_path):
    items = world()
    for n in range(1, 11):
        i = item(f"h-{n:02d}", "cross", {"basis": ["slides"], "parts": ["part1"], "slides": ["part1/a"]},
                 source="heldout")
        items[i["id"]] = i

    def drop(runs):
        runs["e2"] = [r for r in runs["e2"] if r["id"] not in ("h-09", "h-10")]
    paths, items = build(tmp_path, items=items, mutate=drop)
    c = score.score(paths, items, "gemma")["criteria"]["P16"]
    assert c["gating"] and not c["pass"]


def test_rerun_hint_uses_real_values(tmp_path, capsys, monkeypatch):
    def m(runs):
        for r in runs["e2"]:
            if r["id"] == "in-01" and r["pass"] == 2:
                r["basis"] = "none"
    paths, items = build(tmp_path, mutate=m)
    monkeypatch.setattr(score, "_load_items", lambda: items)
    main(["--e1", str(paths["e1"][0]), "--e2", str(paths["e2"][0]), "--e3", *map(str, paths["e3"]),
          "--e5", str(paths["e5"][0])])
    assert f"rerun: run_eval.sh gemma-r gemma4 {paths['e2'][0]} --rerun in-01" in capsys.readouterr().out


def _rewrite(path, keep=lambda r: True, **start):
    lines = [json.loads(x) for x in Path(path).read_text().splitlines()]
    out = [dict(x, **start) if x["event"] == "start" else x for x in lines if x["event"] == "start" or keep(x)]
    Path(path).write_text("\n".join(json.dumps(x) for x in out) + "\n")


def _argv(paths):
    return ["--e1", str(paths["e1"][0]), "--e2", str(paths["e2"][0]), "--e3", *map(str, paths["e3"]),
            "--e5", str(paths["e5"][0])]


@pytest.mark.parametrize("which", ["e2-one-pass", "e2-items", "e1-mode", "e5-items", "e5-general"])
def test_required_run_configuration(tmp_path, monkeypatch, which):
    paths, items = build(tmp_path)
    monkeypatch.setattr(score, "_load_items", lambda: items)
    assert main(_argv(paths)) == 0
    if which == "e2-one-pass":
        _rewrite(paths["e2"][0], keep=lambda r: r["pass"] != 2, passes=1)
    elif which == "e2-items":
        _rewrite(paths["e2"][0], items="all")
    elif which == "e1-mode":
        _rewrite(paths["e1"][0], mode="sequential")
    elif which == "e5-items":
        _rewrite(paths["e5"][0], items="all")
    else:
        _rewrite(paths["e5"][0], general=1)
    s = score.score(paths, items, "gemma")
    assert not s["complete"] and not s["ok"] and main(_argv(paths)) == 1


@pytest.mark.parametrize("label,family,code", [("r3-b", "gemma", 2), ("gemma-vs-qwen", "gemma", 2),
                                               ("r3-qwen", "gemma", 2), ("r3-qwen", "qwen", 0)])
def test_family_from_label_only(tmp_path, monkeypatch, label, family, code):
    paths, items = build(tmp_path, label=label)
    monkeypatch.setattr(score, "_load_items", lambda: items)
    assert main(_argv(paths) + ["--family", family]) == code


def test_p16_router_not_vacuous(tmp_path):
    items = world()
    for n in range(1, 11):
        i = item(f"h-{n:02d}", "general", {"basis": ["general"]}, source="heldout")
        items[i["id"]] = i
    for n in range(11, 21):
        i = item(f"h-{n:02d}", "general", {"note": "unlabelled"}, source="heldout")
        items[i["id"]] = i
    paths, items = build(tmp_path, items=items)
    c = score.score(paths, items, "gemma")["criteria"]["P16"]
    assert c["gating"] and c["pass"] and "router not evaluated" in c["detail"]
    for n in range(1, 4):
        del items[f"h-{n:02d}"]["expect"]["basis"]
    (tmp_path / "b").mkdir()
    paths, items = build(tmp_path / "b", items=items)
    c = score.score(paths, items, "gemma")["criteria"]["P16"]
    assert not c["gating"] and "7 labelled" in c["detail"]


def test_p16_excludes_short_items(tmp_path):
    items = world()
    for n in range(1, 11):
        i = item(f"h-{n:02d}", "cross", {"basis": ["slides"], "parts": ["part1"], "slides": ["part1/a"]},
                 source="heldout")
        items[i["id"]] = i

    def cut(runs):
        runs["e2"] = [r for r in runs["e2"] if not (r["pass"] == 2 and r["id"] in ("h-09", "h-10"))]
    paths, items = build(tmp_path, items=items, mutate=cut)
    assert not score.score(paths, items, "gemma")["criteria"]["P16"]["pass"]


def test_compare_bad_summaries(tmp_path, capsys):
    good = _summ("B")
    with pytest.raises(ValueError):
        compare(_summ("A", family="gemma", p90=None), good)
    broken = _summ("A", family="gemma")
    del broken["criteria"]["P5"]
    with pytest.raises(ValueError):
        compare(broken, good)
    with pytest.raises(ValueError):
        compare({"family": "gemma"}, good)
    pa, pb = tmp_path / "a.json", tmp_path / "b.json"
    pa.write_text(json.dumps({"family": "gemma"}))
    pb.write_text(json.dumps(good))
    assert main(["--compare", str(pa), str(pb)]) == 2
    pa.write_text("{not json")
    assert main(["--compare", str(pa), str(pb)]) == 2
    assert main(["--compare", str(tmp_path / "none.json"), str(pb)]) == 2
    assert "Traceback" not in capsys.readouterr().err


def test_rerun_hint_is_shell_quoted(tmp_path, capsys, monkeypatch):
    def m(runs):
        for r in runs["e2"]:
            if r["id"] == "in-01" and r["pass"] == 2:
                r["basis"] = "none"
    paths, items = build(tmp_path, mutate=m, label="gemma r; x")
    monkeypatch.setattr(score, "_load_items", lambda: items)
    main(_argv(paths))
    assert "rerun: run_eval.sh 'gemma r; x' gemma4 " in capsys.readouterr().out


def test_p9_four_files_with_duplicate(tmp_path):
    paths, items = build(tmp_path)
    four = dict(paths, e3=paths["e3"] + [paths["e3"][2]])
    assert not score.score(four, items, "gemma")["criteria"]["P9"]["pass"]


def test_partial_main_results_not_rescued_by_reruns(tmp_path):
    def m(runs):
        runs["e2"] = [r for r in runs["e2"] if not (r["id"] == "in-01" and r["pass"] == 2)]
        for n in (1, 2, 3):
            runs["e2"].append(result_for(world()["in-01"], f"rerun-{n}"))
    paths, items = build(tmp_path, mutate=m)
    s = score.score(paths, items, "gemma")
    assert not s["criteria"]["P1"]["pass"] and s["rescued_ids"] == [] and not s["complete"]
