import io, wave
import numpy as np
from voice_service.wav import encode_wav, pcm16, wav_seconds
def test_header_and_samples():
    b = encode_wav(np.array([0.0, 1.0, -1.0, 2.0, -2.0, 0.5], dtype=np.float32), 24000)
    w = wave.open(io.BytesIO(b))
    assert (b[:4], b[8:12], w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) == (b"RIFF", b"WAVE", 1, 2, 24000, 6)
    assert list(np.frombuffer(w.readframes(6), "<i2")) == [0, 32767, -32767, 32767, -32767, 16384]
    assert wav_seconds(36000, 24000) == 1.5

def test_pcm16_matches_wav_frames():
    x = np.array([0.0, 1.0, -1.0, 2.0, 0.5], dtype=np.float32); w = wave.open(io.BytesIO(encode_wav(x, 24000)))
    assert pcm16(x) == w.readframes(5)
