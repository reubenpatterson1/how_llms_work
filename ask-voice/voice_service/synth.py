import re
from typing import Callable, Iterator, Mapping

import numpy as np

from .pronounce import respell
from .registry import STYLES, Voice
from .wav import encode_wav, pcm16, wav_seconds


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


def stream_pcm(engine, voice: Voice, text: str, style: str) -> tuple[int, Iterator[bytes]]:
    it = engine.stream(respell(text), voice, STYLES[style])
    try:
        first = next(it)
        while not len(first[0]):
            first = next(it)
    except StopIteration:
        raise RuntimeError("no audio")

    def gen():
        try:
            yield pcm16(first[0])
            for a, _ in it:
                if len(a):
                    yield pcm16(a)
        finally:
            it.close()

    return first[1], gen()
