import json

import pytest

from ask_service.packs import PackError, load_pack, load_packs


def test_load_and_sources(built_pack, P):
    assert P.slide("s5").stages[1].image == built_pack / "img/s5-2.jpg"
    assert P.slide("nope") is None
    assert P.slide(None) is None
    assert P.no_ask() == ["s18"]
    assert P.sources_text == (
        "[s0a] Slide 1: The Deployment Stack\nStack text\n\n"
        "[s5] Slide 2: The Build Agent's Pipeline\n(stage 1)\nParse text\n(stage 2)\nWrap Prompt text\n\n"
        "[s18] Slide 3: Assessment\nPass threshold: 11/15.")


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
])
def test_bad_field_types(built_pack, edit):
    data = json.loads((built_pack / "pack.json").read_text())
    edit(data)
    (built_pack / "pack.json").write_text(json.dumps(data))
    with pytest.raises(PackError):
        load_pack(built_pack)
