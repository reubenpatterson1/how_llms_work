"""Check and clean what the model sends back."""
import json
from dataclasses import dataclass
from typing import Sequence

from .packs import Pack, Slide, Stage

MAX_ANSWER_CHARS = 1200
MAX_CITATIONS = 3


@dataclass(frozen=True)
class Checked:
    in_scope: bool
    answer: str
    citations: tuple[str, ...]
    leaked: bool


def refusal_text(label: str) -> str:
    return f"I can only help with questions about the {label} slides."


def parse_pick(content: str, pack: Pack, current: Slide | None) -> tuple[Slide, Stage] | None:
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
    slide = pack.slide(slide_id)
    if slide is None or not slide.ask or (current is not None and slide.id == current.id):
        return None
    index = min(max(stage, 1), len(slide.stages)) - 1
    return slide, slide.stages[index]


def _cut(answer: str) -> str:
    if len(answer) <= MAX_ANSWER_CHARS:
        return answer
    head = answer[:MAX_ANSWER_CHARS]
    end = max(head.rfind("."), head.rfind("!"), head.rfind("?"))
    return head[:end + 1] if end >= 0 else head


def clean_reply(content: str, pack: Pack, canaries: Sequence[str]) -> Checked | None:
    try:
        data = json.loads(content)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    in_scope = data.get("in_scope")
    answer = data.get("answer")
    citations = data.get("citations")
    if (not isinstance(in_scope, bool) or not isinstance(answer, str)
            or not isinstance(citations, list) or not all(isinstance(c, str) for c in citations)):
        return None
    answer = answer.strip()
    if not answer:
        return None
    lowered = answer.lower()
    if any(c.lower() in lowered for c in canaries):
        return Checked(False, refusal_text(pack.label), (), True)
    kept: list[str] = []
    for c in citations:
        if pack.slide(c) is not None and c not in kept:
            kept.append(c)
    kept = kept[:MAX_CITATIONS]
    if not in_scope:
        kept = []
    return Checked(in_scope, _cut(answer), tuple(kept), False)
