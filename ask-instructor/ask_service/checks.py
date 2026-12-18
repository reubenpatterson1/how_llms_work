"""Check and clean what the model sends back."""
import json
import re
from dataclasses import dataclass
from typing import Sequence

from .packs import PartBlock, Slide, Stage
from .textnorm import LEAD_IN, _DASHES, _LEAD_IN_RE, _norm

MAX_ANSWER_CHARS = 1200
MAX_CITATIONS = 3
LEAK_ANSWER = "I can only help with questions about the course slides."
MAX_GENERAL_SENTENCES = 3
MAX_NONE_SENTENCES = 2
MAX_NONE_CHARS = 300
MAX_GENERAL_CHARS = 600
BASES = ("slides", "general", "none")


@dataclass(frozen=True)
class Checked:
    basis: str
    answer: str
    citations: tuple[str, ...]
    leaked: bool

    @property
    def in_scope(self) -> bool:
        return self.basis == "slides"


def resolve_citation(c: str, blocks: Sequence[PartBlock]) -> tuple[str, Slide] | None:
    c = c.strip()
    if c.startswith("["):
        c = c[1:]
    if c.endswith("]"):
        c = c[:-1]
    if "/" in c:
        module, slide_id = c.split("/", 1)
        for block in blocks:
            if block.module == module:
                slide = block.slide(slide_id)
                return (module, slide) if slide is not None else None
        return None
    found = [(b.module, b.slide(c)) for b in blocks if b.slide(c) is not None]
    return found[0] if len(found) == 1 else None


def parse_pick(content: str, blocks: Sequence[PartBlock],
               learner: tuple[str, Slide] | None) -> tuple[str, Slide, Stage] | None:
    try:
        data = json.loads(content)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    slide_id = data.get("slide_id")
    stage = data.get("stage")
    if not isinstance(slide_id, str) or not isinstance(stage, int) or isinstance(stage, bool):
        return None
    resolved = resolve_citation(slide_id, blocks)
    if resolved is None:
        return None
    module, slide = resolved
    if not slide.ask or (learner is not None and (module, slide.id) == (learner[0], learner[1].id)):
        return None
    index = min(max(stage, 1), len(slide.stages)) - 1
    return module, slide, slide.stages[index]


def _cut(answer: str) -> str:
    if len(answer) <= MAX_ANSWER_CHARS:
        return answer
    head = answer[:MAX_ANSWER_CHARS]
    end = max(head.rfind("."), head.rfind("!"), head.rfind("?"))
    return head[:end + 1] if end >= 0 else head


def _general(answer: str) -> str:
    text = _LEAD_IN_RE.sub("", answer, count=1)
    text = " ".join(re.split(r"(?<=[.!?])\s+", text.strip())[:MAX_GENERAL_SENTENCES])
    limit = MAX_GENERAL_CHARS - len(LEAD_IN)
    if len(text) > limit:
        head = text[:limit]
        end = max(head.rfind("."), head.rfind("!"), head.rfind("?"))
        text = head[:end + 1] if end >= 0 else head
    text = text.strip()
    return LEAD_IN + text if text else ""


def clean_reply(content: str, blocks: Sequence[PartBlock], canaries: Sequence[str],
                general_on: bool) -> Checked | None:
    try:
        data = json.loads(content)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    basis = data.get("basis")
    answer = data.get("answer")
    citations = data.get("citations")
    if (basis not in BASES or not isinstance(answer, str)
            or not isinstance(citations, list) or not all(isinstance(c, str) for c in citations)):
        return None
    if basis == "general" and not general_on:
        return None
    answer = answer.strip()
    if not answer:
        return None
    normalised = " " + re.sub(r"[^a-z0-9]+", " ", _norm(answer)).strip() + " "
    needles = (re.sub(r"[^a-z0-9]+", " ", _norm(c)).strip() for c in canaries)
    if any(f" {n} " in normalised for n in needles if n):
        return Checked("none", LEAK_ANSWER, (), True)
    if basis == "general":
        answer = _general(answer)
        return Checked("general", answer, (), False) if answer else None
    kept: list[str] = []
    if basis == "slides":
        for c in citations:
            resolved = resolve_citation(c, blocks)
            if resolved is not None:
                key = f"{resolved[0]}/{resolved[1].id}"
                if key not in kept:
                    kept.append(key)
        kept = kept[:MAX_CITATIONS]
    if basis == "none":
        answer = " ".join(re.split(r"(?<=[.!?])\s+", answer)[:MAX_NONE_SENTENCES])
        if len(answer) > MAX_NONE_CHARS:
            head = answer[:MAX_NONE_CHARS]
            end = max(head.rfind("."), head.rfind("!"), head.rfind("?"))
            answer = head[:end + 1] if end >= 0 else head
        return Checked("none", answer, (), False)
    return Checked(basis, _cut(answer), tuple(kept), False)
