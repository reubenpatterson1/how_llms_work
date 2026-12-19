import os
import sys
import textwrap

import numpy as np
import pytest

import adapters
from adapters import SkipRun, ditto_windows, make_adapter

STREAM_SDK_SRC = textwrap.dedent('''
    CALLS = []


    class W:
        def __init__(self):
            self.frames = []

        def __call__(self, img, fmt="rgb"):
            self.frames.append(img)

        def close(self):
            CALLS.append(("writer.close",))


    class Q:
        def __init__(self, sdk):
            self.sdk = sdk

        def put(self, x):
            CALLS.append(("put", x))
            self.sdk.emit(5)


    class Wav2Feat:
        OUT = object()

        def wav2feat(self, audio):
            CALLS.append(("wav2feat", len(audio)))
            return Wav2Feat.OUT


    class StreamSDK:
        def __init__(self, cfg, data_root):
            CALLS.append(("init", cfg, data_root))
            self.audio2motion_queue = Q(self)
            self.wav2feat = Wav2Feat()

        def emit(self, n):
            for _ in range(n):
                self.writer(object())

        def setup(self, source, output):
            CALLS.append(("setup", source, output))
            self.writer = W()
            self.tmp_output_path = output + ".tmp.mp4"
            open(self.tmp_output_path, "wb").close()

        def setup_Nd(self, **kw):
            CALLS.append(("setup_Nd", kw))

        def run_chunk(self, chunk, chunksize):
            CALLS.append(("run_chunk", len(chunk), tuple(chunksize)))
            self.emit(5)

        def close(self):
            CALLS.append(("close",))
''')

FLASH_SRC = textwrap.dedent('''
    import numpy as np

    CALLS = []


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
        CALLS.append(("emb", len(audio), start, end))
        return "emb"


    def run_pipeline(pipeline, emb):
        CALLS.append(("run_pipeline", emb))
        return Video(33)
''')

FAKE_IMAGEIO_SRC = textwrap.dedent('''
    CALLS = []


    class Writer:
        def __init__(self, path, kw):
            self.path = path
            open(path, "wb").close()

        def append_data(self, f):
            CALLS.append(("append",))

        def close(self):
            CALLS.append(("wclose",))


    def get_writer(path, **kw):
        CALLS.append(("get_writer", path, kw))
        return Writer(path, kw)
''')

MODS = ("stream_pipeline_online", "stream_pipeline_offline", "flash_head",
        "flash_head.inference", "librosa", "imageio")


@pytest.fixture
def env(tmp_path, monkeypatch):
    saved_path = list(sys.path)
    saved_mods = {m: sys.modules.get(m) for m in MODS}
    repo = tmp_path / "repo"
    (repo / "flash_head").mkdir(parents=True)
    (repo / "stream_pipeline_online.py").write_text(STREAM_SDK_SRC)
    (repo / "stream_pipeline_offline.py").write_text(STREAM_SDK_SRC)
    (repo / "flash_head" / "__init__.py").write_text("")
    (repo / "flash_head" / "inference.py").write_text(FLASH_SRC)
    for name in ("cfg_trt_off", "cfg_trt_on", "cfg_pt_off"):
        (repo / name).write_text("x")
    (repo / "data").mkdir()
    (repo / "models" / "SoulX-FlashHead-1_3B").mkdir(parents=True)
    (repo / "models" / "wav2vec2-base-960h").mkdir()
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "ffmpeg.log"
    ff = bindir / "ffmpeg"
    ff.write_text(f'#!/bin/sh\nfor a in "$@"; do echo "$a" >> {log}; done\n')
    ff.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("DITTO_REPO", str(repo))
    monkeypatch.setenv("DITTO_DATA_ROOT_TRT", str(repo / "data"))
    monkeypatch.setenv("DITTO_CFG_TRT", str(repo / "cfg_trt_off"))
    monkeypatch.setenv("DITTO_CFG_TRT_ONLINE", str(repo / "cfg_trt_on"))
    monkeypatch.setenv("DITTO_DATA_ROOT_PT", str(repo / "data"))
    monkeypatch.setenv("DITTO_CFG_PT", str(repo / "cfg_pt_off"))
    monkeypatch.delenv("DITTO_CFG_PT_ONLINE", raising=False)
    monkeypatch.setenv("FLASHHEAD_REPO", str(repo))
    monkeypatch.delenv("FLASHHEAD_CKPT", raising=False)
    monkeypatch.delenv("FLASHHEAD_WAV2VEC", raising=False)
    import types

    def fake_load(path, sr=None, mono=True):
        return np.zeros(int(16000 * 1.0), np.float32), sr

    lib = types.ModuleType("librosa")
    lib.load = fake_load
    lib.core = types.SimpleNamespace(load=fake_load)
    sys.modules["librosa"] = lib
    io = types.ModuleType("imageio")
    exec(FAKE_IMAGEIO_SRC, io.__dict__)
    sys.modules["imageio"] = io
    yield tmp_path, repo, log
    sys.path[:] = saved_path
    for m, v in saved_mods.items():
        if v is None:
            sys.modules.pop(m, None)
        else:
            sys.modules[m] = v


def argv(log):
    return log.read_text().split("\n")[:-1] if log.exists() else []


def make_wav(tmp_path):
    from test_bench_run import write_wav
    p = tmp_path / "in.wav"
    write_wav(p, 1.0, rate=16000)
    return str(p)


def test_ditto_windows():
    w = ditto_windows(16000)
    assert w[0] == (0, 6480, 0.285)
    assert w[-1][2] == 1.0
    assert all(b[0] - a[0] == 3200 for a, b in zip(w, w[1:]))
    ends = [x[2] for x in w]
    assert ends == sorted(ends)


def test_ditto_online_calls_upstream_api_in_order(env):
    tmp_path, repo, log = env
    a = make_adapter("ditto", "trt", "online", 0)
    assert a.fps == 25
    a.load()
    calls = sys.modules["stream_pipeline_online"].CALLS
    gates, frames = [], []
    out = str(tmp_path / "o.mp4")
    n = a.render(make_wav(tmp_path), "src.png", gates.append,
                 lambda: frames.append(1), out)
    wins = ditto_windows(16000)
    kinds = [c[0] for c in calls]
    assert kinds == (["init", "setup", "setup_Nd"] + ["run_chunk"] * len(wins)
                     + ["close"])
    assert calls[0] == ("init", str(repo / "cfg_trt_on"), str(repo / "data"))
    assert calls[1][1] == "src.png"
    assert calls[2][1]["N_d"] == 25
    assert all(c[1:] == (6480, (3, 5, 2)) for c in calls if c[0] == "run_chunk")
    assert gates == [w[2] for w in wins]
    assert len(frames) <= 25 and n == len(frames) == 25
    av = argv(log)
    assert "-map" in av and "0:v" in av and "1:a" in av and out in av
    assert not os.path.exists(str(tmp_path / "o.mp4") + ".tmp.mp4")


def test_ditto_offline_uses_wav2feat_and_no_gate(env):
    tmp_path, repo, log = env
    a = make_adapter("ditto", "trt", "offline", 0)
    a.load()
    mod = sys.modules["stream_pipeline_offline"]
    frames = []
    n = a.render(make_wav(tmp_path), "src.png", None,
                 lambda: frames.append(1), None)
    puts = [c for c in mod.CALLS if c[0] == "put"]
    assert len(puts) == 1 and puts[0][1] is mod.Wav2Feat.OUT
    assert [c for c in mod.CALLS if c[0] == "run_chunk"] == []
    assert mod.CALLS[0] == ("init", str(repo / "cfg_trt_off"), str(repo / "data"))
    assert 0 < len(frames) <= 25 and n == len(frames)
    assert argv(log) == []


def test_ditto_zero_frames_raises(env):
    tmp_path, repo, log = env
    a = make_adapter("ditto", "trt", "offline", 0)
    a.load()
    sys.modules["stream_pipeline_offline"].Q.put = lambda self, x: None
    with pytest.raises(RuntimeError):
        a.render(make_wav(tmp_path), "src.png", None, lambda: None, None)


def test_ditto_warm_runs_silence_render(env):
    tmp_path, repo, log = env
    a = make_adapter("ditto", "trt", "offline", 0)
    a.load()
    a.warm("src.png")
    mod = sys.modules["stream_pipeline_offline"]
    assert [c[0] for c in mod.CALLS].count("setup") == 1


def test_ditto_missing_env_skips(env, monkeypatch):
    with pytest.raises(SkipRun, match="DITTO_CFG_PT_ONLINE"):
        adapters.DittoAdapter("pytorch", True)
    with pytest.raises(SkipRun):
        make_adapter("ditto", "pytorch", "online", 0)


def test_flashhead_feeds_slices_and_trims_frames(env):
    tmp_path, repo, log = env
    a = make_adapter("flashhead", "lite", "online", 0)
    a.load()
    assert a.fps == 25
    mod = sys.modules["flash_head.inference"]
    gates, frames = [], []
    out = str(tmp_path / "f.mp4")
    n = a.render(make_wav(tmp_path), "src.png", gates.append,
                 lambda: frames.append(1), out)
    gp = [c for c in mod.CALLS if c[0] == "get_pipeline"][0][1]
    assert gp["world_size"] == 1 and gp["model_type"] == "lite"
    gb = [c for c in mod.CALLS if c[0] == "get_base_data"][0][1]
    assert gb["base_seed"] == 42 and gb["use_face_crop"] is False
    assert gates == sorted(gates) and gates[-1] == 1.0
    assert len(frames) == 25 == n
    io = sys.modules["imageio"]
    tmp_mp4 = [c for c in io.CALLS if c[0] == "get_writer"][0][1]
    assert not os.path.exists(tmp_mp4)
    assert "0:v" in argv(log) and out in argv(log)


def test_flashhead_missing_env_skips(env, monkeypatch):
    monkeypatch.delenv("FLASHHEAD_REPO")
    with pytest.raises(SkipRun, match="FLASHHEAD_REPO"):
        make_adapter("flashhead", "pro", "online", 0)


def test_make_adapter_pairs():
    for bad in (("ditto", "lite"), ("flashhead", "trt"), ("nope", "x")):
        with pytest.raises(ValueError):
            make_adapter(*bad, "online", 0)
