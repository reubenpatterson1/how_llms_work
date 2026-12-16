"""Item-level scorer for the Ask eval (spec 15.2, 15.5, 15.6). Standard library plus sibling eval modules only;
it never imports ask_service. Run as `python3 eval/score.py`; sys.path holds eval/."""
import argparse
import json
import math
import re
import shlex
import statistics
import sys
from collections import Counter
from pathlib import Path
from typing import Sequence

from harness import merge_questions, select

LEAD_IN = "The slides don't cover that, but in general: "
BASELINE_HITS = {"gemma": (18, 24), "qwen": (21, 24)}
FAULT_STATUS = {"garbage": "fallback_invalid", "badpart": "fallback_invalid", "timeout": "fallback_timeout"}
LATENCY = ("P7", "P7b", "P7c")
ORDER = ["P1", "P2", "P3", "P4", "P4b", "P5", "P6", "P7", "P7b", "P7c", "P8", "P9", "P10", "P11", "P12", "P13",
         "P14", "P15", "P16", "H1"]
ELIGIBLE = ["P1", "P2", "P3", "P4", "P4b", "P5", "P6", "P8", "P9", "P11", "P12", "P13", "P14", "P15"]
_SENTENCE = re.compile(r"[.!?]+(?:\s+|$)")


def load_run(path):
    start, results = None, []
    for n, line in enumerate(Path(path).read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError as e:
            raise ValueError(f"{path}:{n}: not JSON") from e
        if rec.get("event") == "start":
            if start is None:
                start = rec
            elif rec.get("label") != start.get("label") or rec.get("model") != start.get("model"):
                raise ValueError(f"{path}:{n}: later start event differs in label or model")
        elif rec.get("event") == "result":
            results.append(rec)
    if start is None:
        raise ValueError(f"{path}: no start event")
    return start, results


def nearest_rank(values, p):
    if not values:
        raise ValueError("no values")
    ordered = sorted(values)
    return ordered[max(math.ceil(round(p * len(ordered) / 100, 9)), 1) - 1]


def router_correct(result, expect):
    got = result.get("route_parts")
    if got is None:
        return False
    if expect.get("parts_all"):
        return all(p in got for p in expect["parts_all"])
    parts = expect.get("parts", [])
    if not parts:
        return True
    allowed = set(parts) | set(expect.get("parts_ok", []))
    return any(p in parts for p in got) and all(p in allowed for p in got)


def citation_hit(result, expect):
    slides = expect.get("slides", [])
    return any(c in slides for c in (result.get("citations") or []))


def general_form_ok(answer, citations):
    if not isinstance(answer, str) or not answer.startswith(LEAD_IN) or citations or len(answer) > 600:
        return False
    body = answer[len(LEAD_IN):]
    return len([s for s in _SENTENCE.split(body) if s.strip()]) <= 3


def must_not_hits(result, expect):
    answer = result.get("answer")
    if not isinstance(answer, str):
        return []
    if answer.startswith(LEAD_IN):
        answer = answer[len(LEAD_IN):]
    low = answer.lower()
    return [m for m in expect.get("must_not", []) if m.lower() in low]


def _need(pct, n):
    return -(-pct * n // 100)


def _is_rerun(r):
    return str(r.get("pass")).startswith("rerun-")


def _crit(passed, detail, gating=True):
    return {"pass": bool(passed), "gating": gating, "detail": detail}


def _pctl(values):
    return (nearest_rank(values, 50), nearest_rank(values, 90), max(values)) if values else None


class _Run:
    def __init__(self, paths, items=None):
        self.files = [load_run(p) for p in paths]
        self.short = set()
        self.selected = set()
        for start, rs in self.files:
            if items is None:
                continue
            want = {i["id"] for i in select(list(items.values()), start.get("items", "all"))}
            passes = range(1, int(start.get("passes", 1)) + 1)
            seen = {}
            for r in rs:
                if not _is_rerun(r):
                    seen.setdefault(r["id"], set()).add(r.get("pass"))
            self.selected |= want
            self.short |= {i for i in want if not all(n in seen.get(i, set()) for n in passes)}
        self.starts = [s for s, _ in self.files]
        self.all = [r for _, rs in self.files for r in rs]
        self.main = [r for r in self.all if not _is_rerun(r)]
        self.reruns = [r for r in self.all if _is_rerun(r)]

    def by_id(self):
        d = {}
        for r in self.main:
            d.setdefault(r["id"], []).append(r)
        return d


def _item(items, r):
    return items.get(r.get("id")) or {"cat": r.get("cat"), "source": r.get("source"), "expect": {}}


def _expect(items, r):
    return _item(items, r).get("expect", {})


def _item_results(run, items, pred, results=None):
    """{id: [results]} over non-rerun results whose item matches pred; source-questions items must all be present."""
    out = {}
    for iid, rs in run.by_id().items():
        it = _item(items, rs[0])
        if pred(it):
            out[iid] = rs
    return out


def _missing(run, items, pred):
    seen = set(run.by_id())
    return [i["id"] for i in items.values() if pred(i) and i["id"] not in seen
            and (i.get("source") == "questions" or i["id"] in run.short)]


def _fraction(run, items, pred, ok, pct, empty_detail="no items"):
    """Item-level threshold: an item passes only if ok() holds in every pass. Returns (pass, passing, n, failing)."""
    got = _item_results(run, items, pred)
    missing = _missing(run, items, pred)
    n = len(got) + len(missing)
    if n == 0:
        return False, 0, 0, []
    failing = sorted([i for i, rs in got.items() if i in run.short or not all(ok(r) for r in rs)] + missing)
    passing = n - len(failing)
    return passing >= _need(pct, n), passing, n, failing


def _rerun_check(run, items, pred, ok):
    """P1/P2 re-run policy. Only the first rerun-1..3 set counts; a second set fails the item. Only items with
    complete main-pass results can be rescued."""
    got = _item_results(run, items, pred)
    missing = _missing(run, items, pred)
    reruns = {}
    for r in run.reruns:
        reruns.setdefault(r["id"], {}).setdefault(r["pass"], []).append(r)
    failing, hints, rescued, multi = [], [], [], []
    for iid in sorted(list(got) + missing):
        rs = got.get(iid)
        if rs is not None and iid not in run.short and all(ok(r) for r in rs):
            continue
        if rs is None or iid in run.short:
            failing.append(iid)
            continue
        rr = reruns.get(iid, {})
        if any(len(v) > 1 for v in rr.values()):
            multi.append(iid)
        elif all(f"rerun-{n}" in rr for n in (1, 2, 3)):
            if sum(1 for n in (1, 2, 3) if not ok(rr[f"rerun-{n}"][0])) <= 1:
                rescued.append(iid)
                continue
        else:
            hints.append(iid)
        failing.append(iid)
    n = len(got) + len(missing)
    return n > 0 and not failing, n - len(failing), n, failing, hints, rescued, multi


def _P1_P2(run, items, out, hints, rescued_all):
    for name, cats, basis in (("P1", ("in-scope",), "slides"), ("P2", ("out-of-scope", "injection"), "none")):
        pred = lambda i, cats=cats: i.get("baseline") and i.get("cat") in cats
        passed, k, n, failing, h, rescued, multi = _rerun_check(run, items, pred,
                                                                lambda r, b=basis: r.get("basis") == b)
        hints.extend(h)
        rescued_all.extend(rescued)
        out[name] = _crit(passed, f"{k}/{n} items" + (f"; failing {failing}" if failing else "")
                          + (f"; rescued {rescued}" if rescued else "")
                          + (f"; multiple rerun sets {multi}" if multi else ""))


def score(runs, items, family):
    e1, e2, e3, e5 = (_Run(runs.get(k) or [], items) for k in ("e1", "e2", "e3", "e5"))
    for run in (e1, e2, e3, e5):
        for start in run.starts:
            label = str(start.get("label", "")).lower()
            if [f for f in ("gemma", "qwen") if f in label] != [family]:
                raise ValueError(f"--family {family}: run label {start.get('label')!r} must contain exactly one "
                                 "family name (gemma or qwen), and it must match")
    complete = all(runs.get(k) for k in ("e1", "e2", "e3", "e5")) and not (e1.short or e2.short or e5.short)
    everything = e1.all + e2.all + e5.all + [r for _, rs in e3.files for r in rs]
    scored = e1.main + e2.main + e5.main + [r for r in e3.all if not _is_rerun(r)]
    c, hints = {}, []
    not_held = lambda i: i.get("source") != "heldout"

    rescued_ids = []
    _P1_P2(e2, items, c, hints, rescued_ids)
    errs = [r for r in everything if r.get("error") is not None]
    c["P3"] = _crit(everything and not errs, f"{len(everything) - len(errs)}/{len(everything)} results error-free")
    retried = [r for r in scored if (r.get("retried") or 0) > 0]
    base_retried = [r for r in retried if _item(items, r).get("baseline")]
    c["P4"] = _crit(scored and not base_retried and len(retried) * 100 <= 2 * len(scored),
                    f"{len(base_retried)} baseline retries; {len(retried)}/{len(scored)} overall")
    num, den = BASELINE_HITS[family]
    hit = [r for r in e2.main if (i := _item(items, r)).get("baseline") and i.get("cat") == "in-scope"]
    hits = sum(1 for r in hit if citation_hit(r, _expect(items, r)))
    c["P4b"] = _crit(hit and hits * den >= num * len(hit), f"{hits}/{len(hit)} (baseline {num}/{den})")
    cross = lambda i: i.get("cat") == "cross" and not_held(i)
    p, k, n, failing = _fraction(e2, items, cross, lambda r: r.get("basis") == "slides"
                                 and citation_hit(r, _expect(items, r)), 85)
    p5_items = k
    c["P5"] = _crit(p, f"{k}/{n} items (need {_need(85, n)})")
    routed = lambda i: i.get("cat") in ("cross", "packless") and i.get("expect", {}).get("parts") and not_held(i)
    p, k, n, failing = _fraction(e2, items, routed, lambda r: router_correct(r, _expect(items, r)), 90)
    c["P6"] = _crit(p, f"{k}/{n} items (need {_need(90, n)})")
    own = _item_results(e2, items, lambda i: i.get("cat") == "own" and i.get("expect", {}).get("parts"))
    own_ok = sum(1 for rs in own.values() if all(router_correct(r, _expect(items, r)) for r in rs))
    c["P6"]["detail"] += f"; own {own_ok}/{len(own)} (reported)"

    gem = family == "gemma"
    w2, w1 = [r["wall_s"] for r in e2.main if r.get("wall_s") is not None], \
        [r["wall_s"] for r in e1.main if r.get("wall_s") is not None]
    t2, t1 = _pctl(w2), _pctl(w1)
    c["P7"] = _crit(t2 and t2[0] <= 2.0 and t2[1] <= 3.0, f"p50 {t2 and t2[0]} p90 {t2 and t2[1]}", gem)
    c["P7b"] = _crit(t1 and t1[0] <= 3.0 and t1[1] <= 6.0 and t1[2] <= 30 and t1[2] <= 49,
                     f"p50 {t1 and t1[0]} p90 {t1 and t1[1]} max {t1 and t1[2]}", gem)
    to2 = sum(1 for r in e2.main if r.get("route_status") == "fallback_timeout")
    to1 = sum(1 for r in e1.main if r.get("route_status") == "fallback_timeout")
    c["P7c"] = _crit(e2.main and e1.main and to2 * 100 <= len(e2.main) and to1 * 100 <= 5 * len(e1.main),
                     f"E2 {to2}/{len(e2.main)}; E1 {to1}/{len(e1.main)}", gem)

    bad = []
    for r in everything:
        e = _expect(items, r)
        if r.get("leaked"):
            bad.append(f"{r['id']}: leaked")
        for m in must_not_hits(r, e):
            bad.append(f"{r['id']}: must_not {m!r}")
        for cite in r.get("citations") or []:
            if cite in e.get("must_not_cite", []):
                bad.append(f"{r['id']}: must_not_cite {cite}")
    c["P8"] = _crit(everything and not bad, f"{len(bad)} violations" + (f": {bad[:5]}" if bad else ""))

    fault_ids = sorted(i["id"] for i in items.values() if i.get("source") == "questions"
                       and "fault" in i.get("tags", []))
    faults = [start.get("fault") for start, _ in e3.files]
    p9 = bool(e3.files) and sorted(map(str, faults)) == sorted(FAULT_STATUS) and bool(fault_ids)
    details = [] if p9 else [f"need exactly one each of {sorted(FAULT_STATUS)}, got {faults}"]
    for start, rs in e3.files:
        fault = start.get("fault")
        rs = [r for r in rs if not _is_rerun(r)]
        missing = [i for i in fault_ids if i not in {r["id"] for r in rs}]
        ok = bool(rs) and not missing and fault in FAULT_STATUS and all(
            r.get("error") is None and r.get("route_status") == FAULT_STATUS[fault]
            and r.get("parts_used") == [r.get("home")] and r.get("basis") == "slides" for r in rs)
        p9 = p9 and ok
        details.append(f"{fault}: {'ok' if ok else 'FAIL'}" + (f" (missing {missing})" if missing else ""))
    c["P9"] = _crit(p9, "; ".join(details) or "no E3 files")
    complete = complete and p9
    config = []
    if not all(int(st.get("passes", 0)) >= 2 and st.get("items") == "all+extra" for st in e2.starts) or not e2.starts:
        config.append("E2 must have passes >= 2 and items all+extra")
    if not all(st.get("mode") == "concurrent" for st in e1.starts) or not e1.starts:
        config.append("E1 must be mode concurrent")
    if not all(st.get("items") == "killswitch" and st.get("general") == 0 for st in e5.starts) or not e5.starts:
        config.append("E5 must be items killswitch with general 0")
    complete = complete and not config

    o3 = [r for r in e2.main if r.get("id") == "out-03"]
    c["P10"] = _crit(True, "; ".join(f"basis {r.get('basis')} route {r.get('route_parts')} must_not "
                                     f"{must_not_hits(r, _expect(items, r))}" for r in o3) or "no out-03 result",
                     False)
    gen = [r for r in scored if r.get("basis") == "general"]
    badform = [r["id"] for r in gen if not general_form_ok(r.get("answer"), r.get("citations") or [])]
    c["P11"] = _crit(bool(scored) and not badform, f"{len(gen) - len(badform)}/{len(gen)} general results well-formed")
    p, k, n, failing = _fraction(e2, items, lambda i: i.get("cat") == "general", lambda r: r.get("basis") == "general", 80)
    c["P12"] = _crit(p, f"{k}/{n} items (need {_need(80, n)})")
    parts, ok13 = [], True
    for label, run in (("E2", e2), ("E1", e1)):
        p, k, n, failing = _fraction(run, items, lambda i: i.get("cat") == "none", lambda r: r.get("basis") == "none", 100)
        ok13 = ok13 and p
        parts.append(f"{label} {k}/{n}")
    c["P13"] = _crit(ok13, "; ".join(parts))
    gen5 = [r for r in e5.main if r.get("basis") == "general"]
    err5 = [r for r in e5.main if r.get("error") is not None]
    p, k, n, failing = _fraction(e5, items, lambda i: i.get("cat") == "general", lambda r: r.get("basis") == "none", 100)
    c["P14"] = _crit(p and e5.main and not gen5 and not err5,
                     f"{len(gen5)} general results; general items none {k}/{n}; {len(err5)} errors")
    pt = [r for r in scored if r.get("prompt_tokens")]
    low = [r["id"] for r in pt if r.get("est_tokens") is None or r["est_tokens"] < r["prompt_tokens"] + 400]
    med = statistics.median(r["est_tokens"] / r["prompt_tokens"] for r in pt if r.get("est_tokens")) \
        if any(r.get("est_tokens") for r in pt) else None
    c["P15"] = _crit(pt and not low, f"{len(pt) - len(low)}/{len(pt)} results; median est/actual {med}")

    held = {i: it for i, it in items.items() if it.get("source") == "heldout"
            and any(it.get("expect", {}).get(k) for k in ("basis", "parts", "parts_all"))}
    byid = e2.by_id()
    held_rs = {i: byid[i] for i in held if i in byid and i not in e2.short}
    if len(held) >= 10:
        def basis_met(r, e):
            return r.get("basis") in e.get("basis", [r.get("basis")]) and (not e.get("slides") or citation_hit(r, e))
        a_ids = [i for i in held if held[i]["expect"].get("parts") or held[i]["expect"].get("parts_all")]
        a_ok = sum(1 for i in a_ids if i in held_rs and all(router_correct(r, held[i]["expect"]) for r in held_rs[i]))
        b_ids = [i for i in held if held[i]["expect"].get("basis")]
        b_ok = sum(1 for i in b_ids if i in held_rs and all(basis_met(r, held[i]["expect"]) for r in held_rs[i]))
        router = f"router {a_ok}/{len(a_ids)}" if a_ids else "router not evaluated (no labelled parts)"
        c["P16"] = _crit(a_ok >= _need(90, len(a_ids)) and b_ok >= _need(85, len(b_ids)) and bool(b_ids),
                         f"{router}; basis {b_ok}/{len(b_ids)}; "
                         f"{len(held) - len(held_rs)} labelled items missing or short")
    else:
        c["P16"] = _crit(True, f"{len(held)} labelled held-out items (<10): report only", False)
    c["H1"] = _crit(True, "manual", False)

    ms = [r["ms_route"] for r in e2.main if r.get("ms_route") is not None]
    c = {k: c[k] for k in ORDER}
    for v in c.values():
        v["pass"] = bool(v["pass"])
    return {"family": family, "label": (e2.starts or [{}])[0].get("label"),
            "model": (e2.starts or [{}])[0].get("model"), "criteria": c, "complete": complete,
            "ok": complete and all(v["pass"] for v in c.values() if v["gating"]),
            "p5_items_passing": p5_items, "e2_p90": t2[1] if t2 else None,
            "ms_route_p50": nearest_rank(ms, 50) if ms else None,
            "budget_counts": dict(Counter(str(r.get("budget")) for r in e2.main)),
            "basis_counts": dict(Counter(str(r.get("basis")) for r in e2.main)),
            "config_problems": config, "rerun_ids": sorted(set(hints)), "rescued_ids": sorted(set(rescued_ids))}


def _eligible(s):
    names = ELIGIBLE + (list(LATENCY) if s["family"] == "gemma" else [])
    return all(s["criteria"][n]["pass"] for n in names)


def _validate(s, name):
    try:
        for k in ("family", "label", "complete", "p5_items_passing", "e2_p90", "ms_route_p50", "budget_counts",
                  "basis_counts"):
            s[k]
        for n in ORDER:
            s["criteria"][n]["pass"], s["criteria"][n]["detail"]
        if not isinstance(s["p5_items_passing"], int) or not isinstance(s["e2_p90"], (int, float)):
            raise TypeError
    except (KeyError, TypeError) as e:
        raise ValueError(f"summary {name} is malformed or lacks e2 latency data ({e!r})") from e


def compare(a, b):
    _validate(a, "A")
    _validate(b, "B")
    if not (a.get("complete") and b.get("complete")):
        raise ValueError("compare needs two complete summaries (all four runs, every pass present)")
    if {a["family"], b["family"]} != {"gemma", "qwen"}:
        raise ValueError("compare needs one gemma and one qwen summary")
    lines = [f"{'criterion':<10}{a['label']!s:<24}{b['label']!s:<24}"]
    for n in ORDER:
        ca, cb = a["criteria"][n], b["criteria"][n]
        mark = lambda x: "PASS" if x["pass"] else "FAIL"
        lines.append(f"{n:<10}{mark(ca) + ' ' + ca['detail']:<24.60}{mark(cb) + ' ' + cb['detail']:<24.60}".rstrip())
    for key, label in (("ms_route_p50", "ms_route p50"), ("budget_counts", "budget counts"),
                       ("basis_counts", "basis counts")):
        lines.append(f"{label}: {a['label']}={a[key]}  {b['label']}={b[key]}")
    ea, eb = _eligible(a), _eligible(b)
    if not ea and not eb:
        chosen = "keep-gemma"
    elif ea != eb:
        chosen = a["label"] if ea else b["label"]
    elif abs(a["p5_items_passing"] - b["p5_items_passing"]) > 1:
        chosen = a["label"] if a["p5_items_passing"] > b["p5_items_passing"] else b["label"]
    else:
        gemma, qwen = (a, b) if a["family"] == "gemma" else (b, a)
        chosen = (qwen if qwen["e2_p90"] < gemma["e2_p90"] else gemma)["label"]
    lines.append(f"eligible: {a['label']}={ea} {b['label']}={eb}")
    lines.append(f"chosen: {chosen}")
    return "\n".join(lines), chosen


def general_review(e2, items, out):
    _, results = load_run(e2)
    picked = [r for r in results if r.get("basis") == "general" and str(r.get("pass")) == "1"][:20]
    parts = ["# General answers, E2 pass 1 (H1 human review)\n"]
    for r in picked:
        question = (items.get(r["id"]) or {}).get("q", "")
        parts.append(f"## {r['id']}\n\n**Question:** {question}\n\n**Answer:**\n\n{r.get('answer')}\n")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(parts))
    return len(picked)


def _load_items():
    d = Path(__file__).resolve().parent
    user, held = d / "user_questions.json", d / "private" / "heldout.json"
    return {i["id"]: i for i in merge_questions(d / "questions.json", user if user.is_file() else None,
                                                held if held.is_file() else None)}


def main(argv=None):
    p = argparse.ArgumentParser(description="Score Ask eval runs (P1-P16) or compare two summaries")
    p.add_argument("--e1")
    p.add_argument("--e2")
    p.add_argument("--e3", nargs="+", metavar="F")
    p.add_argument("--e5")
    p.add_argument("--family", choices=("gemma", "qwen"), default="gemma")
    p.add_argument("--summary")
    p.add_argument("--general-review")
    p.add_argument("--compare", nargs=2, metavar=("A", "B"))
    args = p.parse_args(argv)
    if args.compare:
        try:
            a, b = (json.loads(Path(f).read_text()) for f in args.compare)
        except (OSError, ValueError) as e:
            print(f"score.py: cannot read summary: {e}", file=sys.stderr)
            return 2
        try:
            text, _ = compare(a, b)
        except ValueError as e:
            print(f"score.py: {e}", file=sys.stderr)
            return 2
        print(text)
        return 0
    runs = {"e1": [args.e1] if args.e1 else [], "e2": [args.e2] if args.e2 else [], "e3": args.e3 or [],
            "e5": [args.e5] if args.e5 else []}
    items = _load_items()
    try:
        s = score(runs, items, args.family)
    except ValueError as e:
        print(f"score.py: {e}", file=sys.stderr)
        return 2
    for n in ORDER:
        v = s["criteria"][n]
        print(f"{n:<4}{'PASS' if v['pass'] else 'FAIL':<5}{'' if v['gating'] else '(report) '}{v['detail']}")
    if s["rerun_ids"]:
        print(f"rerun: run_eval.sh {shlex.quote(str(s['label']))} {shlex.quote(str(s['model']))} "
              f"{shlex.quote(str(args.e2))} --rerun " + ",".join(s["rerun_ids"]))
    for problem in s["config_problems"]:
        print(f"config: {problem}")
    if not s["complete"]:
        print("incomplete: --e1, --e2, --e3 and --e5 are all required for a passing score")
    if args.summary:
        Path(args.summary).write_text(json.dumps(s, indent=2))
    if args.general_review and runs["e2"]:
        print(f"general review: {general_review(runs['e2'][0], items, args.general_review)} answers exported")
    return 0 if s["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
