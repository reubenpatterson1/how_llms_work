import logging
import shutil
from dataclasses import replace

import pytest

from ask_service.packs import PartBlock
from ask_service.prompt import rules_text
from ask_service.router import build_index
from ask_service.runtime import Packless, build_runtime, estimate_tokens, load_packless, load_runtime
from conftest import RULES


def test_estimate_tokens(settings):
    assert estimate_tokens(settings, 3200, 320, [1, 2]) == 1000 + 100 + 3 * 1600 + 656
    assert estimate_tokens(settings, 3201, 1, []) == 1001 + 1 + 656


def test_systems_variants(runtime2):
    orders = [("part3",), ("part4",), ("part3", "part4"), ("part4", "part3")]
    assert set(runtime2.systems) == {(f, o) for f in (True, False) for o in orders}


def test_every_single_is_prefix_of_its_pairs(runtime2):
    for (f, parts), s in runtime2.systems.items():
        if len(parts) == 2:
            assert s.startswith(runtime2.systems[(f, parts[:1])])


def test_no_ask_only_in_first_block_when_flagged(runtime2):
    assert "Pass threshold" in runtime2.system(True, ("part4",))
    assert "Pass threshold" not in runtime2.system(False, ("part4",))
    assert "Pass threshold" not in runtime2.system(True, ("part3", "part4"))
    assert "10 questions." in runtime2.system(True, ("part3", "part4"))
    assert "10 questions." not in runtime2.system(True, ("part4", "part3"))


def test_home_blocks_index(runtime2, P, P3):
    assert (runtime2.home("part4"), runtime2.home("part5")) == ("part4", "part4")
    assert runtime2.blocks(True, ("part4", "part3")) == (PartBlock(P, True), PartBlock(P3, False))
    assert runtime2.index == build_index({"part3": P3, "part4": P})
    assert runtime2.rules == rules_text(RULES, True)


def test_load_packless(tmp_path, P, caplog):
    f = tmp_path / "packless.json"
    f.write_text('{"part5": {"label": "Part 5", "title": "Testing & CI/CD with LLMs", "fallback": "part4", "no_ask": ["quiz"]}}')
    assert load_packless(f, {"part4": P}) == {"part5": Packless("part5", "Part 5", "Testing & CI/CD with LLMs", "part4", ("quiz",))}
    assert load_packless(tmp_path / "missing.json", {"part4": P}) == {}
    f.write_text('{"part4": {"label": "Part 4", "fallback": "part4"}}')
    assert load_packless(f, {"part4": P}) == {} and any("pack wins" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("text", ['[]', 'nope', '{"part5": {"label": "P", "fallback": "part9"}}', '{"part5": {"label": 5, "fallback": "part4"}}',
    '{"part5": {"label": "P", "fallback": "part4", "no_ask": "quiz"}}', '{"part5": {"label": "P", "fallback": "part4", "x": 1}}',
    '{"part5": {"fallback": "part4"}}'])
def test_load_packless_rejects(tmp_path, P, text):
    (tmp_path / "p.json").write_text(text)
    with pytest.raises(RuntimeError):
        load_packless(tmp_path / "p.json", {"part4": P})


def test_build_runtime_checks(settings, P):
    with pytest.raises(RuntimeError):
        build_runtime(settings, "Rules for {label}.", (), {"part4": P}, {})
    with pytest.raises(RuntimeError, match="part4"):
        build_runtime(replace(settings, context_tokens=1000), RULES, (), {"part4": P}, {})


@pytest.mark.parametrize("field", ["chars_per_token", "context_tokens", "image_tokens"])
@pytest.mark.parametrize("value", [0, -1])
def test_build_runtime_rejects_non_positive_settings(settings, P, field, value):
    with pytest.raises(RuntimeError, match=field):
        build_runtime(replace(settings, **{field: value}), RULES, (), {"part4": P}, {})


def test_load_runtime(tmp_path, built_pack, built_pack3, settings, caplog):
    data = settings.data_dir
    shutil.copytree(built_pack.parent, data / "packs")
    with pytest.raises(RuntimeError, match="rules.txt is missing"):
        load_runtime(settings)
    (data / "rules.txt").write_text(RULES)
    with caplog.at_level(logging.INFO, logger="ask_service"):
        rt = load_runtime(settings)
    assert rt.canaries == () and any("canaries.txt is missing or empty: the rules-leak check is OFF" in r.getMessage() for r in caplog.records)
    (data / "canaries.txt").write_text("A\n\n  B  \n")
    (data / "packless.json").write_text('{"part5": {"label": "Part 5", "fallback": "part4", "no_ask": ["quiz"]}}')
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="ask_service"):
        rt = load_runtime(settings)
    assert rt.canaries == ("A", "B") and set(rt.packless) == {"part5"}
    msg = " ".join(r.getMessage() for r in caplog.records)
    assert "loaded 2 packs" in msg and "1 packless" in msg


@pytest.mark.parametrize("field", ["chars_per_token", "context_tokens", "image_tokens"])
@pytest.mark.parametrize("value", [float("nan"), float("inf")])
def test_build_runtime_rejects_non_finite_settings(settings, P, field, value):
    with pytest.raises(RuntimeError, match=field):
        build_runtime(replace(settings, **{field: value}), RULES, (), {"part4": P}, {})
