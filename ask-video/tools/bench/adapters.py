# Note: prepare() holds the once-per-identity setup()/get_base_data work and runs
# before the barrier; first_frame_ms is measured from after prepare().
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from collections import deque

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

    def prepare(self, wav_path, source_path, out_path):
        pass

    def render(self, wav_path, source_path, gate, on_frame, out_path):
        if self.fail == "hang":
            self.sleep(3600)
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


def ditto_windows(n16, chunksize=(3, 5, 2)):
    pre = chunksize[0] * 640
    split = int(sum(chunksize) * 0.04 * 16000) + 80
    step = chunksize[1] * 640
    return [(i, i + split, min(max(0, i + split - pre), n16) / 16000)
            for i in range(0, n16 + pre, step)]


def _need_env(name):
    value = os.environ.get(name)
    if not value or not os.path.exists(value):
        raise SkipRun(f"missing {name}")
    return value


def _silence_wav(path, rate, seconds=2):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * (rate * seconds))


def _mux(video_path, wav_path, out_path):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(video_path),
                    "-i", str(wav_path), "-map", "0:v", "-map", "1:a",
                    "-c:v", "copy", "-c:a", "aac", str(out_path)], check=True)


def _remove(path):
    if os.path.exists(path):
        os.remove(path)


class _FrameTap:
    def __init__(self, writer, on_frame, limit):
        self.writer = writer
        self.on_frame = on_frame
        self.limit = limit
        self.count = 0

    def __call__(self, img, fmt="rgb"):
        if self.count < self.limit:
            self.count += 1
            self.on_frame()
        return self.writer(img, fmt)

    def close(self):
        return self.writer.close()


class DittoAdapter:
    fps = 25

    def __init__(self, variant, online):
        self.online = online
        self.repo = _need_env("DITTO_REPO")
        tag = "TRT" if variant == "trt" else "PT"
        self.data_root = _need_env(f"DITTO_DATA_ROOT_{tag}")
        self.cfg = _need_env(f"DITTO_CFG_{tag}_ONLINE" if online
                             else f"DITTO_CFG_{tag}")

    def load(self):
        sys.path.insert(0, self.repo)
        import librosa
        self.librosa = librosa
        if self.online:
            from stream_pipeline_online import StreamSDK
        else:
            from stream_pipeline_offline import StreamSDK
        self.scratch = tempfile.mkdtemp(prefix="bench-ditto-")
        self.sdk = StreamSDK(self.cfg, self.data_root)

    def warm(self, source_path):
        silence = os.path.join(self.scratch, "silence.wav")
        _silence_wav(silence, 16000)
        self.prepare(silence, source_path, None)
        self.render(silence, source_path, None, lambda: None, None)

    def prepare(self, wav_path, source_path, out_path):
        self.discard = os.path.join(self.scratch, "discard.mp4")
        self.sdk.setup(source_path, out_path or self.discard)

    def render(self, wav_path, source_path, gate, on_frame, out_path):
        import numpy as np
        sdk = self.sdk
        discard = self.discard
        try:
            audio, _ = self.librosa.core.load(wav_path, sr=16000)
            if sdk.online_mode != self.online:
                raise RuntimeError(
                    f"ditto cfg online_mode={sdk.online_mode} but adapter "
                    f"online={self.online}; wrong cfg pkl")
            limit = math.ceil(round(len(audio) / 16000 * 25, 9))
            tap = _FrameTap(sdk.writer, on_frame, limit)
            sdk.writer = tap
            sdk.setup_Nd(N_d=limit, fade_in=-1, fade_out=-1, ctrl_info={})
            if self.online:
                pre = 3 * 640
                padded = np.concatenate([np.zeros(pre, np.float32), audio])
                for i, end, media_end_s in ditto_windows(len(audio)):
                    if sdk.stop_event.is_set():
                        break
                    if gate is not None:
                        gate(media_end_s)
                    chunk = padded[i:end]
                    if len(chunk) < end - i:
                        chunk = np.pad(chunk, (0, end - i - len(chunk)))
                    sdk.run_chunk(chunk, (3, 5, 2))
            else:
                sdk.audio2motion_queue.put(sdk.wav2feat.wav2feat(audio))
        except BaseException:
            sdk.stop_event.set()
            _remove(sdk.tmp_output_path)
            _remove(discard)
            raise
        try:
            if sdk.stop_event.is_set():
                raise RuntimeError(
                    f"ditto worker failed: {getattr(sdk, 'worker_exception', None)!r}")
            sdk.close()
            if out_path:
                _mux(sdk.tmp_output_path, wav_path, out_path)
        finally:
            _remove(sdk.tmp_output_path)
            _remove(discard)
        if tap.count == 0:
            raise RuntimeError("ditto produced no frames")
        return tap.count


class FlashHeadAdapter:
    fps = 25

    def __init__(self, model_type):
        self.model_type = model_type
        self.repo = _need_env("FLASHHEAD_REPO")
        self.ckpt = os.environ.get(
            "FLASHHEAD_CKPT",
            os.path.join(self.repo, "models", "SoulX-FlashHead-1_3B"))
        self.w2v = os.environ.get(
            "FLASHHEAD_WAV2VEC",
            os.path.join(self.repo, "models", "wav2vec2-base-960h"))
        for name, path in (("FLASHHEAD_CKPT", self.ckpt),
                           ("FLASHHEAD_WAV2VEC", self.w2v)):
            if not os.path.exists(path):
                raise SkipRun(f"missing {name}")

    def load(self):
        sys.path.insert(0, self.repo)
        import numpy as np
        import librosa
        # upstream opens flash_head/configs/infer_params.yaml relative to cwd at import
        prev = os.getcwd()
        os.chdir(self.repo)
        try:
            from flash_head import inference
        finally:
            os.chdir(prev)
        self.np = np
        self.librosa = librosa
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
        self.scratch = tempfile.mkdtemp(prefix="bench-flashhead-")

    def warm(self, source_path):
        silence = os.path.join(self.scratch, "silence.wav")
        _silence_wav(silence, self.sample_rate)
        self.prepare(silence, source_path, None)
        self.render(silence, source_path, None, lambda: None, None)

    def prepare(self, wav_path, source_path, out_path):
        self.inf.get_base_data(self.pipeline, cond_image_path_or_dir=source_path,
                               base_seed=42, use_face_crop=False)

    def render(self, wav_path, source_path, gate, on_frame, out_path):
        np, inf, fps, sr = self.np, self.inf, self.fps, self.sample_rate
        audio, _ = self.librosa.load(wav_path, sr=sr, mono=True)
        clip_s = len(audio) / sr
        slice_samples = (self.frame_num - self.motion_frames_num) * sr // fps
        n_slices = -(-len(audio) // slice_samples)
        audio = np.pad(audio, (0, n_slices * slice_samples - len(audio)))
        size = sr * self.cached_audio_duration
        dq = deque([0.0] * size, maxlen=size)
        end_idx = self.cached_audio_duration * fps
        start_idx = end_idx - self.frame_num
        limit = math.ceil(round(clip_s * fps, 9))
        count = 0
        writer = tmp_mp4 = None
        if out_path:
            import imageio
            tmp_mp4 = os.path.join(self.scratch, "render.mp4")
            writer = imageio.get_writer(tmp_mp4, fps=fps, codec="libx264",
                                        macro_block_size=1)
        try:
            for j in range(n_slices):
                if gate is not None:
                    gate(min((j + 1) * slice_samples / sr, clip_s))
                dq.extend(audio[j * slice_samples:(j + 1) * slice_samples].tolist())
                emb = inf.get_audio_embedding(self.pipeline, np.array(dq),
                                              start_idx, end_idx)
                video = inf.run_pipeline(self.pipeline, emb)[self.motion_frames_num:]
                frames = video.cpu().numpy().astype(np.uint8)
                for frame in frames:
                    if count >= limit:
                        break
                    count += 1
                    on_frame()
                    if writer is not None:
                        writer.append_data(frame)
        finally:
            if writer is not None:
                writer.close()
        try:
            if out_path and count:
                _mux(tmp_mp4, wav_path, out_path)
        finally:
            if tmp_mp4:
                _remove(tmp_mp4)
        if count == 0:
            raise RuntimeError("flashhead produced no frames")
        return count


def make_adapter(model, variant, mode, slot):
    pair = (model, variant)
    if pair == ("fake", "fake"):
        return FakeAdapter(slot)
    if pair in (("ditto", "trt"), ("ditto", "pytorch")):
        return DittoAdapter(variant, mode == "online")
    if pair in (("flashhead", "lite"), ("flashhead", "pro")):
        return FlashHeadAdapter(variant)
    raise ValueError(f"unknown model/variant {model}/{variant}")
