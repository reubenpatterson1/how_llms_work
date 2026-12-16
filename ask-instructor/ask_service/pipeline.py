"""The answer pipeline: route, budget ladder, optional extra-picture pick, then the grounded answer."""
import logging
import time
from dataclasses import dataclass
from typing import Callable, Sequence

from .checks import Checked, clean_reply, parse_pick
from .gemma import GemmaError, GemmaTimeout
from .packs import Slide
from .prompt import answer_body, answer_user_text, data_url, order_parts, pick_body
from .router import current_part_line, parse_route, route_body
from .runtime import Runtime, estimate_tokens


PICK_TIMEOUT = 10.0
ANSWER_TIMEOUT = 17.0

log = logging.getLogger("ask_service")


@dataclass(frozen=True)
class Step:
    budget: str | None
    parts: tuple[str, ...]
    pick: bool
    current_image: bool


@dataclass(frozen=True)
class AnswerResult:
    checked: Checked | None
    extra: tuple[str, str, int] | None
    retried: bool
    ms_pick: int
    ms_answer: int
    error: str | None
    ms_route: int
    route_status: str
    route_parts: tuple[str, ...]
    parts_used: tuple[str, ...]
    budget: str | None
    shrinks: int
    est_tokens: int


def ladder(planned: tuple[str, ...], primary: str, home: str, pick_on: bool,
           learner_module: str | None) -> list[Step]:
    def cur(parts):
        return learner_module in parts

    candidates = [Step(None, planned, pick_on, cur(planned)),
                  Step("no_pick", planned, False, cur(planned)),
                  Step("no_images", planned, False, False)]
    if len(planned) == 2:
        one = order_parts((primary,), home)
        candidates.append(Step("one_part", one, False, False))
    steps: list[Step] = []
    for s in candidates:
        if steps and (s.parts, s.pick, s.current_image) == (steps[-1].parts, steps[-1].pick, steps[-1].current_image):
            continue
        steps.append(s)
    return steps


def choose_step(steps: Sequence[Step], fits: Callable[[Step], bool]) -> int:
    for i, s in enumerate(steps):
        if fits(s):
            return i
    return len(steps) - 1


def _ms(start: float, clock) -> int:
    return int(round((clock() - start) * 1000))


def answer_question(gemma, runtime: Runtime, module: str, slide: Slide | None, stage_n: int,
                    history, question: str, clock=time.monotonic) -> AnswerResult:
    settings = runtime.settings
    model = settings.gemma_model
    home = runtime.home(module)
    has_pack = module in runtime.packs
    label = runtime.packs[module].label if has_pack else runtime.packless[module].label

    # Route.
    ms_route = 0
    if not settings.router:
        route_status, route_parts = "off", (home,)
    elif len(runtime.packs) == 1:
        route_status, route_parts = "single", (home,)
    else:
        if has_pack:
            line = current_part_line(module, runtime.packs[module].heading, None)
        else:
            line = current_part_line(module, label, runtime.packless[module].fallback)
        body = route_body(model, runtime.index, line, (module, slide) if slide is not None else None,
                          history, question, sorted(runtime.packs))
        start = clock()
        route_status, parsed = "ok", None
        try:
            parsed = parse_route(gemma.chat(body, timeout=settings.router_timeout), runtime.packs)
            if parsed is None:
                route_status = "fallback_invalid"
        except GemmaTimeout:
            route_status = "fallback_timeout"
        except Exception:
            route_status = "fallback_error"
        ms_route = _ms(start, clock)
        if parsed is None:
            log.warning("router fallback: %s", route_status)
            route_parts = (home,)
        else:
            route_parts = parsed

    planned = order_parts(route_parts, home)
    primary = route_parts[0]
    steps = ladder(planned, primary, home, settings.second_image, module if slide is not None else None)

    cur_stage = next(st for st in slide.stages if st.n == stage_n) if slide is not None else None

    def learner_in(step):
        return None if module in step.parts else (label, module)

    def fits(step):
        first = has_pack and step.parts[0] == home
        system = runtime.system(first, step.parts)
        pics = [(module, slide, cur_stage)] if step.current_image and slide is not None else []
        text = answer_user_text(pics, (module, slide.id) if slide is not None else None, history, question,
                                learner_in(step))
        tiles = [cur_stage.tiles] if pics else []
        if step.pick:
            tiles.append(max(runtime.packs[p].max_tiles for p in step.parts))
        return estimate_tokens(settings, len(system), len(text), tiles) <= settings.context_tokens

    idx = choose_step(steps, fits)
    budget = steps[idx].budget
    shrinks = 0
    ms_pick = 0
    ms_answer = 0
    retried = False
    checked = None
    extra = None
    est_tokens = 0
    pick = None
    pick_done = False
    learner_id = (module, slide.id) if slide is not None else None

    while True:
        step = steps[idx]
        first = has_pack and step.parts[0] == home
        system = runtime.system(first, step.parts)
        blocks = runtime.blocks(first, step.parts)

        if step.pick and not pick_done:
            pick_done = True
            start = clock()
            try:
                pick = parse_pick(
                    gemma.chat(pick_body(model, system,
                                         (module, slide) if slide is not None and module in step.parts else None,
                                         stage_n, history, question), timeout=PICK_TIMEOUT),
                    blocks, (module, slide) if slide is not None else None)
            except Exception:
                log.exception("pick failed, continuing without it")
                pick = None
            ms_pick = _ms(start, clock)
        use_pick = pick if step.pick else None

        pictures = []
        if step.current_image and slide is not None:
            pictures.append((module, slide, cur_stage, data_url(cur_stage.image)))
        if use_pick is not None:
            pictures.append((use_pick[0], use_pick[1], use_pick[2], data_url(use_pick[2].image)))
        body = answer_body(model, system, pictures, learner_id, history, question, learner_in(step),
                           settings.general)
        user_text = body["messages"][1]["content"][-1]["text"]
        est_tokens = estimate_tokens(settings, len(system), len(user_text), [p[2].tiles for p in pictures])
        extra = (use_pick[0], use_pick[1].id, use_pick[2].n) if use_pick is not None else None

        start = clock()
        failed = False
        shrink = False
        tries = 0
        while True:
            try:
                content = gemma.chat(body, timeout=ANSWER_TIMEOUT)
            except GemmaError as e:
                if getattr(e, "status", None) == 400 and not isinstance(e, GemmaTimeout):
                    shrink = True
                failed = True
                break
            checked = clean_reply(content, blocks, runtime.canaries, settings.general)
            if checked is not None:
                break
            tries += 1
            if tries == 2:
                failed = True
                break
            retried = True
        ms_answer += _ms(start, clock)

        if failed and shrink:
            if idx + 1 < len(steps):
                shrinks += 1
                idx += 1
                budget = steps[idx].budget
                continue
            budget = "over"
        break

    parts_used = steps[idx].parts
    if failed:
        checked = None
    return AnswerResult(checked, extra, retried, ms_pick, ms_answer,
                        None if checked is not None else "failed", ms_route, route_status, route_parts,
                        parts_used, budget, shrinks, est_tokens)
