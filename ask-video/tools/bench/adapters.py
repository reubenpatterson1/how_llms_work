import math
import os
import time

from common import wav_info


class SkipRun(Exception):
    pass


class FakeAdapter:
    fps = 25

    def __init__(self, slot, speed=None, fail=None, sleep=time.sleep):
        self.slot = slot
        self.speed = (float(os.environ.get("BENCH_FAKE_SPEED", "2.0"))
                      if speed is None else speed)
        self.fail = os.environ.get("BENCH_FAKE_FAIL", "") if fail is None else fail
        self.sleep = sleep

    def load(self):
        if self.fail == "load":
            raise RuntimeError("fake failure")

    def warm(self, source_path):
        pass

    def render(self, wav_path, source_path, gate, on_frame, out_path):
        if self.fail in ("render", f"render:{self.slot}"):
            raise RuntimeError("fake failure")
        clip_s = wav_info(wav_path)[2]
        n = math.ceil(round(clip_s * self.fps, 9))
        for k in range(n):
            if gate is not None:
                gate(min((k + 1) / self.fps, clip_s))
            self.sleep(1 / (self.fps * self.speed))
            on_frame()
        return n


def make_adapter(model, variant, mode, slot):
    pair = (model, variant)
    if pair == ("fake", "fake"):
        return FakeAdapter(slot)
    if pair in (("ditto", "trt"), ("ditto", "pytorch"),
                ("flashhead", "lite"), ("flashhead", "pro")):
        raise SkipRun("not built")
    raise ValueError(f"unknown model/variant {model}/{variant}")
