import json

import pytest
from PIL import Image

from build_pack import build_pack, main, split_stages, term_candidates
from conftest import make_captures


def test_split_single():
    assert split_stages("Title\nbody\n", 1) == ["Title\nbody"]


def test_split_marked():
    assert split_stages("--- stage 1 ---\nA\n--- stage 2 ---\nB\n", 2) == ["A", "B"]


def test_split_count_mismatch():
    with pytest.raises(ValueError):
        split_stages("--- stage 1 ---\nA\n", 2)


def test_build_pack(captures_dir, tmp_path):
    out = tmp_path / "part4"
    build_pack(captures_dir, out)
    data = json.loads((out / "pack.json").read_text())
    assert (data["module"], data["label"], data["commit"]) == ("part4", "Module 4", "abc123")
    assert (data["module"], data["label"], data["title"], data["aliases"]) == ("part4", "Module 4", "", [])
    assert [(s["id"], s["number"], s["ask"]) for s in data["slides"]] == [
        ("s0a", 1, True), ("s5", 2, True), ("s18", 3, False)]
    assert data["slides"][1]["stages"][1] == {"n": 2, "text": "Wrap Prompt text", "image": "img/s5-2.jpg"}
    im = Image.open(out / "img/s5-2.jpg")
    assert (im.width, im.height, im.mode) == (1440, 810, "RGB")
    assert (out / "terms.candidates.txt").read_text().splitlines()[0] == "The Deployment Stack"
    assert not (out / "terms.txt").exists()


def test_build_pack_rejects_unknown_no_ask_id(captures_dir, tmp_path):
    out = tmp_path / "part4"
    data = json.loads((captures_dir / "capture.json").read_text())
    data["no_ask"] = ["s18", "s99"]
    (captures_dir / "capture.json").write_text(json.dumps(data))
    with pytest.raises(ValueError, match="s99"):
        build_pack(captures_dir, out)
    assert not out.exists()


def test_build_pack_caps_height(tmp_path):
    cap = make_captures(tmp_path / "c", "part9", "Part 9", [("tall", "Tall", 1, "x")])
    Image.new("RGB", (1920, 3000)).save(cap / "tall" / "stage1.png")
    build_pack(cap, tmp_path / "a")
    assert Image.open(tmp_path / "a/img/tall-1.jpg").size == (1440, 1620)
    build_pack(cap, tmp_path / "b", max_height=4000)
    assert Image.open(tmp_path / "b/img/tall-1.jpg").size == (1440, 2250)


@pytest.mark.parametrize("field", ["module", "label"])
def test_build_pack_requires_module_and_label(captures_dir, tmp_path, field):
    data = json.loads((captures_dir / "capture.json").read_text()); del data[field]
    (captures_dir / "capture.json").write_text(json.dumps(data))
    with pytest.raises(ValueError, match=field):
        build_pack(captures_dir, tmp_path / "o")
    assert not (tmp_path / "o").exists()


def test_cli_has_no_metadata_flags(captures_dir, tmp_path):
    with pytest.raises(SystemExit):
        main(["--captures", str(captures_dir), "--out", str(tmp_path / "o"), "--module", "x"])


def test_term_candidates_finds_names():
    got = term_candidates(["T"], ["WeatherHandler calls OPENWEATHER_API_KEY and build-package.yaml twice. WeatherHandler"])
    assert got[:2] == ["T", "WeatherHandler"]
    assert "OPENWEATHER_API_KEY" in got
    assert "build-package.yaml" in got
