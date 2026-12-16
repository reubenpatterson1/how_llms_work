from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from itertools import permutations
from pathlib import Path
from typing import Mapping, Sequence

from .config import Settings
from .packs import Pack, PartBlock, load_packs
from .prompt import rules_text, system_text
from .router import build_index

log = logging.getLogger("ask_service")

MAX_USER_CHARS = 6524
ANSWER_MAX_TOKENS = 400
TEMPLATE_TOKENS = 256


@dataclass(frozen=True)
class Packless:
    module: str
    label: str
    title: str
    fallback: str
    no_ask: tuple[str, ...]


def _blocks(packs: Mapping[str, Pack], first_no_ask: bool, parts: Sequence[str]) -> tuple[PartBlock, ...]:
    return tuple(PartBlock(packs[m], i == 0 and first_no_ask) for i, m in enumerate(parts))


@dataclass(frozen=True)
class Runtime:
    settings: Settings
    rules: str
    canaries: tuple[str, ...]
    packs: dict[str, Pack]
    packless: dict[str, Packless]
    index: str
    systems: dict[tuple[bool, tuple[str, ...]], str]

    def home(self, module: str) -> str:
        if module in self.packs:
            return module
        return self.packless[module].fallback

    def blocks(self, first_no_ask: bool, parts: Sequence[str]) -> tuple[PartBlock, ...]:
        return _blocks(self.packs, first_no_ask, parts)

    def system(self, first_no_ask: bool, parts: Sequence[str]) -> str:
        return self.systems[(first_no_ask, tuple(parts))]


def estimate_tokens(settings: Settings, system_chars: int, user_chars: int, tiles: Sequence[int]) -> int:
    cpt = settings.chars_per_token
    return (math.ceil(system_chars / cpt) + math.ceil(user_chars / cpt)
            + sum(tiles) * settings.image_tokens + ANSWER_MAX_TOKENS + TEMPLATE_TOKENS)


def load_packless(path: Path, packs: Mapping[str, Pack]) -> dict[str, Packless]:
    path = Path(path)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise RuntimeError(f"packless.json is not valid JSON: {e!r}") from e
    if not isinstance(raw, dict):
        raise RuntimeError("packless.json must be a JSON object")
    allowed = {"label", "title", "fallback", "no_ask"}
    out = {}
    for module, entry in raw.items():
        if not isinstance(entry, dict):
            raise RuntimeError(f"packless.json: {module} must be an object")
        extra = set(entry) - allowed
        if extra:
            raise RuntimeError(f"packless.json: {module} has unknown keys {sorted(extra)}")
        label = entry.get("label")
        title = entry.get("title", "")
        fallback = entry.get("fallback")
        no_ask = entry.get("no_ask", [])
        if not isinstance(label, str):
            raise RuntimeError(f"packless.json: {module} needs a string label")
        if not isinstance(title, str):
            raise RuntimeError(f"packless.json: {module} title must be a string")
        if not isinstance(fallback, str) or fallback not in packs:
            raise RuntimeError(f"packless.json: {module} fallback must be a loaded pack")
        if not isinstance(no_ask, list) or not all(isinstance(x, str) for x in no_ask):
            raise RuntimeError(f"packless.json: {module} no_ask must be a list of strings")
        if module in packs:
            log.warning("packless.json: %s has a pack; the pack wins", module)
            continue
        out[module] = Packless(module, label, title, fallback, tuple(no_ask))
    return out


def build_runtime(settings: Settings, rules_raw: str, canaries, packs: Mapping[str, Pack],
                  packless: Mapping[str, Packless]) -> Runtime:
    for name in ("chars_per_token", "context_tokens", "image_tokens"):
        if not (math.isfinite(getattr(settings, name)) and getattr(settings, name) > 0):
            raise RuntimeError(f"{name} must be > 0, got {getattr(settings, name)!r}")
    rules = rules_text(rules_raw, settings.general)
    index = build_index(packs) if packs else ""
    systems = {}
    for n in (1, 2):
        for parts in permutations(packs, n):
            for first_no_ask in (True, False):
                systems[(first_no_ask, parts)] = system_text(rules, _blocks(packs, first_no_ask, parts))
    for m, pack in packs.items():
        mt = pack.max_tiles
        need = estimate_tokens(settings, len(systems[(True, (m,))]), MAX_USER_CHARS, [mt, mt])
        if need > settings.context_tokens:
            raise RuntimeError(f"{m}: a single-part prompt needs {need} tokens, "
                               f"more than ASK_CONTEXT_TOKENS={settings.context_tokens}")
    return Runtime(settings=settings, rules=rules, canaries=tuple(canaries), packs=dict(packs),
                   packless=dict(packless), index=index, systems=systems)


def load_runtime(settings: Settings) -> Runtime:
    data = settings.data_dir
    rules_file = data / "rules.txt"
    if not rules_file.is_file():
        raise RuntimeError("rules.txt is missing from the data folder")
    rules = rules_file.read_text()
    canaries_file = data / "canaries.txt"
    canaries = ()
    if canaries_file.is_file():
        canaries = tuple(line.strip() for line in canaries_file.read_text().splitlines() if line.strip())
    if not canaries:
        log.warning("canaries.txt is missing or empty: the rules-leak check is OFF")
    packs = load_packs(data / "packs")
    packless = load_packless(data / "packless.json", packs)
    rt = build_runtime(settings, rules, canaries, packs, packless)
    log.info("loaded %d packs (%s), %d packless module(s), router index %d chars",
             len(packs), ", ".join(packs), len(packless), len(rt.index))
    return rt
