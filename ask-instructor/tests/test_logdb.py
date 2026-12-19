import sqlite3
import threading
from contextlib import closing

import pytest

from ask_service.logdb import COLUMNS, LogDB


def test_add_and_recent(tmp_path):
    db = LogDB(tmp_path / "log.sqlite3")
    a = db.add(invite_name="Ana", learner="u_1", module="part4", source="typed", slide_id="s5", stage=2,
               question="Why?", answer="Because.", in_scope=True, citations=["s5"], extra_slide="s0a:1",
               ms_pick=10, ms_answer=20, ms_total=31, retried=False, leaked=False)
    b = db.add(invite_name="Bo", module="part4", source="spoken", error="no_speech")
    rows = db.recent()
    assert [r["id"] for r in rows] == [b, a]
    assert set(rows[0]) == set(COLUMNS)
    assert rows[1]["citations"] == ["s5"]
    assert rows[1]["in_scope"] is True
    assert rows[0]["question"] is None
    assert rows[0]["ts"].endswith("Z")
    assert [r["id"] for r in db.recent(name="Ana")] == [a]
    assert db.recent(module="part1") == []
    assert len(db.recent(limit=1)) == 1


def test_rating(tmp_path):
    db = LogDB(tmp_path / "l.db")
    a = db.add(invite_name="Ana", module="part4")
    assert db.set_rating(a, "Bo", "up") is False
    assert db.set_rating(a, "Ana", "sideways") is False
    assert db.set_rating("nope", "Ana", "up") is False
    assert db.set_rating(a, "Ana", "down") is True
    assert db.recent()[0]["rating"] == "down"


def test_unknown_field(tmp_path):
    for bad in [{"audio": b"x"}, {"id": "x"}, {"ts": "x"}]:
        with pytest.raises(TypeError):
            LogDB(tmp_path / "l.db").add(**bad)


def test_reopen_keeps_rows(tmp_path):
    p = tmp_path / "l.db"
    LogDB(p).add(invite_name="Ana", module="part4")
    assert len(LogDB(p).recent()) == 1


OLD = ("id", "ts", "invite_name", "learner", "module", "source", "slide_id", "stage", "question", "answer", "in_scope",
       "citations", "extra_slide", "ms_stt", "ms_pick", "ms_answer", "ms_total", "rating", "error", "retried", "leaked")


def test_column_order_is_append_only():
    assert COLUMNS[:21] == OLD and COLUMNS[21:28] == ("basis", "route_status", "route_parts", "parts_used", "budget", "shrinks", "ms_route")


def test_new_columns_roundtrip(tmp_path):
    db = LogDB(tmp_path / "l.db")
    db.add(invite_name="Ana", module="part4", basis="general", route_status="ok", route_parts=["part1", "part3"],
           parts_used=("part3", "part1"), budget="no_pick", shrinks=1, ms_route=212)
    r = db.recent()[0]
    assert (r["basis"], r["route_parts"], r["parts_used"], r["budget"], r["shrinks"], r["ms_route"]) == (
        "general", ["part1", "part3"], ["part3", "part1"], "no_pick", 1, 212)


def _old_file(p):
    with closing(sqlite3.connect(p)) as c:
        c.execute("PRAGMA journal_mode=WAL")  # the old image ran in WAL mode
        c.execute("CREATE TABLE questions (id TEXT PRIMARY KEY, %s)" % ", ".join(f"{n} TEXT" for n in OLD[1:]))
        c.execute("INSERT INTO questions (id, invite_name, module) VALUES ('x', 'Ana', 'part4')"); c.commit()


def test_migrates_21_column_file(tmp_path):
    p = tmp_path / "l.db"; _old_file(p)
    LogDB(p); db = LogDB(p)   # second open is a no-op
    with closing(sqlite3.connect(p)) as c:
        assert [r[1] for r in c.execute("PRAGMA table_info(questions)")] == list(COLUMNS)
    row = db.recent()[0]
    assert row["invite_name"] == "Ana" and row["basis"] is None and row["route_parts"] is None
    db.add(invite_name="Bo", module="part1", shrinks=0)


def test_old_reader_on_migrated_file(tmp_path):
    p = tmp_path / "l.db"; _old_file(p); LogDB(p)
    with closing(sqlite3.connect(p)) as c:
        c.execute("INSERT INTO questions (%s) VALUES (%s)" % (", ".join(OLD), ", ".join("?" for _ in OLD)), ["y"] + [None] * 20)
        assert len(c.execute("SELECT %s FROM questions" % ", ".join(OLD)).fetchall()) == 2


def test_concurrent_migration_of_old_file(tmp_path):
    for attempt in range(20):
        p = tmp_path / f"l{attempt}.db"; _old_file(p)
        barrier, errors = threading.Barrier(6), []

        def open_db():
            try:
                barrier.wait()
                LogDB(p)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=open_db) for _ in range(6)]
        for t in threads: t.start()
        for t in threads: t.join()
        assert errors == []
        with closing(sqlite3.connect(p)) as c:
            assert [r[1] for r in c.execute("PRAGMA table_info(questions)")] == list(COLUMNS)


PHASE1 = COLUMNS[:28]
VOICE = ("spoken", "voice_status", "voice_retried", "voice_shortened", "ms_rewrite", "ms_first_chunk", "voice_played")

def test_voice_columns_appended():
    assert COLUMNS[28:35] == VOICE and PHASE1[-1] == "ms_route"

def test_voice_migration_idempotent(tmp_path):
    p = tmp_path / "l.db"
    with closing(sqlite3.connect(p)) as c:
        c.execute("CREATE TABLE questions (id TEXT PRIMARY KEY, %s)" % ", ".join(f"{n} TEXT" for n in PHASE1[1:]))
        c.execute("INSERT INTO questions (id, invite_name) VALUES ('x', 'Ana')"); c.commit()
    LogDB(p); db = LogDB(p)
    with closing(sqlite3.connect(p)) as c:
        assert [r[1] for r in c.execute("PRAGMA table_info(questions)")] == list(COLUMNS)
    r = db.recent()[0]; assert (r["invite_name"], r["spoken"], r["voice_played"]) == ("Ana", None, None)

def test_update_voice(tmp_path):
    db = LogDB(tmp_path / "l.db"); a = db.add(invite_name="Ana", module="part4", voice_status=None)
    assert db.update_voice(a, spoken="Hi there.", voice_status="ok", voice_retried=True, voice_shortened=False, ms_rewrite=900, ms_first_chunk=2100) is True
    assert db.update_voice(a, voice_played=1) is True
    r = db.recent()[0]
    assert (r["spoken"], r["voice_status"], r["voice_retried"], r["voice_shortened"], r["ms_rewrite"], r["ms_first_chunk"], r["voice_played"]) == (
        "Hi there.", "ok", True, False, 900, 2100, 1)
    assert db.update_voice(a, voice_played=2) is True and db.recent()[0]["voice_played"] == 2
    assert db.update_voice("nope", voice_status="ok") is False
    b = db.add(invite_name="Bo", module="part4", voice_status="off_setting"); assert db.recent()[0]["voice_status"] == "off_setting"

@pytest.mark.parametrize("bad", [{"answer": "x"}, {"rating": "up"}, {"id": "x"}, {}])
def test_update_voice_rejects_other_columns(tmp_path, bad):
    db = LogDB(tmp_path / "l.db"); a = db.add(invite_name="Ana", module="part4")
    with pytest.raises(TypeError): db.update_voice(a, **bad)


VIDEO = ("video_status", "ms_first_frame", "video_chunks", "video_fallback", "video_played")
VIDEO_TYPES = {"video_status": "TEXT", "ms_first_frame": "INTEGER", "video_chunks": "INTEGER",
               "video_fallback": "TEXT", "video_played": "INTEGER"}

def _types(p):
    with closing(sqlite3.connect(p)) as c:
        return {r[1]: r[2] for r in c.execute("PRAGMA table_info(questions)")}

def test_video_columns_appended():
    from ask_service.logdb import VIDEO_COLUMNS
    assert VIDEO_COLUMNS == VIDEO and COLUMNS[35:] == VIDEO and COLUMNS[28:35] == VOICE and len(COLUMNS) == 40

def test_video_column_types_fresh_file(tmp_path):
    p = tmp_path / "l.db"; LogDB(p)
    assert {k: v for k, v in _types(p).items() if k in VIDEO} == VIDEO_TYPES

def test_video_migration_idempotent(tmp_path):
    p = tmp_path / "l.db"
    with closing(sqlite3.connect(p)) as c:
        c.execute("CREATE TABLE questions (id TEXT PRIMARY KEY, %s)" % ", ".join(f"{n} TEXT" for n in COLUMNS[1:35]))
        c.execute("INSERT INTO questions (id, invite_name, voice_status) VALUES ('x', 'Ana', 'ok')"); c.commit()
    LogDB(p); db = LogDB(p)
    with closing(sqlite3.connect(p)) as c:
        assert [r[1] for r in c.execute("PRAGMA table_info(questions)")] == list(COLUMNS)
    assert {k: v for k, v in _types(p).items() if k in VIDEO} == VIDEO_TYPES
    r = db.recent()[0]
    assert (r["invite_name"], r["voice_status"]) == ("Ana", "ok") and all(r[c] is None for c in VIDEO)

def test_update_video(tmp_path):
    db = LogDB(tmp_path / "l.db"); a = db.add(invite_name="Ana", module="part4")
    assert db.update_video(a, video_status="ok", ms_first_frame=4310, video_chunks=12) is True
    assert db.update_video(a, video_played=2) is True
    assert db.update_video(a, video_fallback="media_error") is True
    r = db.recent()[0]
    assert tuple(r[c] for c in VIDEO) == ("ok", 4310, 12, "media_error", 2) and type(r["video_played"]) is int
    assert db.update_video(a, ms_first_frame=0) is True and db.recent()[0]["ms_first_frame"] == 0
    assert db.update_video("nope", video_status="ok") is False
    db.add(invite_name="Bo", module="part4", video_status="off_setting")
    assert db.recent()[0]["video_status"] == "off_setting"

@pytest.mark.parametrize("bad", [{"voice_status": "ok"}, {"answer": "x"}, {"rating": "up"}, {"id": "x"}, {"ts": "x"}, {},
                                 {"video_status": "ok", "spoken": "x"}])
def test_update_video_rejects_other_columns(tmp_path, bad):
    db = LogDB(tmp_path / "l.db"); a = db.add(invite_name="Ana", module="part4")
    with pytest.raises(TypeError): db.update_video(a, **bad)
    assert db.recent()[0]["video_status"] is None

@pytest.mark.parametrize("bad", [{"video_status": "ok"}, {"video_played": 1}])
def test_update_voice_rejects_video_columns(tmp_path, bad):
    db = LogDB(tmp_path / "l.db"); a = db.add(invite_name="Ana", module="part4")
    with pytest.raises(TypeError): db.update_voice(a, **bad)
