"""Length-prefixed framing and a streaming fMP4 splitter."""
import struct

MAX_FRAME = 2 * 1024 * 1024
END = b"\x00\x00\x00\x00"
MAX_BOX = 16 * 1024 * 1024

_DROP = {b"styp", b"sidx", b"free", b"skip", b"mfra"}


def frame(b: bytes) -> bytes:
    if not b or len(b) > MAX_FRAME:
        raise ValueError("bad frame size")
    return struct.pack("<I", len(b)) + b


class Fmp4Splitter:
    """Splits an fMP4 byte stream into an init segment and moof+mdat fragments."""

    def __init__(self):
        self._buf = bytearray()
        self._init = bytearray()
        self._has_init = False
        self._moof = None

    @property
    def has_init(self) -> bool:
        return self._has_init

    def feed(self, data: bytes) -> list:
        self._buf += data
        out = []
        while True:
            if len(self._buf) < 8:
                break
            size = struct.unpack(">I", self._buf[:4])[0]
            typ = bytes(self._buf[4:8])
            if size == 0:
                raise ValueError("open-ended box")
            if size == 1:
                if len(self._buf) < 16:
                    break
                size = struct.unpack(">Q", self._buf[8:16])[0]
                if size < 16:
                    raise ValueError("bad box size")
            elif size < 8:
                raise ValueError("bad box size")
            if size > MAX_BOX:
                raise ValueError("box too large")
            if len(self._buf) < size:
                break
            box = bytes(self._buf[:size])
            del self._buf[:size]
            self._handle(typ, box, out)
        return out

    def _handle(self, typ, box, out):
        if typ in _DROP:
            return
        if typ in (b"ftyp", b"moov") and not self._has_init:
            self._init += box
            if typ == b"moov":
                self._has_init = True
                out.append(bytes(self._init))
            return
        if typ == b"moof":
            if not self._has_init or self._moof is not None:
                raise ValueError("bad fmp4 order")
            self._moof = box
            return
        if typ == b"mdat":
            if self._moof is None:
                raise ValueError("bad fmp4 order")
            out.append(self._moof + box)
            self._moof = None
            return
