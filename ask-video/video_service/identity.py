"""Identity registry: verified source images and optional idle loops."""
import hashlib
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)

NAME_RE = re.compile(r"[a-z0-9_-]{1,32}")
IDLE_MAX = 1_048_576
_LINE_RE = re.compile(r"([0-9a-f]{64})  (.+)")


@dataclass(frozen=True)
class Identity:
    name: str
    source: Path
    idle: Optional[Path]


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_sums(p: Path):
    sums = {}
    for line in p.read_text().splitlines():
        if not line.strip():
            continue
        m = _LINE_RE.fullmatch(line.strip())
        if not m:
            return None
        sums[m.group(2)] = m.group(1)
    return sums


def load_identities(root: Path) -> dict:
    out = {}
    root = Path(root)
    if not root.is_dir():
        return out
    for d in sorted(root.iterdir()):
        name = d.name
        if not d.is_dir() or not NAME_RE.fullmatch(name):
            continue
        source, sums_file = d / "source.png", d / "SHA256SUMS"
        if not source.is_file() or not sums_file.is_file():
            continue
        try:
            sums = _parse_sums(sums_file)
        except (UnicodeDecodeError, OSError):
            sums = None
        if sums is None or "source.png" not in sums:
            log.warning("identity %s: checksum mismatch", name)
            continue
        ok = True
        try:
            for fname, digest in sums.items():
                f = d / fname
                if "/" in fname or not f.is_file() or _sha256(f) != digest:
                    ok = False
                    break
        except OSError:
            ok = False
        if not ok:
            log.warning("identity %s: checksum mismatch", name)
            continue
        idle = d / "idle.mp4"
        if "idle.mp4" in sums and idle.stat().st_size <= IDLE_MAX:
            idle_path = idle
        else:
            idle_path = None
            log.warning("identity %s: idle loop missing or invalid", name)
        out[name] = Identity(name, source, idle_path)
    return out
