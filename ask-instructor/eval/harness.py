"""Eval harness for the Ask service. Runs INSIDE the new image: the runner pipes it into `python -` after an
embedded question list. It uses the service's own runtime and pipeline, and calls the model server directly.
Output: one JSON object per line on stdout. Nothing is written to /data. It never imports wsgi.

This file is also piped as text, so it must have no future-import line and no top-level ask_service import.
"""
import argparse
import json
import math
import random
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SEED = 20261216
THREADS = 8
FAULT_REPLIES = {"garbage": "not json", "badpart": '{"parts":["part9"]}'}


def _load(path):
    return json.loads(Path(path).read_text())["questions"]


def merge_questions(base, user, heldout):
    items = []
    for path, source in ((base, "questions"), (user, "user"), (heldout, "heldout")):
        if path is None:
            continue
        for item in _load(path):
            item["source"] = source
            items.append(item)
    return items


def select(items, which):
    if which == "all":
        return [i for i in items if i.get("source") == "questions"]
    if which == "all+extra":
        return list(items)
    own = [i for i in items if i.get("source") == "questions"]
    if which == "fault":
        return [i for i in own if "fault" in i.get("tags", [])]
    if which == "killswitch":
        return [i for i in own if i.get("cat") in ("general", "none") or i.get("baseline")]
    raise ValueError(f"unknown item selection: {which!r}")


def preflight(items, runtime):
    errors = []
    for item in items:
        iid, module, expect = item.get("id"), item.get("module"), item.get("expect", {})
        for s in expect.get("slides", []):
            m, _, sid = s.partition("/")
            if m not in runtime.packs or runtime.packs[m].slide(sid) is None:
                errors.append(f"{iid}: expected slide {s} is not in the loaded packs")
        for key in ("parts", "parts_ok", "parts_all"):
            for p in expect.get(key, []):
                if p not in runtime.packs:
                    errors.append(f"{iid}: expected part {p} ({key}) is not a loaded pack")
        if module in runtime.packs:
            sid = item.get("slide_id")
            if sid is not None and runtime.packs[module].slide(sid) is None:
                errors.append(f"{iid}: slide_id {sid} is not in the {module} pack")
        elif module not in runtime.packless:
            errors.append(f"{iid}: module {module} is neither a pack nor a packless module")
    return errors


def make_recorder(url, model, fault, session=None):
    import requests
    from ask_service.gemma import GemmaClient, GemmaError, GemmaTimeout

    class Recorder(GemmaClient):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.calls = []

        def _record(self, kind, start, status, prompt_tokens, raw):
            self.calls.append({"kind": kind, "s": round(time.monotonic() - start, 3), "status": status,
                               "prompt_tokens": prompt_tokens, "raw": raw})

        def chat(self, body, timeout=None):
            kind = body["response_format"]["json_schema"]["name"]
            start = time.monotonic()
            if fault in FAULT_REPLIES and kind == "route_parts":
                reply = FAULT_REPLIES[fault]
                self._record(kind, start, None, None, reply)
                return reply
            try:
                resp = self.session.post(f"{self.base_url}/chat/completions", json=body,
                                         timeout=timeout if timeout is not None else self.timeout)
            except requests.Timeout as e:
                self._record(kind, start, None, None, None)
                raise GemmaTimeout(f"request timed out: {e!r}") from e
            except requests.RequestException as e:
                self._record(kind, start, None, None, None)
                raise GemmaError(f"request failed: {e!r}") from e
            if resp.status_code != 200:
                self._record(kind, start, resp.status_code, None, None)
                raise GemmaError(f"model server returned {resp.status_code}", status=resp.status_code)
            try:
                data = resp.json()
                content = data["choices"][0]["message"]["content"]
            except (ValueError, KeyError, IndexError, TypeError) as e:
                self._record(kind, start, 200, None, None)
                raise GemmaError("bad response shape") from e
            usage = data.get("usage") if isinstance(data, dict) else None
            tokens = usage.get("prompt_tokens") if isinstance(usage, dict) else None
            self._record(kind, start, 200, tokens, content if isinstance(content, str) else None)
            if not isinstance(content, str):
                raise GemmaError("bad response shape")
            return content

    return Recorder(url, model, session=session)


def run_one(runtime, recorder, item, pass_label):
    from ask_service.pipeline import answer_question

    module = item["module"]
    record = {"event": "result", "id": item["id"], "source": item.get("source"), "cat": item.get("cat"),
              "module": module, "home": runtime.home(module), "pass": pass_label}
    fields = ("wall_s", "ms_route", "ms_pick", "ms_answer", "retried", "error", "basis", "answer", "citations",
              "leaked", "route_status", "route_parts", "parts_used", "budget", "shrinks", "est_tokens",
              "prompt_tokens", "raw_calls")
    recorder.calls.clear()
    slide = runtime.packs[module].slide(item.get("slide_id")) if module in runtime.packs else None
    start = time.monotonic()
    try:
        r = answer_question(recorder, runtime, module, slide, 1, item.get("history", []), item.get("q", ""))
    except Exception as e:
        record.update({f: None for f in fields})
        record["error"] = f"exception:{type(e).__name__}"
        return record
    wall = round(time.monotonic() - start, 3)
    c = r.checked
    calls = [dict(call) for call in recorder.calls]
    prompt_tokens = None
    for call in calls:
        if call["kind"] == "grounded_answer" and call["status"] == 200:
            prompt_tokens = call["prompt_tokens"]
    from ask_service.checks import _norm
    canaries = [n for n in (_norm(x) for x in runtime.canaries) if n]
    for call in calls:
        if call["raw"] is not None and (any(n in _norm(call["raw"]) for n in canaries)
                                        or (c is not None and c.leaked)):
            call["raw"] = None
    record.update({
        "wall_s": wall, "ms_route": r.ms_route, "ms_pick": r.ms_pick, "ms_answer": r.ms_answer,
        "retried": r.retried, "error": r.error,
        "basis": c.basis if c else None, "answer": c.answer if c else None,
        "citations": list(c.citations) if c else None, "leaked": c.leaked if c else None,
        "route_status": r.route_status, "route_parts": list(r.route_parts), "parts_used": list(r.parts_used),
        "budget": r.budget, "shrinks": r.shrinks, "est_tokens": r.est_tokens, "prompt_tokens": prompt_tokens,
        "raw_calls": calls})
    return record


def run(runtime, items, mode, passes, new_recorder, write, rerun=None):
    lock = threading.Lock()

    def emit(record):
        with lock:
            write(record)

    if rerun:
        by_id = {i["id"]: i for i in items}
        unknown = [i for i in rerun if i not in by_id]
        if unknown:
            raise ValueError(f"unknown rerun ids: {unknown}")
        rec = new_recorder()
        for iid in rerun:
            for n in (1, 2, 3):
                emit(run_one(runtime, rec, by_id[iid], f"rerun-{n}"))
        return
    if mode == "concurrent":
        order = list(items)
        random.Random(SEED).shuffle(order)
        local = threading.local()

        def work(item):
            if not hasattr(local, "rec"):
                local.rec = new_recorder()
            emit(run_one(runtime, local.rec, item, 1))

        with ThreadPoolExecutor(THREADS) as pool:
            list(pool.map(work, order))
        return
    rec = new_recorder()
    for module in runtime.packs:
        first = next((i for i in items if i["module"] == module), None)
        if first is not None:
            run_one(runtime, rec, first, "warmup")
    for p in range(1, passes + 1):
        for item in items:
            emit(run_one(runtime, rec, item, p))


def tokenize_report(runtime, post, base_url, model):
    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        root = root[:-3]
    url = f"{root}/tokenize"

    def count(text):
        return post(url, {"model": model, "prompt": text})["count"]

    index_tokens = count(runtime.index)
    tokens, cpt = {}, {}
    for key, text in runtime.systems.items():
        tokens[key] = count(text)
        cpt[key] = len(text) / tokens[key]
    low = min(cpt.values())
    mods = list(runtime.packs)
    pairs = [(a, b) for a in mods for b in mods if a != b]
    hot = index_tokens + sum(tokens[(True, (m,))] for m in mods)
    worst = (hot + sum(tokens[(True, p)] - tokens[(True, (p[0],))] for p in pairs)
             + sum(tokens[(False, (a,))] for a in mods) + sum(tokens[(False, p)] for p in pairs))
    return {"chars_per_token": {f"{k[0]}:{'+'.join(k[1])}": round(v, 3) for k, v in cpt.items()},
            "min_chars_per_token": round(low, 3), "recommended_cpt": math.floor(low * 0.9 * 10) / 10,
            "index_tokens": index_tokens, "hot_set": hot, "worst_case": worst}


def emit_program(eval_dir):
    eval_dir = Path(eval_dir)
    user, held = eval_dir / "user_questions.json", eval_dir / "private" / "heldout.json"
    items = merge_questions(eval_dir / "questions.json", user if user.is_file() else None,
                            held if held.is_file() else None)
    return ("import json\nEMBEDDED_QUESTIONS = json.loads(" + repr(json.dumps(items)) + ")\n"
            + Path(__file__).read_text())


def _items():
    if "EMBEDDED_QUESTIONS" in globals():
        return globals()["EMBEDDED_QUESTIONS"]
    d = Path(__file__).resolve().parent
    user, held = d / "user_questions.json", d / "private" / "heldout.json"
    return merge_questions(d / "questions.json", user if user.is_file() else None, held if held.is_file() else None)


def _parser():
    p = argparse.ArgumentParser(description="Ask eval harness (runs inside the image; see run_eval.sh)")
    p.add_argument("--label")
    p.add_argument("--model")
    p.add_argument("--mode", choices=("sequential", "concurrent"), default="sequential")
    p.add_argument("--passes", type=int)
    p.add_argument("--fault", choices=("garbage", "badpart", "timeout"))
    p.add_argument("--items", default="all", choices=("all", "all+extra", "fault", "killswitch"))
    p.add_argument("--rerun")
    p.add_argument("--tokenize", action="store_true")
    p.add_argument("--emit-program", action="store_true")
    return p


def main(argv):
    parser = _parser()
    args = parser.parse_args(argv)
    if args.emit_program:
        sys.stdout.write(emit_program(Path(__file__).resolve().parent))
        return 0
    if not args.label or not args.model:
        parser.error("--label and --model are required")
    from dataclasses import replace

    import requests
    from ask_service.config import from_env
    from ask_service.runtime import load_runtime

    settings = replace(from_env(), gemma_model=args.model)
    if args.fault == "timeout":
        settings = replace(settings, router_timeout=0.001)
    runtime = load_runtime(settings)
    if args.tokenize:
        def post(url, payload):
            resp = requests.post(url, json=payload, timeout=120)
            resp.raise_for_status()
            return resp.json()

        print(json.dumps(tokenize_report(runtime, post, settings.gemma_url, args.model)), flush=True)
        return 0
    items = select(_items(), args.items)
    errors = preflight(items, runtime)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    rerun = [i for i in args.rerun.split(",") if i] if args.rerun else None
    if rerun and any(i not in {x["id"] for x in items} for i in rerun):
        print("unknown rerun id(s): " + ", ".join(i for i in rerun if i not in {x["id"] for x in items}), file=sys.stderr)
        return 1
    if rerun:
        mode, passes = "rerun", 3
    else:
        mode = args.mode
        one_pass = mode != "sequential" or args.fault is not None or args.items == "killswitch"
        passes = args.passes if args.passes is not None else (1 if one_pass else 2)

    def write(record):
        print(json.dumps(record, ensure_ascii=False), flush=True)

    write({"event": "start", "label": args.label, "model": args.model, "mode": mode, "passes": passes,
           "rerun": bool(rerun), "fault": args.fault, "items": args.items, "general": settings.general,
           "context_tokens": settings.context_tokens, "chars_per_token": settings.chars_per_token,
           "packs": sorted(runtime.packs), "packless": {m: p.fallback for m, p in runtime.packless.items()},
           "index_chars": len(runtime.index), "n_items": len(items)})
    run(runtime, items, args.mode, passes, lambda: make_recorder(settings.gemma_url, args.model, args.fault),
        write, rerun=rerun)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
