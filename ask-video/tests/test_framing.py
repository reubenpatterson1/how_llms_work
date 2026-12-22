import struct

import pytest

from video_service.framing import END, MAX_BOX, MAX_FRAME, Fmp4Splitter, frame


def box(typ, payload=b""):
    return struct.pack(">I", 8 + len(payload)) + typ + payload


def test_frame_roundtrip_and_limits():
    assert END == b"\x00\x00\x00\x00"
    b = b"x" * MAX_FRAME
    out = frame(b)
    assert out[:4] == struct.pack("<I", MAX_FRAME)
    assert out[4:] == b
    assert frame(b"ab") == b"\x02\x00\x00\x00ab"
    with pytest.raises(ValueError):
        frame(b"x" * (MAX_FRAME + 1))
    with pytest.raises(ValueError):
        frame(b"")


def _stream():
    ftyp, moov = box(b"ftyp", b"isom"), box(b"moov", b"m" * 10)
    moof1, mdat1 = box(b"moof", b"a" * 5), box(b"mdat", b"b" * 7)
    moof2, mdat2 = box(b"moof", b"c" * 3), box(b"mdat", b"d" * 9)
    data = ftyp + moov + moof1 + mdat1 + moof2 + mdat2
    return data, [ftyp + moov, moof1 + mdat1, moof2 + mdat2]


def test_splitter_init_then_fragments_any_chunking():
    data, expected = _stream()
    s = Fmp4Splitter()
    assert not s.has_init
    assert s.feed(data) == expected
    assert s.has_init
    s2 = Fmp4Splitter()
    got = []
    for i in range(len(data)):
        got += s2.feed(data[i:i + 1])
    assert got == expected
    assert s2.has_init


def test_splitter_drops_mfra_free_sidx():
    ftyp, moov = box(b"ftyp", b"isom"), box(b"moov", b"mm")
    moof, mdat = box(b"moof", b"a"), box(b"mdat", b"b")
    data = (box(b"styp", b"s") + ftyp + box(b"free", b"f") + moov + box(b"sidx", b"x")
            + box(b"skip", b"k") + moof + mdat + box(b"mfra", b"z"))
    assert Fmp4Splitter().feed(data) == [ftyp + moov, moof + mdat]


def test_splitter_largesize():
    ftyp, moov = box(b"ftyp", b"isom"), box(b"moov", b"mm")
    moof = box(b"moof", b"a")
    payload = b"q" * 6
    mdat = struct.pack(">I", 1) + b"mdat" + struct.pack(">Q", 16 + len(payload)) + payload
    assert Fmp4Splitter().feed(ftyp + moov + moof + mdat) == [ftyp + moov, moof + mdat]


def test_splitter_rejects_bad_order():
    with pytest.raises(ValueError, match="bad fmp4 order"):
        Fmp4Splitter().feed(box(b"moof", b"a"))
    s = Fmp4Splitter()
    with pytest.raises(ValueError, match="bad fmp4 order"):
        s.feed(box(b"ftyp") + box(b"moov") + box(b"mdat", b"x"))
    with pytest.raises(ValueError, match="open-ended box"):
        Fmp4Splitter().feed(struct.pack(">I", 0) + b"mdat")


def test_splitter_rejects_oversize_boxes_before_buffering():
    with pytest.raises(ValueError, match="box too large"):
        Fmp4Splitter().feed(struct.pack(">I", 0xFFFFFFFF) + b"mdat")
    with pytest.raises(ValueError, match="box too large"):
        Fmp4Splitter().feed(struct.pack(">I", 1) + b"mdat" + struct.pack(">Q", 2**62))


def test_splitter_accepts_box_of_exactly_max_box():
    ftyp, moov, moof = box(b"ftyp"), box(b"moov"), box(b"moof")
    mdat = box(b"mdat", b"z" * (MAX_BOX - 8))
    assert len(mdat) == MAX_BOX
    assert Fmp4Splitter().feed(ftyp + moov + moof + mdat) == [ftyp + moov, moof + mdat]


def test_splitter_rejects_second_moof():
    with pytest.raises(ValueError, match="bad fmp4 order"):
        Fmp4Splitter().feed(box(b"ftyp") + box(b"moov") + box(b"moof") + box(b"moof"))
