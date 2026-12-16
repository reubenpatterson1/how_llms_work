"""Capture a presentation deck (text and screenshots per slide and stage) for build_pack.py."""
import argparse
import hashlib
import io
import json
import re
import subprocess
import sys
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from PIL import Image

SLIDE_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}"); TOOL = "capture_deck.py/1"; MAX_SHOT_HEIGHT = 4320
VIEWPORT = {"width": 1280, "height": 720, "scale": 1.5}
ALLOWED_HOSTS = ("127.0.0.1", "fonts.googleapis.com", "fonts.gstatic.com")
CHROMIUM_ARGS = ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"]
STAGE_MARKER = re.compile(r"^--- stage (\d+) ---[ \t]*$")
THIN_CHARS = 40
AUTO_WAIT_MS = 600
INTERACTIVE = " (interactive)"

REQUIRED_KEYS = ("module", "deck_dir", "base", "label", "no_ask")
OPTIONAL_DEFAULTS = {"title": "", "aliases": [], "title_selector": None, "capture_css": "",
                     "settle_ms": 1200, "titles": {}, "stages": {}}
STAGE_KEYS = {"click", "max", "wait_ms", "text"}

HEADINGS_JS = """() => {
  const vis = (e) => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
  const grab = (tag) => Array.from(document.querySelectorAll(tag)).filter(vis).map((e) => e.innerText);
  return [...grab('h1'), ...grab('h2')];
}"""


class CaptureError(Exception):
    def __init__(self, message: str, code: int):
        super().__init__(message)
        self.code = code


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_str_list(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def _bad(msg: str):
    raise CaptureError(f"recipe: {msg}", 2)


def _validate_click(sid: str, click) -> dict:
    if not isinstance(click, dict):
        _bad(f"stages.{sid}.click must be an object")
    if set(click) == {"selector"}:
        if not isinstance(click["selector"], str) or not click["selector"]:
            _bad(f"stages.{sid}.click.selector must be a non-empty string")
        return dict(click)
    if set(click) <= {"role", "name", "exact"} and {"role", "name"} <= set(click):
        if click["role"] != "button":
            _bad(f"stages.{sid}.click.role must be 'button'")
        if not isinstance(click["name"], str) or not click["name"]:
            _bad(f"stages.{sid}.click.name must be a non-empty string")
        exact = click.get("exact", True)
        if not isinstance(exact, bool):
            _bad(f"stages.{sid}.click.exact must be a boolean")
        return {"role": "button", "name": click["name"], "exact": exact}
    _bad(f"stages.{sid}.click must be {{role, name, exact}} or {{selector}}")


def _validate_stage(sid: str, entry) -> dict:
    if not isinstance(entry, dict):
        _bad(f"stages.{sid} must be an object")
    unknown = set(entry) - STAGE_KEYS
    if unknown:
        _bad(f"stages.{sid}: unknown keys {sorted(unknown)}")
    if "click" not in entry or "max" not in entry:
        _bad(f"stages.{sid} needs click and max")
    if not _is_int(entry["max"]) or not 2 <= entry["max"] <= 60:
        _bad(f"stages.{sid}.max must be an integer 2..60")
    wait_ms = entry.get("wait_ms", 600)
    if not _is_int(wait_ms) or wait_ms < 0:
        _bad(f"stages.{sid}.wait_ms must be a non-negative integer")
    text = entry.get("text", "full")
    if text not in ("full", "diff"):
        _bad(f"stages.{sid}.text must be 'full' or 'diff'")
    return {"click": _validate_click(sid, entry["click"]), "max": entry["max"], "wait_ms": wait_ms, "text": text}


def load_recipe(path: Path) -> dict:
    try:
        raw = json.loads(Path(path).read_text())
    except (OSError, ValueError) as e:
        raise CaptureError(f"recipe: cannot read {path}: {e}", 2)
    if not isinstance(raw, dict):
        _bad("must be a JSON object")
    unknown = set(raw) - set(REQUIRED_KEYS) - set(OPTIONAL_DEFAULTS)
    if unknown:
        _bad(f"unknown keys {sorted(unknown)}")
    missing = [k for k in REQUIRED_KEYS if k not in raw]
    if missing:
        _bad(f"missing keys {missing}")
    r = {k: (json.loads(json.dumps(v))) for k, v in OPTIONAL_DEFAULTS.items()}
    r.update(raw)
    for k in ("module", "deck_dir", "base", "label", "title", "capture_css"):
        if not isinstance(r[k], str):
            _bad(f"{k} must be a string")
    for k in ("module", "deck_dir", "base", "label"):
        if not r[k]:
            _bad(f"{k} must not be empty")
    if not (r["base"].startswith("/") and r["base"].endswith("/")):
        _bad("base must start and end with '/'")
    if not _is_str_list(r["no_ask"]):
        _bad("no_ask must be a list of strings")
    if not _is_str_list(r["aliases"]):
        _bad("aliases must be a list of strings")
    if r["title_selector"] is not None and not isinstance(r["title_selector"], str):
        _bad("title_selector must be a string or null")
    if not _is_int(r["settle_ms"]) or not 0 <= r["settle_ms"] <= 10000:
        _bad("settle_ms must be an integer 0..10000")
    if not isinstance(r["titles"], dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in r["titles"].items()):
        _bad("titles must map ids to strings")
    if not isinstance(r["stages"], dict):
        _bad("stages must be an object")
    r["stages"] = {sid: _validate_stage(sid, entry) for sid, entry in r["stages"].items()}
    return r


def normalise_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    text = "\n".join(line.rstrip(" \t") for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    text = "\n".join(" " + line if STAGE_MARKER.match(line) else line for line in text.split("\n"))
    return text or "(no visible text)"


def diff_text(prev: str, cur: str) -> str:
    seen = set(prev.split("\n"))
    kept = [line for line in cur.split("\n") if line.strip() and line not in seen]
    return "\n".join(kept) if kept else "(no new text)"


def humanise(slide_id: str) -> str:
    s = slide_id.replace("-", " ").replace("_", " ").strip()
    return s[:1].upper() + s[1:]


def choose_title(recipe: dict, slide_id: str, selector_text: str | None, headings: list[str], prev_title: str | None) -> str:
    if slide_id in recipe["titles"]:
        return recipe["titles"][slide_id]
    if selector_text is not None and selector_text.strip():
        return selector_text.strip()
    for h in headings:
        h = h.strip()
        if 1 <= len(h) <= 120:
            return h
    if prev_title:
        return prev_title if prev_title.endswith(INTERACTIVE) else prev_title + INTERACTIVE
    return humanise(slide_id)


def stage_text_file(stages: list[str]) -> str:
    if len(stages) == 1:
        return stages[0] + "\n"
    return "".join(f"--- stage {n} ---\n{text}\n" for n, text in enumerate(stages, start=1))


def check_clean(repo_root: Path, deck_dir: str) -> str:
    status = subprocess.run(["git", "status", "--porcelain", "--", deck_dir], cwd=repo_root,
                            capture_output=True, text=True)
    if status.returncode != 0:
        raise CaptureError(f"git status failed in {repo_root}: {status.stderr.strip()}", 2)
    if status.stdout.strip():
        raise CaptureError(f"{deck_dir} has uncommitted changes", 2)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo_root, capture_output=True, text=True)
    if head.returncode != 0:
        raise CaptureError(f"git rev-parse HEAD failed in {repo_root}: {head.stderr.strip()}", 2)
    return head.stdout.strip()


def make_server(dist: Path, base: str) -> ThreadingHTTPServer:
    dist = Path(dist).resolve()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = unquote(urlsplit(self.path).path)
            body = None
            if path.startswith(base):
                rel = path[len(base):]
                if ".." not in rel.split("/"):
                    target = (dist / rel).resolve()
                    if target.is_dir():
                        target = target / "index.html"
                    if target.is_file() and (target == dist or dist in target.parents):
                        body = target
            if body is None:
                self.send_error(404)
                return
            data = body.read_bytes()
            ctype = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".json": "application/json",
                     ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".woff2": "font/woff2",
                     ".woff": "font/woff"}.get(body.suffix.lower(), "application/octet-stream")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


def _allowed(url: str, port: int) -> bool:
    parts = urlsplit(url)
    if parts.hostname == "127.0.0.1":
        return parts.port == port
    return parts.hostname in ALLOWED_HOSTS


def _build(deck: Path) -> None:
    steps = []
    if not (deck / "node_modules").exists():
        steps.append(["npm", "ci"])
    steps.append(["npm", "run", "build"])
    for cmd in steps:
        try:
            res = subprocess.run(cmd, cwd=deck, capture_output=True, text=True)
        except OSError as e:
            raise CaptureError(f"{' '.join(cmd)} could not run: {e}", 2)
        if res.returncode != 0:
            raise CaptureError(f"{' '.join(cmd)} failed in {deck}:\n{res.stdout[-2000:]}{res.stderr[-2000:]}", 2)


def _locate(page, click: dict):
    if "selector" in click:
        return page.locator(click["selector"]).first
    return page.get_by_role(click["role"], name=click["name"], exact=click["exact"]).first


def _capture_stage(page, recipe: dict, wait_ms: int) -> tuple[str, bytes, int, bool]:
    page.mouse.move(0, 0)
    css = ("nav, footer { visibility: hidden !important; }\n"
           "*, *::before, *::after { animation: none !important; transition: none !important; "
           "caret-color: transparent !important; }\n" + recipe["capture_css"])
    handle = page.add_style_tag(content=css)
    try:
        page.evaluate("document.fonts.ready.then(() => true)")
        page.wait_for_timeout(wait_ms)
        text = normalise_text(page.evaluate("document.body.innerText"))
        shot = page.screenshot(full_page=True)
    finally:
        page.evaluate("(el) => el.remove()", handle)
        # Transitions restart once the style is gone; let them finish so nav controls are visible again.
        page.evaluate("Promise.race([Promise.all(document.getAnimations()"
                      ".filter((a) => a.playState === 'running' && a.effect && a.effect.getComputedTiming().endTime !== Infinity)"
                      ".map((a) => a.finished.catch(() => null))), new Promise((r) => setTimeout(r, 5000))]).then(() => true)")
    im = Image.open(io.BytesIO(shot))
    cropped = im.height > MAX_SHOT_HEIGHT
    if cropped:
        im = im.crop((0, 0, im.width, MAX_SHOT_HEIGHT))
        buf = io.BytesIO()
        im.save(buf, "PNG")
        shot = buf.getvalue()
    return text, shot, im.height, cropped


def _counter(page) -> tuple[int, int] | None:
    loc = page.locator(".pipeline-counter")
    if loc.count() == 0:
        return None
    m = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", loc.first.inner_text())
    return (int(m.group(1)), int(m.group(2))) if m else None


def _capture_slide(page, recipe: dict, sid: str) -> list[tuple[str, str, bytes, int, bool]]:
    """Returns one (text_for_file, full_text, png, height, cropped) per stage."""
    shots = []
    entry = recipe["stages"].get(sid)
    counter = None if entry else _counter(page)
    if counter:
        k, n = counter
        for _ in range(n):
            if k == 1:
                break
            page.locator(".pipeline-btn-secondary").first.click()
            page.wait_for_timeout(100)
            counter = _counter(page)
            k, n = counter if counter else (1, n)
        text, png, h, c = _capture_stage(page, recipe, recipe["settle_ms"])
        shots.append((text, text, png, h, c))
        for k in range(2, n + 1):
            page.locator(".pipeline-btn-primary").first.click()
            page.wait_for_function(
                "(want) => { const e = document.querySelector('.pipeline-counter'); "
                "return !!e && e.innerText.replace(/\\s+/g, ' ').trim() === want; }",
                arg=f"{k} / {n}", timeout=3000)
            text, png, h, c = _capture_stage(page, recipe, AUTO_WAIT_MS)
            shots.append((text, text, png, h, c))
        return shots
    text, png, h, c = _capture_stage(page, recipe, recipe["settle_ms"])
    shots.append((text, text, png, h, c))
    if entry:
        for _ in range(2, entry["max"] + 1):
            target = _locate(page, entry["click"])
            if target.count() == 0 or not target.is_visible() or not target.is_enabled():
                break
            target.click()
            text, png, h, c = _capture_stage(page, recipe, entry["wait_ms"])
            shown = diff_text(shots[-1][1], text) if entry["text"] == "diff" else text
            shots.append((shown, text, png, h, c))
    return shots


def capture(recipe_path: Path, out: Path, repo_root: Path) -> dict:
    recipe_path, out, repo_root = Path(recipe_path), Path(out), Path(repo_root)
    recipe = load_recipe(recipe_path)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise CaptureError(f"{out} exists and is not empty", 2)
    commit = check_clean(repo_root, recipe["deck_dir"])
    deck = repo_root / recipe["deck_dir"]
    _build(deck)
    dist = deck / "dist"
    if not dist.is_dir():
        raise CaptureError(f"{dist} was not produced by the build", 2)

    server = make_server(dist, recipe["base"])
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}{recipe['base']}"
    page_errors: list[str] = []
    slides: list[dict] = []
    try:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            raise CaptureError(f"playwright is not installed (pip install -r requirements-capture.txt): {e}", 2)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, args=CHROMIUM_ARGS)
            try:
                context = browser.new_context(
                    viewport={"width": VIEWPORT["width"], "height": VIEWPORT["height"]},
                    device_scale_factor=VIEWPORT["scale"], reduced_motion="reduce",
                    locale="en-US", timezone_id="UTC", service_workers="block")
                context.route("**/*", lambda route: route.continue_()
                              if _allowed(route.request.url, server.server_address[1]) else route.abort())
                page = context.new_page()
                page.on("pageerror", lambda e: (page_errors.append(str(e)), print(f"warning: pageerror: {e}", file=sys.stderr)))
                page.goto(url)
                try:
                    page.wait_for_function("() => !!window.__LLM_SLIDE__", timeout=15000)
                except Exception:
                    raise CaptureError("window.__LLM_SLIDE__ never appeared", 2)
                total = page.evaluate("window.__LLM_SLIDE__.total")
                seen: set[str] = set()
                prev_title = None
                for i in range(total):
                    info = page.evaluate("window.__LLM_SLIDE__")
                    if info["index"] != i:
                        raise CaptureError(f"expected slide index {i}, deck reports {info['index']}", 3)
                    sid = info["id"]
                    if not isinstance(sid, str) or not SLIDE_ID_RE.fullmatch(sid):
                        raise CaptureError(f"slide {i} has an invalid id {sid!r}", 3)
                    if sid in seen:
                        raise CaptureError(f"duplicate slide id {sid!r}", 3)
                    seen.add(sid)
                    selector_text = None
                    if recipe["title_selector"]:
                        loc = page.locator(recipe["title_selector"]).first
                        if loc.count() and loc.is_visible():
                            selector_text = loc.inner_text()
                    title = choose_title(recipe, sid, selector_text, page.evaluate(HEADINGS_JS), prev_title)
                    prev_title = title
                    shots = _capture_slide(page, recipe, sid)
                    slides.append({"id": sid, "index": i, "title": title, "shots": shots})
                    if i < total - 1:
                        nxt = page.get_by_role("button", name="Next", exact=True)
                        if nxt.count() != 1:
                            raise CaptureError(f"expected one Next button on slide {sid}, found {nxt.count()}", 3)
                        nxt.click()
                        try:
                            page.wait_for_function(f"() => window.__LLM_SLIDE__ && window.__LLM_SLIDE__.index === {i + 1}", timeout=5000)
                        except Exception:
                            raise CaptureError(f"deck did not advance to slide {i + 1} after {sid}", 3)
            finally:
                browser.close()
    except CaptureError:
        raise
    except Exception as e:
        raise CaptureError(f"capture failed: {e}", 3)
    finally:
        server.shutdown()
        server.server_close()

    out.mkdir(parents=True, exist_ok=True)
    for s in slides:
        folder = out / s["id"]
        folder.mkdir()
        shots = s["shots"]
        for n, (_, _, png, _, _) in enumerate(shots, start=1):
            (folder / f"stage{n}.png").write_bytes(png)
        (folder / "text.txt").write_text(stage_text_file([t for t, _, _, _, _ in shots]))
        meta = {"slide_id": s["id"], "index": s["index"], "title": s["title"], "stages": len(shots),
                "scale": VIEWPORT["scale"], "width": round(VIEWPORT["width"] * VIEWPORT["scale"]),
                "heights": [h for _, _, _, h, _ in shots], "cropped": [c for _, _, _, _, c in shots]}
        (folder / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    cap = {"commit": commit, "captured_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "slides": [s["id"] for s in slides], "module": recipe["module"], "label": recipe["label"],
           "title": recipe["title"], "aliases": recipe["aliases"], "no_ask": recipe["no_ask"],
           "deck_dir": recipe["deck_dir"], "tool": TOOL,
           "recipe_sha256": hashlib.sha256(recipe_path.read_bytes()).hexdigest(),
           "viewport": dict(VIEWPORT), "page_errors": page_errors}
    (out / "capture.json").write_text(json.dumps(cap, indent=2) + "\n")
    for s in slides:
        thin = " THIN" if len(s["shots"][0][0]) < THIN_CHARS else ""
        print(f"{s['index']} {s['id']} {len(s['shots'])} {s['title']}{thin}")
    return cap


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--recipe", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--repo-root", type=Path, default=None)
    args = ap.parse_args(argv)
    try:
        repo_root = args.repo_root
        if repo_root is None:
            res = subprocess.run(["git", "-C", str(Path(__file__).resolve().parent), "rev-parse", "--show-toplevel"],
                                 capture_output=True, text=True)
            if res.returncode != 0:
                raise CaptureError(f"cannot find the repo root: {res.stderr.strip()}", 2)
            repo_root = Path(res.stdout.strip())
        capture(args.recipe, args.out, repo_root)
    except CaptureError as e:
        print(f"error: {e}", file=sys.stderr)
        return e.code
    return 0


if __name__ == "__main__":
    sys.exit(main())
