import sys
import types

import pytest

from ask_service.stt import (
    Heard,
    NoSpeech,
    OffTranscriber,
    SttError,
    TooLong,
    WhisperTranscriber,
    glossary,
)


@pytest.fixture
def fw(monkeypatch):
    mod = types.ModuleType("faster_whisper")
    mod.samples = 16000
    mod.segments = []
    mod.decode_error = False
    mod.load_error = False
    mod.loads = 0
    mod.model_args = None
    mod.model_kwargs = None
    mod.kwargs = None

    def decode_audio(file, sampling_rate=16000):
        if mod.decode_error:
            raise ValueError("bad audio")
        return [0.0] * mod.samples

    class Segment:
        def __init__(self, text):
            self.text = text

    class WhisperModel:
        def __init__(self, *args, **kwargs):
            if mod.load_error:
                raise RuntimeError("load failed")
            mod.loads += 1
            mod.model_args = args
            mod.model_kwargs = kwargs

        def transcribe(self, samples, **kwargs):
            mod.kwargs = kwargs
            return [Segment(t) for t in mod.segments], object()

    mod.decode_audio = decode_audio
    mod.WhisperModel = WhisperModel
    monkeypatch.setitem(sys.modules, "faster_whisper", mod)
    return mod


def test_glossary():
    assert glossary(["Decompose", "WeatherHandler"]) == "Glossary: Decompose, WeatherHandler."
    g = glossary(["x" * 100] * 20)
    assert glossary([]) == "" and len(g) <= 900 and g.endswith(".") and g.count("x" * 100) == 8


def test_transcribe_passes_settings(fw):
    fw.samples = 16000 * 6
    fw.segments = [" Why two", " waves? "]
    h = WhisperTranscriber().transcribe(b"abc", ["Decompose"])
    assert h == Heard("Why two waves?", 6.0)
    assert fw.kwargs == {"language": "en", "vad_filter": True, "beam_size": 5, "condition_on_previous_text": False, "initial_prompt": "Glossary: Decompose."}
    assert fw.model_args == ("large-v3-turbo",) and fw.model_kwargs["device"] == "cuda" and fw.model_kwargs["compute_type"] == "float16"


def test_no_terms_means_no_prompt(fw):
    fw.samples = 16000
    fw.segments = ["a"]
    WhisperTranscriber().transcribe(b"a", [])
    assert fw.kwargs["initial_prompt"] is None


def test_no_speech(fw):
    fw.samples = 16000
    fw.segments = []
    with pytest.raises(NoSpeech):
        WhisperTranscriber().transcribe(b"abc", [])


def test_too_long(fw):
    fw.samples = int(16000 * 35.5)
    with pytest.raises(TooLong):
        WhisperTranscriber().transcribe(b"abc", [])


def test_bad_audio(fw):
    fw.decode_error = True
    with pytest.raises(SttError):
        WhisperTranscriber().transcribe(b"zz", [])


def test_model_loaded_once(fw):
    fw.samples = 16000
    fw.segments = ["a"]
    t = WhisperTranscriber()
    t.warm()
    t.transcribe(b"a", [])
    t.transcribe(b"a", [])
    assert fw.loads == 1


def test_warm_never_raises(fw):
    fw.load_error = True
    WhisperTranscriber().warm()


def test_off():
    OffTranscriber().warm()
    with pytest.raises(SttError):
        OffTranscriber().transcribe(b"a", [])
