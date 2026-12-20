import hashlib
import logging

from video_service.identity import IDLE_MAX, load_identities


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _make(root, name, idle=None, list_idle=True, src=b"not-a-real-image"):
    d = root / name
    d.mkdir()
    (d / "source.png").write_bytes(src)
    lines = [f"{_sha(src)}  source.png"]
    if idle is not None:
        (d / "idle.mp4").write_bytes(idle)
        if list_idle:
            lines.append(f"{_sha(idle)}  idle.mp4")
    (d / "SHA256SUMS").write_text("\n".join(lines) + "\n")
    return d


def test_loads_valid_identity(tmp_path):
    _make(tmp_path, "reuben", idle=b"not-a-real-video")
    ids = load_identities(tmp_path)
    assert set(ids) == {"reuben"}
    i = ids["reuben"]
    assert i.name == "reuben"
    assert i.source == tmp_path / "reuben" / "source.png"
    assert i.idle == tmp_path / "reuben" / "idle.mp4"


def test_checksum_mismatch_skips_and_logs_name_only(tmp_path, caplog):
    d = _make(tmp_path, "reuben")
    (d / "source.png").write_bytes(b"tampered")
    with caplog.at_level(logging.WARNING):
        assert load_identities(tmp_path) == {}
    assert "reuben" in caplog.text
    assert "checksum mismatch" in caplog.text
    assert str(tmp_path) not in caplog.text


def test_idle_optional_and_capped(tmp_path, caplog):
    _make(tmp_path, "a", idle=b"vid", list_idle=False)
    _make(tmp_path, "b", idle=b"v" * (IDLE_MAX + 1))
    _make(tmp_path, "c", idle=b"v" * IDLE_MAX)
    with caplog.at_level(logging.WARNING):
        ids = load_identities(tmp_path)
    assert ids["a"].idle is None
    assert ids["b"].idle is None
    assert ids["c"].idle is not None
    assert "idle loop missing or invalid" in caplog.text


def test_bad_names_ignored(tmp_path):
    _make(tmp_path, "Reuben")
    _make(tmp_path, "a b")
    _make(tmp_path, "a" * 33)
    _make(tmp_path, "ok_name-1")
    assert set(load_identities(tmp_path)) == {"ok_name-1"}


def test_non_utf8_sha256sums_skipped_name_only(tmp_path, caplog):
    d = _make(tmp_path, "reuben")
    (d / "SHA256SUMS").write_bytes(b"\xff\xfe\x80 not utf8")
    with caplog.at_level(logging.WARNING):
        assert load_identities(tmp_path) == {}
    assert "reuben" in caplog.text
    assert str(tmp_path) not in caplog.text
