import os
import sys
import textwrap

import numpy as np
import pytest

from video_service.models import FakeModel, FlashHeadModel, make_model

FLASH_SRC = textwrap.dedent('''
    import os
    import numpy as np

    CALLS = []
    CWD = [os.getcwd()]


    class Video:
        def __init__(self, n):
            self.n = n

        def __getitem__(self, s):
            return Video(len(range(self.n)[s]))

        def cpu(self):
            return self

        def numpy(self):
            return self

        def astype(self, t):
            return np.zeros((self.n, 4, 4, 3), t)


    def get_infer_params():
        return {"sample_rate": 16000, "tgt_fps": 25, "cached_audio_duration": 2,
                "frame_num": 33, "motion_frames_num": 5}


    def get_pipeline(**kw):
        CALLS.append(("get_pipeline", kw))
        return "pipe"


    def get_base_data(pipeline, **kw):
        CALLS.append(("get_base_data", kw))


    def get_audio_embedding(pipeline, audio, start, end):
        CALLS.append(("emb", audio.copy(), start, end))
        return "emb"


    def run_pipeline(pipeline, emb):
        CALLS.append(("run_pipeline", emb))
        return Video(33)
''')

MODS = ("flash_head", "flash_head.inference")


@pytest.fixture
def repo_env(tmp_path):
    saved_path = list(sys.path)
    saved_mods = {m: sys.modules.get(m) for m in MODS}
    for m in MODS:
        sys.modules.pop(m, None)
    repo = tmp_path / "repo"
    (repo / "flash_head").mkdir(parents=True)
    (repo / "flash_head" / "__init__.py").write_text("")
    (repo / "flash_head" / "inference.py").write_text(FLASH_SRC)
    yield repo, {"FLASHHEAD_REPO": str(repo)}
    sys.path[:] = saved_path
    for m, v in saved_mods.items():
        if v is None:
            sys.modules.pop(m, None)
        else:
            sys.modules[m] = v


def test_flashhead_model_api_calls(repo_env):
    repo, env = repo_env
    cwd = os.getcwd()
    m = FlashHeadModel("lite", env)
    m.load()
    assert os.getcwd() == cwd
    mod = sys.modules["flash_head.inference"]
    assert mod.CWD[0] == str(repo)
    kw = mod.CALLS[0][1]
    assert mod.CALLS[0][0] == "get_pipeline"
    assert kw["world_size"] == 1 and kw["model_type"] == "lite"
    assert kw["ckpt_dir"] == str(repo / "models" / "SoulX-FlashHead-1_3B")
    assert kw["wav2vec_dir"] == str(repo / "models" / "wav2vec2-base-960h")
    assert m.fps == 25 and m.sample_rate == 16000
    assert m.slice_samples == 17920
    m.begin("src.png")
    assert mod.CALLS[1] == ("get_base_data", {
        "cond_image_path_or_dir": "src.png", "base_seed": 42, "use_face_crop": False})
    frames = m.render_slice(np.zeros(m.slice_samples, np.float32))
    assert frames.shape == (28, 4, 4, 3) and frames.dtype == np.uint8
    emb = [c for c in mod.CALLS if c[0] == "emb"][0]
    assert emb[1].shape == (32000,) and emb[2:] == (17, 50)


def test_begin_resets_audio_history(repo_env):
    _, env = repo_env
    m = FlashHeadModel("lite", env)
    m.load()
    mod = sys.modules["flash_head.inference"]
    m.begin("a")
    m.render_slice(np.ones(m.slice_samples, np.float32))
    m.begin("b")
    m.render_slice(np.zeros(m.slice_samples, np.float32))
    embs = [c for c in mod.CALLS if c[0] == "emb"]
    assert embs[0][1].sum() == pytest.approx(m.slice_samples)
    assert embs[1][1].sum() == 0


def test_flashhead_warm_renders_two_slices(repo_env):
    _, env = repo_env
    m = FlashHeadModel("lite", env)
    m.load()
    m.warm("src.png")
    mod = sys.modules["flash_head.inference"]
    assert len([c for c in mod.CALLS if c[0] == "run_pipeline"]) == 2


def test_flashhead_requires_repo():
    with pytest.raises(RuntimeError, match="FLASHHEAD_REPO is not set"):
        FlashHeadModel("lite", {})


def test_make_model_only_lite(repo_env):
    _, env = repo_env
    assert isinstance(make_model("flashhead-lite", env), FlashHeadModel)
    for name in ("flashhead-pro", "fake", "ditto"):
        with pytest.raises(ValueError, match=f"unknown VIDEO_MODEL {name}"):
            make_model(name, env)


def test_fake_model():
    m = FakeModel(fail_at=1)
    assert m.slice_samples == 28 * 16000 // 25
    m.begin("x")
    f = m.render_slice(np.zeros(m.slice_samples, np.float32))
    assert f.shape == (28, 48, 64, 3) and f.dtype == np.uint8
    with pytest.raises(RuntimeError, match="fake failure"):
        m.render_slice(np.zeros(m.slice_samples, np.float32))
    assert m.begins == 1 and m.slices == 2
