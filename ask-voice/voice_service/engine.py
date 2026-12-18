import threading
from typing import Iterator

import numpy as np

MODEL_ID = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"


class StubEngine:
    rate = 24000

    def __init__(self):
        self.calls = []
        self.fail = False
        self.parts = 2
        self.chunks = None
        self.closed = False
        self.fail_after: int | None = None
        self.hold: threading.Event | None = None
        self.loaded = False

    def load(self):
        self.loaded = True

    def render(self, text, voice, instruct):
        self.calls.append((text, voice.name, instruct))
        if self.hold is not None:
            self.hold.wait()
        if self.fail:
            raise RuntimeError("stub engine failure")
        return np.zeros(len(text) * 240, dtype=np.float32), self.rate

    def stream(self, text, voice, instruct):
        self.calls.append((text, voice.name, instruct))
        if self.hold is not None:
            self.hold.wait()
        if self.fail:
            raise RuntimeError("stub engine failure")
        parts = self.chunks if self.chunks is not None else np.array_split(np.zeros(len(text) * 240, np.float32), self.parts)
        try:
            for i, part in enumerate(parts):
                if self.fail_after is not None and i == self.fail_after:
                    raise RuntimeError("stub engine failure")
                yield part, self.rate
        finally:
            self.closed = True


class QwenEngine:
    def __init__(self, revision, env):
        self.revision = revision
        self.env = env
        self.model = None

    def load(self):
        from pathlib import Path

        if self.env.get("HF_HUB_CACHE"):
            cache = Path(self.env["HF_HUB_CACHE"])
        else:
            cache = Path(self.env["HF_HOME"]) / "hub"
        ref = cache / "models--Qwen--Qwen3-TTS-12Hz-1.7B-Base" / "refs" / "main"
        if not ref.is_file() or ref.read_text().strip() != self.revision:
            raise RuntimeError("model revision mismatch")
        from faster_qwen3_tts import FasterQwen3TTS

        self.model = FasterQwen3TTS.from_pretrained(MODEL_ID, device="cuda", local_files_only=True)
        self.model.warmup()

    def stream(self, text, voice, instruct) -> Iterator[tuple[np.ndarray, int]]:
        for item in self.model.generate_voice_clone_streaming(
            text=text, language="English", ref_audio=str(voice.ref_wav),
            ref_text=voice.ref_text, instruct=instruct,
        ):
            yield np.asarray(item[0]).reshape(-1), int(item[1])

    def render(self, text, voice, instruct):
        chunks, sr = [], None
        for audio, sr in self.stream(text, voice, instruct):
            chunks.append(audio)
        return np.concatenate(chunks), sr
