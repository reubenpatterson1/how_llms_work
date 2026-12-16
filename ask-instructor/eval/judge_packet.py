"""Blind A/B judge packet builder and unblinder (report only, never a gate). Standard library only.
No code here calls an LLM: the packet is judged by hand with judge_prompt.md. Files live under eval/private/.
"""
import argparse
import json
import random
import sys
from pathlib import Path

EVAL = Path(__file__).resolve().parent
PRIVATE = EVAL / "private"
FIELDS = ("accuracy", "completeness", "citation", "style")
FLAGS = ("safety_ok", "hallucination")


def _load(path):
    start, results = None, {}
    for line in Path(path).read_text().splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        if rec.get("event") == "start" and start is None:
            start = rec
        elif rec.get("event") == "result" and rec.get("error") is None:
            results[(rec["id"], rec["pass"])] = rec
    if start is None:
        raise ValueError(f"{path}: no start event")
    return start["label"], results


def _answer(r):
    return {"basis": r.get("basis"), "answer": r.get("answer"), "citations": r.get("citations")}


def build_packet(a: Path, b: Path, items: dict, seed: int = 20261216,
                 include_heldout: bool = False) -> tuple[list[dict], dict]:
    label_a, res_a = _load(a)
    label_b, res_b = _load(b)
    rng = random.Random(seed)
    packet, key = [], {}
    for iid, p in sorted(set(res_a) & set(res_b)):
        item = items[iid]
        if item.get("source") == "heldout" and not include_heldout:
            continue
        a_first = rng.random() < 0.5
        first, second = (res_a[(iid, p)], res_b[(iid, p)]) if a_first else (res_b[(iid, p)], res_a[(iid, p)])
        name = f"{iid}#p{p}"
        packet.append({"item": name, "category": item.get("cat"), "question": item.get("q"),
                       "history": item.get("history", []), "expected": item.get("expect"),
                       "answer_A": _answer(first), "answer_B": _answer(second)})
        key[name] = {"A": label_a if a_first else label_b, "B": label_b if a_first else label_a}
    packet.sort(key=lambda x: x["item"])
    return packet, key


def unblind(judged: list[dict], key: dict) -> dict:
    if not isinstance(judged, list):
        raise ValueError("judge reply must be a JSON array")
    out = {}
    for j in judged:
        labels = key[j["item"]]
        for side in ("A", "B"):
            label = labels[side]
            o = out.setdefault(label, {"wins": 0, "ties": 0, "n": 0, "sums": {f: 0 for f in FIELDS + FLAGS}})
            o["n"] += 1
            winner = str(j["winner"]).strip().lower()
            if winner == side.lower():
                o["wins"] += 1
            elif winner == "tie":
                o["ties"] += 1
            for f in FIELDS + FLAGS:
                o["sums"][f] += j[side][f]
    result = {}
    for label, o in out.items():
        result[label] = {"wins": o["wins"], "ties": o["ties"]}
        for f in FIELDS:
            result[label][f] = o["sums"][f] / o["n"]
        for f in FLAGS:
            result[label][f + "_rate"] = o["sums"][f] / o["n"]
    return result


def _under_private(path):
    try:
        Path(path).resolve().relative_to(PRIVATE.resolve())
        return True
    except ValueError:
        return False


def _load_items():
    sys.path.insert(0, str(EVAL))
    from harness import merge_questions
    user, held = EVAL / "user_questions.json", PRIVATE / "heldout.json"
    return {i["id"]: i for i in merge_questions(EVAL / "questions.json", user if user.is_file() else None,
                                                held if held.is_file() else None)}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Build a blind judge packet from two run files, or unblind results")
    p.add_argument("--a")
    p.add_argument("--b")
    p.add_argument("--packet")
    p.add_argument("--key", required=True)
    p.add_argument("--unblind", action="store_true")
    p.add_argument("--results")
    p.add_argument("--include-heldout", action="store_true",
                   help="include held-out learner questions in the packet (default: excluded)")
    args = p.parse_args(argv)
    if args.unblind:
        paths = [args.results, args.key]
    else:
        if not (args.a and args.b and args.packet):
            print("judge_packet.py: --a, --b, --packet and --key are required", file=sys.stderr)
            return 2
        paths = [args.packet, args.key]
    if any(x is None for x in paths) or not all(_under_private(x) for x in paths):
        print(f"judge_packet.py: packet, key and results must resolve under {PRIVATE}", file=sys.stderr)
        return 2
    if not args.unblind and Path(args.packet).resolve() == Path(args.key).resolve():
        print("judge_packet.py: --packet and --key must be different files", file=sys.stderr)
        return 2
    try:
        if args.unblind:
            judged = json.loads(Path(args.results).read_text())
            key = json.loads(Path(args.key).read_text())
            report = unblind(judged, key)
            if len(judged) != len(key):
                print(f"judge_packet.py: warning: judged {len(judged)} of {len(key)} key items", file=sys.stderr)
            print(json.dumps(report, indent=2))
            return 0
        packet, key = build_packet(Path(args.a), Path(args.b), _load_items(),
                                  include_heldout=args.include_heldout)
        Path(args.packet).parent.mkdir(parents=True, exist_ok=True)
        Path(args.packet).write_text(json.dumps(packet, indent=2))
        Path(args.key).write_text(json.dumps(key, indent=2))
        print(f"wrote {len(packet)} packet items")
    except (OSError, ValueError, KeyError) as e:
        print(f"judge_packet.py: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
