import threading

import numpy as np

MODEL_ID = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"


class StubEngine:
    rate = 24000

    def __init__(self):
        self.calls = []
        self.fail = False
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
