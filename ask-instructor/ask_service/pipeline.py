"""The answer pipeline: optional extra-picture pick, then the grounded answer."""
import logging
import time
from dataclasses import dataclass
from typing import Sequence

from .checks import Checked, clean_reply, parse_pick
from .gemma import GemmaError
from .packs import Pack, Slide
from .prompt import answer_body, data_url, pick_body


PICK_TIMEOUT = 10.0
ANSWER_TIMEOUT = 17.0

log = logging.getLogger("ask_service")


@dataclass(frozen=True)
class AnswerResult:
    checked: Checked | None
    extra: tuple[str, int] | None
    retried: bool
    ms_pick: int
    ms_answer: int
    error: str | None


def _ms(start: float, clock) -> int:
    return int(round((clock() - start) * 1000))


def answer_question(gemma, model: str, pack: Pack, system: str, canaries: Sequence[str], second_image: bool,
                    slide: Slide | None, stage_n: int, history, question: str,
                    clock=time.monotonic) -> AnswerResult:
    pick = None
    ms_pick = 0
    if second_image:
        start = clock()
        try:
            pick = parse_pick(gemma.chat(pick_body(model, system, slide, stage_n, history, question),
                                       timeout=PICK_TIMEOUT), pack, slide)
        except Exception:
            log.exception("pick failed, continuing without it")
            pick = None
        ms_pick = _ms(start, clock)

    pictures = []
    if slide is not None:
        stage = next(st for st in slide.stages if st.n == stage_n)
        pictures.append((slide, stage, data_url(stage.image)))
    if pick is not None:
        pictures.append((pick[0], pick[1], data_url(pick[1].image)))
    extra = (pick[0].id, pick[1].n) if pick is not None else None

    body = answer_body(model, system, pictures, slide.id if slide else None, history, question)
    start = clock()
    retried = False
    checked = None
    try:
        checked = clean_reply(gemma.chat(body, timeout=ANSWER_TIMEOUT), pack, canaries)
        if checked is None:
            retried = True
            checked = clean_reply(gemma.chat(body, timeout=ANSWER_TIMEOUT), pack, canaries)
    except GemmaError:
        checked = None
    ms_answer = _ms(start, clock)
    error = None if checked is not None else "failed"
    return AnswerResult(checked, extra, retried, ms_pick, ms_answer, error)
