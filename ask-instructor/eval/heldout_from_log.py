"""Extract held-out learner questions from an Ask log database into eval/private/. Standard library only.
Run it only against a copy of the log you are allowed to read; the output is never committed.
"""
import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

EVAL = Path(__file__).resolve().parent
PRIVATE = EVAL / "private"
sys.path.insert(0, str(EVAL))
from harness import merge_questions  # noqa: E402

SQL = ("SELECT question, slide_id FROM questions WHERE module='part4' AND in_scope=0 AND error IS NULL "
       "AND question IS NOT NULL ORDER BY ts DESC, rowid DESC")


def _norm(q):
    return " ".join(q.lower().split())


def extract(db: Path, questions: Path, limit: int = 50) -> list[dict]:
    known = {_norm(i["q"]) for i in merge_questions(questions, None, None) if isinstance(i.get("q"), str)}
    with closing(sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        rows = conn.execute(SQL).fetchall()
    seen, items = set(), []
    for q, slide_id in rows:
        n = _norm(q)
        if n in seen or n in known:
            continue
        seen.add(n)
        items.append({"id": f"h-{len(items) + 1:02d}", "cat": "heldout", "module": "part4", "q": q,
                      "slide_id": slide_id, "expect": {}})
        if len(items) >= limit:
            break
    return items


def _under_private(path):
    try:
        Path(path).resolve().relative_to(PRIVATE.resolve())
        return True
    except ValueError:
        return False


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Extract held-out questions from a log database into eval/private/")
    p.add_argument("--db", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--questions", default=str(EVAL / "questions.json"))
    args = p.parse_args(argv)
    if not _under_private(args.out):
        print(f"heldout_from_log.py: --out must resolve under {PRIVATE}", file=sys.stderr)
        return 2
    try:
        items = extract(Path(args.db), Path(args.questions))
    except (OSError, ValueError, sqlite3.Error) as e:
        print(f"heldout_from_log.py: {e}", file=sys.stderr)
        return 2
    out = Path(args.out)
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"questions": items}, indent=2))
    except OSError as e:
        print(f"heldout_from_log.py: cannot write --out: {e}", file=sys.stderr)
        return 2
    print(f"wrote {len(items)} items")
    return 0


if __name__ == "__main__":
    sys.exit(main())
