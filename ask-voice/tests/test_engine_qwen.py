import types
import numpy as np
from voice_service.engine import QwenEngine

class FakeModel:
    def __init__(self):
        self.kw = None

    def generate_voice_clone_streaming(self, **kw):
        self.kw = kw
        yield (np.array([0.1, 0.2], dtype=np.float32), 24000, {"t": 1.0})
        yield (np.array([0.3], dtype=np.float32), 24000, {"t": 2.0})

def test_render_reads_rate_from_item_1():
    engine = QwenEngine(revision="x", env={})
    engine.model = FakeModel()
    voice = types.SimpleNamespace(ref_wav="/x.wav", ref_text="t")
    samples, rate = engine.render("hi", voice, "style")
    assert rate == 24000 and isinstance(rate, int)
    assert samples.shape == (3,)
    assert np.allclose(samples, [0.1, 0.2, 0.3])
    assert engine.model.kw == dict(text="hi", language="English", ref_audio="/x.wav", ref_text="t", instruct="style")

def test_stream_yields_arrays_and_int_rate():
    engine = QwenEngine(revision="x", env={}); engine.model = FakeModel()
    items = list(engine.stream("hi", types.SimpleNamespace(ref_wav="/x.wav", ref_text="t"), "style"))
    assert [r for _, r in items] == [24000, 24000] and all(isinstance(r, int) for _, r in items)
    assert np.allclose(np.concatenate([a for a, _ in items]), [0.1, 0.2, 0.3])
