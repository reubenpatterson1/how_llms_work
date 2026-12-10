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
