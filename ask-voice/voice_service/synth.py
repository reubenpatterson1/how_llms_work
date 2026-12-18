import re
from typing import Callable, Mapping

import numpy as np

from .pronounce import respell
from .registry import STYLES, Voice
from .wav import encode_wav, wav_seconds


def check_gpu(env: Mapping[str, str], device_count: Callable[[], int]) -> None:
    if not re.fullmatch(r"\d+", env.get("CUDA_VISIBLE_DEVICES", "")):
        raise RuntimeError("CUDA_VISIBLE_DEVICES must be exactly one numeric GPU index")
    if device_count() != 1:
        raise RuntimeError("exactly one visible GPU is required")


def render_samples(engine, voice: Voice, text: str, style: str) -> tuple[np.ndarray, int]:
    samples, rate = engine.render(respell(text), voice, STYLES[style])
    return samples, rate


def synthesize(engine, voice: Voice, text: str, style: str) -> tuple[bytes, float]:
    samples, rate = render_samples(engine, voice, text, style)
    return encode_wav(samples, rate), wav_seconds(len(samples), rate)
