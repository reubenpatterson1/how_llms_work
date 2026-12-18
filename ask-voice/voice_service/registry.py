import re
from dataclasses import dataclass, field
from pathlib import Path

STYLES = {
    "teacher_warm": "Speak warmly and expressively, like a friendly teacher in conversation, at a relaxed, unhurried pace with clear pauses between sentences and natural rises and falls in pitch.",
}

NAME_RE = re.compile(r"[a-z0-9_-]{1,32}")


@dataclass(frozen=True)
class Voice:
    name: str
    ref_wav: Path
    ref_text: str = field(repr=False)


def load_voices(voice_dir: Path) -> dict[str, Voice]:
    voices: dict[str, Voice] = {}
    for d in sorted(Path(voice_dir).iterdir()):
        if not d.is_dir() or not NAME_RE.fullmatch(d.name):
            continue
        wav, txt = d / "ref.wav", d / "ref.txt"
        if not wav.is_file() or not txt.is_file():
            continue
        text = txt.read_text(encoding="utf-8").strip()
        if not text:
            continue
        voices[d.name] = Voice(d.name, wav, text)
    return voices
