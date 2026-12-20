"""Model-adapter seam: the Model protocol, a test double and FlashHead Lite."""
import os
import sys
from collections import deque
from typing import Mapping, Optional, Protocol

import numpy as np


class Model(Protocol):
    fps: int
    sample_rate: int
    slice_samples: int

    def load(self) -> None: ...

    def warm(self, source_path: str) -> None: ...

    def begin(self, source_path: str) -> None: ...

    def render_slice(self, samples):
        """float32 mono at sample_rate, len == slice_samples -> uint8 (n, H, W, 3)."""


class FakeModel:
    def __init__(self, fps=25, sample_rate=16000, frames_per_slice=28, size=(48, 64),
                 fail_at: Optional[int] = None):
        self.fps = fps
        self.sample_rate = sample_rate
        self.frames_per_slice = frames_per_slice
        self.size = size
        self.fail_at = fail_at
        self.slice_samples = frames_per_slice * sample_rate // fps
        self.begins = 0
        self.slices = 0

    def load(self):
        pass

    def warm(self, source_path):
        self.begin(source_path)

    def begin(self, source_path):
        self.begins += 1

    def render_slice(self, samples):
        idx = self.slices
        self.slices += 1
        if self.fail_at is not None and idx == self.fail_at:
            raise RuntimeError("fake failure")
        h, w = self.size
        n = self.frames_per_slice
        ramp = np.linspace(0, 255, w, dtype=np.float32)[None, None, :, None]
        shade = (np.arange(n, dtype=np.float32)[:, None, None, None] * 9 + idx * 40) % 256
        frames = np.broadcast_to((ramp + shade) % 256, (n, h, w, 3))
        return frames.astype(np.uint8)


class FlashHeadModel:
    def __init__(self, model_type: str, env: Mapping[str, str]):
        self.model_type = model_type
        repo = env.get("FLASHHEAD_REPO")
        if not repo:
            raise RuntimeError("FLASHHEAD_REPO is not set")
        self.repo = repo
        self.ckpt = env.get("FLASHHEAD_CKPT",
                            os.path.join(repo, "models", "SoulX-FlashHead-1_3B"))
        self.w2v = env.get("FLASHHEAD_WAV2VEC",
                           os.path.join(repo, "models", "wav2vec2-base-960h"))
        self.fps = 25
        self.sample_rate = 16000
        self.slice_samples = 0

    def load(self):
        sys.path.insert(0, self.repo)
        # upstream reads its YAML relative to cwd at import
        prev = os.getcwd()
        os.chdir(self.repo)
        try:
            from flash_head import inference
        finally:
            os.chdir(prev)
        self.inf = inference
        self.pipeline = inference.get_pipeline(
            world_size=1, ckpt_dir=self.ckpt, model_type=self.model_type,
            wav2vec_dir=self.w2v)
        p = inference.get_infer_params()
        self.fps = int(p["tgt_fps"])
        self.sample_rate = p["sample_rate"]
        self.cached_audio_duration = p["cached_audio_duration"]
        self.frame_num = p["frame_num"]
        self.motion_frames_num = p["motion_frames_num"]
        self.slice_samples = (self.frame_num - self.motion_frames_num) * self.sample_rate // self.fps

    def begin(self, source_path):
        self.inf.get_base_data(self.pipeline, cond_image_path_or_dir=source_path,
                               base_seed=42, use_face_crop=False)
        size = self.sample_rate * self.cached_audio_duration
        self.dq = deque([0.0] * size, maxlen=size)

    def render_slice(self, samples):
        self.dq.extend(samples.tolist())
        end_idx = self.cached_audio_duration * self.fps
        emb = self.inf.get_audio_embedding(self.pipeline, np.array(self.dq),
                                           end_idx - self.frame_num, end_idx)
        video = self.inf.run_pipeline(self.pipeline, emb)[self.motion_frames_num:]
        return video.cpu().numpy().astype(np.uint8)

    def warm(self, source_path):
        self.begin(source_path)
        zeros = np.zeros(self.slice_samples, np.float32)
        self.render_slice(zeros)
        self.render_slice(zeros)


MODELS = {"flashhead-lite": lambda env: FlashHeadModel("lite", env)}


def make_model(name: str, env) -> Model:
    if name not in MODELS:
        raise ValueError(f"unknown VIDEO_MODEL {name}")
    return MODELS[name](env)
