import json
import os
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from build_pack import build_pack
import capture_deck
from capture_deck import (CaptureError, capture, check_clean, choose_title, diff_text, humanise,
                          load_recipe, main, make_server, normalise_text, stage_text_file)
from capture_deck import _allowed

HERE = Path(__file__).resolve().parent
FIX = HERE / "fixtures" / "capture_deck"
RECIPES = HERE.parent / "tools" / "capture_recipes"
REPO_ROOT = HERE.parents[1]


def test_load_recipe_defaults_and_errors(tmp_path):
    r = load_recipe(RECIPES / "part4.json")
    assert (r["settle_ms"], r["titles"], r["stages"], r["capture_css"], r["title_selector"]) == (1200, {}, {}, "", ".app > header")
    for bad in [{"x": 1}, {"settle_ms": 20000}, {"no_ask": "s18"}, {"stages": {"a": {"click": {"selector": "b"}, "max": 1}}},
                {"stages": {"a": {"click": {"role": "link", "name": "n"}, "max": 2}}}, {"stages": {"a": {"click": {"selector": "b"}, "max": 2, "text": "x"}}}]:
        p = tmp_path / "r.json"; p.write_text(json.dumps({**json.loads((RECIPES / "part4.json").read_text()), **bad}))
        with pytest.raises(CaptureError) as e: load_recipe(p)
        assert e.value.code == 2


@pytest.mark.parametrize("base", ["part4/", "/part4", "part4", ""])
def test_load_recipe_rejects_bad_base(tmp_path, base):
    p = tmp_path / "r.json"; p.write_text(json.dumps({**json.loads((RECIPES / "part4.json").read_text()), "base": base}))
    with pytest.raises(CaptureError) as e: load_recipe(p)
    assert e.value.code == 2


def test_network_filter_is_own_port_only():
    assert _allowed("http://127.0.0.1:5000/part4/", 5000)
    assert not _allowed("http://127.0.0.1:5001/x", 5000)
    assert _allowed("https://fonts.gstatic.com/s/x.woff2", 5000)
    assert not _allowed("https://example.invalid/", 5000)


def test_missing_playwright_is_a_precondition_error(tmp_path, monkeypatch):
    repo = _repo_with_fixture(tmp_path)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    with pytest.raises(CaptureError) as e: capture(repo / "recipe.json", tmp_path / "out", repo)
    assert e.value.code == 2 and "playwright" in str(e.value)


def test_recipes_are_the_spec_values():
    assert json.loads((RECIPES / "part3.json").read_text())["no_ask"] == ["assessment"]
    assert [json.loads((RECIPES / f"part{n}.json").read_text())["deck_dir"] for n in (1, 2, 3, 4)] == [
        "presentation", "working-with-llms", "context-and-sessions", "module4"]


def test_normalise_text():
    assert normalise_text("a\r\nb\rc d  \n\n\n\ne") == "a\nb\nc d\n\ne"
    assert normalise_text("x\n--- stage 2 ---\ny") == "x\n --- stage 2 ---\ny"
    assert normalise_text("  \n ") == "(no visible text)"


def test_diff_title_humanise_textfile():
    assert diff_text("a\nb", "a\nb\nc\n\nd") == "c\nd" and diff_text("a", "a") == "(no new text)"
    rec = {"titles": {"x": "Given"}}
    assert choose_title(rec, "x", "Sel", ["H"], None) == "Given"
    assert choose_title({"titles": {}}, "y", " Sel ", ["H"], None) == "Sel"
    assert choose_title({"titles": {}}, "y", None, ["", "H" * 121, "Head"], None) == "Head"
    assert choose_title({"titles": {}}, "y", None, [], "Prev") == "Prev (interactive)"
    assert choose_title({"titles": {}}, "y", None, [], "Prev (interactive)") == "Prev (interactive)"
    assert choose_title({"titles": {}}, "lost-in-middle", None, [], None) == "Lost in middle"
    assert stage_text_file(["A"]) == "A\n" and stage_text_file(["A", "B"]) == "--- stage 1 ---\nA\n--- stage 2 ---\nB\n"


def test_server_serves_base_only(tmp_path):
    (tmp_path / "index.html").write_text("ok"); srv = make_server(tmp_path, "/fixture/")
    threading.Thread(target=srv.serve_forever, daemon=True).start(); port = srv.server_address[1]
    try:
        get = lambda p: urllib.request.urlopen(f"http://127.0.0.1:{port}{p}").status
        assert get("/fixture/") == 200 and get("/fixture/?x=1") == 200
        for p in ["/flow-through.js", "/fixture/missing.js", "/fixture/../index.html"]:
            with pytest.raises(urllib.error.HTTPError): get(p)
    finally:
        srv.shutdown()


def _repo_with_fixture(tmp_path):
    repo = tmp_path / "repo"
    shutil.copytree(FIX, repo / "deck", ignore=shutil.ignore_patterns("recipe.json"))
    shutil.copy(FIX / "recipe.json", repo / "recipe.json")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    for cmd in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "fixture"]):
        subprocess.run(git + cmd, cwd=repo, check=True)
    return repo


def _head(repo):
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def test_dirty_deck_refused(tmp_path, capsys):
    repo = _repo_with_fixture(tmp_path)
    assert check_clean(repo, "deck") == _head(repo)
    (repo / "deck" / "index.html").write_text("changed")
    assert main(["--recipe", str(repo / "recipe.json"), "--out", str(tmp_path / "o"), "--repo-root", str(repo)]) == 2
    printed = capsys.readouterr()
    assert "deck" in printed.out + printed.err


capture_only = pytest.mark.skipif(os.environ.get("ASK_CAPTURE_TESTS") != "1", reason="ASK_CAPTURE_TESTS=1 not set")


@pytest.mark.capture
@capture_only
def test_capture_fixture_deck(tmp_path):
    repo = _repo_with_fixture(tmp_path); out = tmp_path / "out"
    cap = capture(repo / "recipe.json", out, repo)
    assert cap["slides"] == ["intro", "staged", "recipe"] and cap["commit"] == _head(repo) and cap["no_ask"] == ["recipe"]
    assert cap["tool"] == "capture_deck.py/1" and cap["viewport"] == {"width": 1280, "height": 720, "scale": 1.5}
    metas = {s: json.loads((out / s / "meta.json").read_text()) for s in cap["slides"]}
    assert [metas[s]["stages"] for s in cap["slides"]] == [1, 3, 3] and metas["intro"]["width"] == 1920
    assert (out / "recipe/text.txt").read_text().split("--- stage 2 ---\n")[1].startswith("Line 1")
    build_pack(out, tmp_path / "pack")


@pytest.mark.capture
@capture_only
def test_capture_part4_acceptance(tmp_path):
    cap = capture(RECIPES / "part4.json", tmp_path / "p4", REPO_ROOT)
    stages = {s: json.loads((tmp_path / "p4" / s / "meta.json").read_text())["stages"] for s in cap["slides"]}
    assert len(cap["slides"]) == 26 and cap["slides"][0] == "s0a" and cap["slides"][-1] == "s18"
    assert {k: v for k, v in stages.items() if v != 1} == {"s0b": 8, "s2": 6, "s5": 5, "s7": 5}
    assert json.loads((tmp_path / "p4/s0a/meta.json").read_text())["title"] == "The Deployment Stack: What You Are Actually Doing"


@pytest.mark.capture
@capture_only
def test_paused_animation_does_not_hang_capture(tmp_path):
    repo = _repo_with_fixture(tmp_path); result = {}
    t = threading.Thread(target=lambda: result.setdefault("cap", capture(repo / "recipe.json", tmp_path / "out", repo)), daemon=True)
    t.start(); t.join(90)
    assert not t.is_alive(), "capture hung on a paused animation"
    assert result["cap"]["slides"] == ["intro", "staged", "recipe"]
