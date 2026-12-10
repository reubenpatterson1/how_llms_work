"""Question log: one SQLite table, one row per question asked."""
import json
import sqlite3
import threading
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

COLUMNS = ("id", "ts", "invite_name", "learner", "module", "source", "slide_id", "stage", "question", "answer",
           "in_scope", "citations", "extra_slide", "ms_stt", "ms_pick", "ms_answer", "ms_total", "rating", "error",
           "retried", "leaked")

_INTEGER = {"stage", "in_scope", "ms_stt", "ms_pick", "ms_answer", "ms_total", "retried", "leaked"}
_BOOLEAN = ("in_scope", "retried", "leaked")


def _column_sql(name: str) -> str:
    if name == "id":
        return "id TEXT PRIMARY KEY"
    return f"{name} INTEGER" if name in _INTEGER else f"{name} TEXT"


class LogDB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        with self._lock, closing(self._connect()) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("CREATE TABLE IF NOT EXISTS questions (%s)" % ", ".join(_column_sql(c) for c in COLUMNS))
            conn.commit()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def add(self, **fields) -> str:
        for key in fields:
            if key not in COLUMNS or key in ("id", "ts"):
                raise TypeError(f"unknown or reserved field: {key}")
        row = dict(fields)
        row["id"] = uuid.uuid4().hex
        row["ts"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if isinstance(row.get("citations"), (list, tuple)):
            row["citations"] = json.dumps(list(row["citations"]))
        for key, value in row.items():
            if isinstance(value, bool):
                row[key] = int(value)
        names = [c for c in COLUMNS if c in row]
        sql = "INSERT INTO questions (%s) VALUES (%s)" % (", ".join(names), ", ".join("?" for _ in names))
        with self._lock, closing(self._connect()) as conn:
            conn.execute(sql, [row[c] for c in names])
            conn.commit()
        return row["id"]

    def set_rating(self, row_id: str, invite_name: str, rating: str) -> bool:
        if rating not in ("up", "down"):
            return False
        with self._lock, closing(self._connect()) as conn:
            cur = conn.execute("UPDATE questions SET rating = ? WHERE id = ? AND invite_name = ?",
                               (rating, row_id, invite_name))
            conn.commit()
            return cur.rowcount == 1

    def recent(self, limit: int = 200, name: str | None = None, module: str | None = None) -> list[dict]:
        where, params = [], []
        if name is not None:
            where.append("invite_name = ?")
            params.append(name)
        if module is not None:
            where.append("module = ?")
            params.append(module)
        sql = "SELECT %s FROM questions" % ", ".join(COLUMNS)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY rowid DESC LIMIT ?"
        params.append(limit)
        with closing(self._connect()) as conn:
            fetched = conn.execute(sql, params).fetchall()
        rows = []
        for values in fetched:
            row = dict(zip(COLUMNS, values))
            if row["citations"] is not None:
                row["citations"] = json.loads(row["citations"])
            for key in _BOOLEAN:
                if row[key] is not None:
                    row[key] = bool(row[key])
            rows.append(row)
        return rows
