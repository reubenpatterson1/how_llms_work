"""Load knowledge packs written by tools/build_pack.py."""
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


class PackError(Exception):
    pass


@dataclass(frozen=True)
class Stage:
    n: int
    text: str
    image: Path


@dataclass(frozen=True)
class Slide:
    id: str
    number: int
    title: str
    ask: bool
    stages: tuple[Stage, ...]


@dataclass(frozen=True)
class Pack:
    module: str
    label: str
    commit: str
    slides: tuple[Slide, ...]
    terms: tuple[str, ...]
    sources_text: str

    def slide(self, slide_id: str | None) -> Slide | None:
        for s in self.slides:
            if s.id == slide_id:
                return s
        return None

    def no_ask(self) -> list[str]:
        return [s.id for s in self.slides if not s.ask]


def render_sources(slides: Sequence[Slide]) -> str:
    blocks = []
    for s in slides:
        lines = [f"[{s.id}] Slide {s.number}: {s.title}"]
        if len(s.stages) == 1:
            lines.append(s.stages[0].text)
        else:
            for st in s.stages:
                lines.append(f"(stage {st.n})")
                lines.append(st.text)
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def load_pack(folder: Path) -> Pack:
    folder = Path(folder)
    try:
        data = json.loads((folder / "pack.json").read_text())
        slides = []
        for s in data["slides"]:
            stages = []
            for st in s["stages"]:
                image = folder / st["image"]
                if not image.is_file():
                    raise PackError(f"missing image {st['image']}")
                stages.append(Stage(n=int(st["n"]), text=str(st["text"]), image=image))
            slides.append(Slide(id=str(s["id"]), number=int(s["number"]),
                                title=str(s["title"]), ask=bool(s["ask"]),
                                stages=tuple(stages)))
        terms = ()
        terms_file = folder / "terms.txt"
        if terms_file.is_file():
            terms = tuple(
                line.strip() for line in terms_file.read_text().splitlines()
                if line.strip() and not line.strip().startswith("#"))
        slides = tuple(slides)
        return Pack(module=str(data["module"]), label=str(data["label"]),
                    commit=str(data["commit"]), slides=slides, terms=terms,
                    sources_text=render_sources(slides))
    except PackError:
        raise
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise PackError(f"bad pack in {folder.name}: {e!r}") from e


def load_packs(root: Path) -> dict[str, Pack]:
    root = Path(root)
    if not root.is_dir():
        return {}
    return {d.name: load_pack(d) for d in sorted(root.iterdir())
            if d.is_dir() and (d / "pack.json").is_file()}
