import json
import shutil

import pytest
from PIL import Image

from ask_service.packs import PackError, PartBlock, load_pack, load_packs


def test_load_and_sources(built_pack, P):
    assert P.slide("s5").stages[1].image == built_pack / "img/s5-2.jpg"
    assert P.slide("nope") is None
    assert P.slide(None) is None
    assert P.no_ask() == ["s18"]
    SRC = ("[part4/s0a] Slide 1: The Deployment Stack\nStack text\n\n"
           "[part4/s5] Slide 2: The Build Agent's Pipeline\n(stage 1)\nParse text\n(stage 2)\nWrap Prompt text")
    assert P.sources(True) == SRC + "\n\n[part4/s18] Slide 3: Assessment\nPass threshold: 11/15."
    assert P.sources(False) == SRC


def test_part_block(P):
    b = PartBlock(P, False)
    assert b.text() == "=== Module 4 (part4) ===\n\n" + P.sources(False) and b.module == "part4"
    assert b.slide("s18") is None and PartBlock(P, True).slide("s18") is not None and b.slide("zz") is None


def test_terms(built_pack):
    assert load_pack(built_pack).terms == ()
    (built_pack / "terms.txt").write_text("Decompose\n\n# note\nWeatherHandler\n")
    assert load_pack(built_pack).terms == ("Decompose", "WeatherHandler")


def test_missing_image(built_pack):
    (built_pack / "img/s5-2.jpg").unlink()
    with pytest.raises(PackError):
        load_pack(built_pack)


def test_load_packs(built_pack, tmp_path):
    assert list(load_packs(built_pack.parent)) == ["part4"]
    assert load_packs(tmp_path / "missing") == {}


@pytest.mark.parametrize("edit", [
    lambda d: d["slides"][0].update(ask="false"),
    lambda d: d["slides"][0].update(id=None),
    lambda d: d["slides"][0].update(number=2.7),
    lambda d: d["slides"][0].update(number=True),
    lambda d: d["slides"][0].update(stages=[]),
    lambda d: d["slides"][0]["stages"][0].update(n="1"),
    lambda d: d.update(slides={}),
    lambda d: d.update(title=5),
    lambda d: d.update(aliases="x"),
    lambda d: d.update(aliases=[1]),
])
def test_bad_field_types(built_pack, edit):
    data = json.loads((built_pack / "pack.json").read_text())
    edit(data)
    (built_pack / "pack.json").write_text(json.dumps(data))
    with pytest.raises(PackError):
        load_pack(built_pack)


def test_title_aliases_tiles(built_pack, P):
    assert (P.title, P.aliases, P.heading, P.max_tiles) == ("", (), "Module 4", 1)
    data = json.loads((built_pack / "pack.json").read_text()); data.update(title="T", aliases=["Module 4x"])
    (built_pack / "pack.json").write_text(json.dumps(data))
    Image.new("RGB", (1440, 1620)).save(built_pack / "img/s5-2.jpg", "JPEG")
    p = load_pack(built_pack)
    assert (p.heading, p.aliases, p.slide("s5").stages[1].tiles, p.max_tiles) == ("Module 4: T", ("Module 4x",), 2, 2)
    Image.new("RGB", (1440, 1700)).save(built_pack / "img/s5-2.jpg", "JPEG")
    assert load_pack(built_pack).slide("s5").stages[1].tiles == 3


def test_module_must_match_folder(built_pack, tmp_path):
    shutil.copytree(built_pack, tmp_path / "other" / "part9")
    with pytest.raises(PackError, match="part9"):
        load_packs(tmp_path / "other")
