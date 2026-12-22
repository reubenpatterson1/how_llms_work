from pathlib import Path

import pytest

from ask_service.config import Settings, from_env


def test_defaults():
    s = from_env({})
    assert (str(s.data_dir), s.gemma_url, s.gemma_model, s.widget_version, s.second_image, s.stt) == (
        "/data", "http://127.0.0.1:8000/v1", "gemma4", "1", True, "whisper")


def test_overrides():
    s = from_env({"ASK_SECOND_IMAGE": "0", "ASK_WIDGET_VERSION": "7", "ASK_STT": "off"})
    assert (s.second_image, s.widget_version, s.stt) == (False, "7", "off")


def test_new_defaults():
    s = from_env({})
    assert (s.router, s.router_timeout, s.general, s.context_tokens, s.chars_per_token, s.image_tokens) == (True, 3.0, True, 32768, 3.2, 1600)
    d = Settings(data_dir=Path("/d"), gemma_url="u", gemma_model="m", widget_version="1", second_image=True, stt="off")
    assert (d.router, d.router_timeout, d.general, d.context_tokens, d.chars_per_token, d.image_tokens) == (True, 3.0, True, 32768, 3.2, 1600)


def test_new_overrides():
    s = from_env({"ASK_ROUTER": "0", "ASK_ROUTER_TIMEOUT": "2.5", "ASK_GENERAL": "0", "ASK_CONTEXT_TOKENS": "24576",
                  "ASK_CHARS_PER_TOKEN": "2.9", "ASK_IMAGE_TOKENS": "1200"})
    assert (s.router, s.router_timeout, s.general, s.context_tokens, s.chars_per_token, s.image_tokens) == (False, 2.5, False, 24576, 2.9, 1200)


@pytest.mark.parametrize("env", [{"ASK_ROUTER": "yes"}, {"ASK_GENERAL": "2"}, {"ASK_ROUTER_TIMEOUT": "0"},
                                 {"ASK_ROUTER_TIMEOUT": "-1"}, {"ASK_ROUTER_TIMEOUT": "nan"}, {"ASK_ROUTER_TIMEOUT": "inf"}, {"ASK_ROUTER_TIMEOUT": "x"}, {"ASK_CONTEXT_TOKENS": "32k"},
                                 {"ASK_CHARS_PER_TOKEN": "abc"}, {"ASK_IMAGE_TOKENS": "1.5"}])
def test_bad_values_raise(env):
    with pytest.raises(ValueError):
        from_env(env)


def test_voice_settings():
    s = from_env({}); assert (s.voice, s.voice_url, s.voice_judge) == ("0", "", False)
    s = from_env({"ASK_VOICE": "owner", "ASK_VOICE_URL": " https://10.0.0.5:8450 ", "ASK_VOICE_JUDGE": "1", "ASK_WIDGET_VERSION": "3"})
    assert (s.voice, s.voice_url, s.voice_judge, s.widget_version) == ("owner", "https://10.0.0.5:8450", True, "3")
    d = Settings(data_dir=Path("/d"), gemma_url="u", gemma_model="m", widget_version="1", second_image=True, stt="off")
    assert (d.voice, d.voice_url, d.voice_judge) == ("0", "", False)


@pytest.mark.parametrize("env", [{"ASK_VOICE_JUDGE": "x"}])
def test_bad_voice_values_raise(env):
    with pytest.raises(ValueError): from_env(env)


@pytest.mark.parametrize("bad", ["2", "yes", "OWNER", "secretvalue"])
def test_bad_ask_voice_is_off_and_value_not_logged(bad, caplog):
    with caplog.at_level("WARNING"):
        assert from_env({"ASK_VOICE": bad}).voice == "0"
    assert "ASK_VOICE" in caplog.text and "invalid value" in caplog.text and bad not in caplog.text


def test_video_settings():
    s = from_env({}); assert (s.video, s.video_url) == ("0", "")
    s = from_env({"ASK_VIDEO": "owner", "ASK_VIDEO_URL": " https://video.test:8460 \n"})
    assert (s.video, s.video_url) == ("owner", "https://video.test:8460")
    assert from_env({"ASK_VIDEO": "1"}).video == "1"
    assert from_env({"ASK_VIDEO_URL": "http://video.test:8460"}).video_url == "http://video.test:8460"  # R41
    d = Settings(data_dir=Path("/d"), gemma_url="u", gemma_model="m", widget_version="1", second_image=True, stt="off")
    assert (d.video, d.video_url) == ("0", "")


@pytest.mark.parametrize("bad", ["2", "yes", "OWNER", "", " 1", "secretvalue"])
def test_bad_ask_video_is_off_and_value_not_logged(bad, caplog):
    with caplog.at_level("WARNING"):
        s = from_env({"ASK_VIDEO": bad, "ASK_VOICE": "owner"})
    assert (s.video, s.voice) == ("0", "owner")
    assert caplog.messages == ["ASK_VIDEO invalid value; video is off"]
