from ask_service.config import from_env


def test_defaults():
    s = from_env({})
    assert (str(s.data_dir), s.gemma_url, s.gemma_model, s.widget_version, s.second_image, s.stt) == (
        "/data", "http://127.0.0.1:8000/v1", "gemma4", "1", True, "whisper")


def test_overrides():
    s = from_env({"ASK_SECOND_IMAGE": "0", "ASK_WIDGET_VERSION": "7", "ASK_STT": "off"})
    assert (s.second_image, s.widget_version, s.stt) == (False, "7", "off")
