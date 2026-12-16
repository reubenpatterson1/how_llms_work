"""Build a knowledge pack (pack.json, images, term candidates) from slide captures."""
import argparse
import json
import re
from collections import Counter
from pathlib import Path

from PIL import Image

STAGE_MARKER = re.compile(r"^--- stage (\d+) ---[ \t]*$", re.MULTILINE)
TOKEN = re.compile(
    r"[A-Za-z][A-Za-z0-9]*(?:[_.\-/][A-Za-z0-9]+)+"
    r"|[A-Z][a-z]+(?:[A-Z][a-z0-9]+)+"
    r"|[A-Z]{2,}[A-Z0-9_]*"
)


def split_stages(text: str, stages: int) -> list[str]:
    parts = STAGE_MARKER.split(text)
    if len(parts) == 1:
        found = [text.strip()]
    else:
        found = [p.strip() for p in parts[2::2]]
    if len(found) != stages:
        raise ValueError(f"expected {stages} stage(s), found {len(found)}")
    return found


def term_candidates(titles: list[str], texts: list[str], limit: int = 150) -> list[str]:
    out = []
    seen = set()
    for title in titles:
        if title not in seen:
            seen.add(title)
            out.append(title)
    counts = Counter()
    for text in texts:
        counts.update(TOKEN.findall(text))
    # Counter preserves first-appearance order; sorted() is stable on ties.
    for token, _ in sorted(counts.items(), key=lambda kv: -kv[1]):
        if token not in seen:
            seen.add(token)
            out.append(token)
    return out[:limit]


def build_pack(captures: Path, out: Path, width: int = 1440, max_height: int = 1620) -> dict:
    captures = Path(captures)
    out = Path(out)
    cap = json.loads((captures / "capture.json").read_text())
    for field in ("module", "label"):
        if not isinstance(cap.get(field), str) or not cap[field]:
            raise ValueError(f"capture.json: missing required field {field!r}")
    module, label = cap["module"], cap["label"]
    title = cap.get("title", "")
    aliases = cap.get("aliases", [])
    no_ask = cap.get("no_ask", [])
    unknown = [sid for sid in no_ask if sid not in cap["slides"]]
    if unknown:
        raise ValueError(f"no_ask names slides that are not in the deck: {', '.join(unknown)}")
    (out / "img").mkdir(parents=True, exist_ok=True)
    slides = []
    titles = []
    texts = []
    for number, sid in enumerate(cap["slides"], start=1):
        folder = captures / sid
        meta = json.loads((folder / "meta.json").read_text())
        stage_texts = split_stages((folder / "text.txt").read_text(), meta["stages"])
        stages = []
        for n, text in enumerate(stage_texts, start=1):
            im = Image.open(folder / f"stage{n}.png").convert("RGB")
            height = round(im.height * width / im.width)
            im = im.resize((width, height), Image.LANCZOS)
            if height > max_height:
                im = im.crop((0, 0, width, max_height))
            im.save(out / "img" / f"{sid}-{n}.jpg", "JPEG", quality=90)
            stages.append({"n": n, "text": text, "image": f"img/{sid}-{n}.jpg"})
            texts.append(text)
        titles.append(meta["title"])
        slides.append({"id": sid, "number": number, "title": meta["title"],
                       "ask": sid not in no_ask, "stages": stages})
    pack = {"module": module, "label": label, "title": title, "aliases": aliases,
            "commit": cap["commit"], "slides": slides}
    (out / "pack.json").write_text(json.dumps(pack, indent=2, ensure_ascii=False) + "\n")
    (out / "terms.candidates.txt").write_text(
        "\n".join(term_candidates(titles, texts)) + "\n")
    return pack


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--captures", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--width", type=int, default=1440)
    ap.add_argument("--max-height", type=int, default=1620)
    a = ap.parse_args(argv)
    try:
        build_pack(a.captures, a.out, a.width, a.max_height)
    except ValueError as e:
        raise SystemExit(f"error: {e}")


if __name__ == "__main__":
    main()
