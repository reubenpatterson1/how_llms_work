import json

import pytest
from PIL import Image

from build_pack import build_pack, split_stages, term_candidates


def test_split_single():
    assert split_stages("Title\nbody\n", 1) == ["Title\nbody"]


def test_split_marked():
    assert split_stages("--- stage 1 ---\nA\n--- stage 2 ---\nB\n", 2) == ["A", "B"]


def test_split_count_mismatch():
    with pytest.raises(ValueError):
        split_stages("--- stage 1 ---\nA\n", 2)


def test_build_pack(captures_dir, tmp_path):
    out = tmp_path / "part4"
    build_pack(captures_dir, out, "part4", "Module 4", no_ask=["s18"])
    data = json.loads((out / "pack.json").read_text())
    assert (data["module"], data["label"], data["commit"]) == ("part4", "Module 4", "abc123")
    assert [(s["id"], s["number"], s["ask"]) for s in data["slides"]] == [
        ("s0a", 1, True), ("s5", 2, True), ("s18", 3, False)]
    assert data["slides"][1]["stages"][1] == {"n": 2, "text": "Wrap Prompt text", "image": "img/s5-2.jpg"}
    im = Image.open(out / "img/s5-2.jpg")
    assert (im.width, im.height, im.mode) == (1440, 810, "RGB")
    assert (out / "terms.candidates.txt").read_text().splitlines()[0] == "The Deployment Stack"
    assert not (out / "terms.txt").exists()


def test_build_pack_rejects_unknown_no_ask_id(captures_dir, tmp_path):
    out = tmp_path / "part4"
    with pytest.raises(ValueError, match="s99"):
        build_pack(captures_dir, out, "part4", "Module 4", no_ask=["s18", "s99"])
    assert not out.exists()


def test_term_candidates_finds_names():
    got = term_candidates(["T"], ["WeatherHandler calls OPENWEATHER_API_KEY and build-package.yaml twice. WeatherHandler"])
    assert got[:2] == ["T", "WeatherHandler"]
    assert "OPENWEATHER_API_KEY" in got
    assert "build-package.yaml" in got
