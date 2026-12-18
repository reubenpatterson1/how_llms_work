import io
import wave

import numpy as np


def pcm16(samples) -> bytes:
    x = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    return np.round(x * 32767).astype("<i2").tobytes()


def encode_wav(samples, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm16(samples))
    return buf.getvalue()


def wav_seconds(n_frames: int, rate: int) -> float:
    return n_frames / rate
