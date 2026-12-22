import math
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from video_service.mux import FakeMuxer, MuxError, Muxer, mux_argv

CHECK = str(Path(__file__).resolve().parents[1] / "tools" / "mux_check.py")


@pytest.fixture(scope="module", autouse=True)
def _need_ffmpeg():
    ok = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
    if ok:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True)
        ok = "libx264" in r.stdout
    if not ok:
        pytest.fail("T4 needs ffmpeg and ffprobe with libx264")


def _gradient_frames(n, w=64, h=48):
    row = bytes(((x * 4) % 256) for x in range(w) for _ in range(3))
    return [bytes(((b + i * 5) % 256) for b in row) * h for i in range(n)]


def _sine(seconds, rate=24000):
    import struct
    n = int(seconds * rate)
    return b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate))) for i in range(n))


def _run_mux():
    m = Muxer(25, 64, 48, 24000)
    frames = _gradient_frames(75)
    pcm = _sine(3.0)
    unit = int(0.4 * 24000) * 2
    out = []

    import threading

    def collect():
        out.extend(m.fragments())

    t = threading.Thread(target=collect)
    t.start()
    for i in range(0, len(frames), 28):
        m.video(b"".join(frames[i:i + 28]))
    for i in range(0, len(pcm), unit):
        m.audio(pcm[i:i + unit])
    m.close()
    t.join(30)
    assert not t.is_alive()
    return out


@pytest.fixture(scope="module")
def muxed(tmp_path_factory):
    out = _run_mux()
    p = tmp_path_factory.mktemp("mux") / "out.mp4"
    p.write_bytes(b"".join(out))
    return out, p


def _check(p):
    return subprocess.run([sys.executable, CHECK, str(p)], capture_output=True, text=True)


def test_mux_argv_exact():
    assert mux_argv(25, 64, 48, 24000, 7) == [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", "64x48", "-r", "25", "-thread_queue_size", "512", "-i", "pipe:0",
        "-f", "s16le", "-ar", "24000", "-ac", "1", "-thread_queue_size", "512", "-i", "pipe:7",
        "-map", "0:v", "-map", "1:a", "-vf", "scale=512:512:flags=bicubic,setsar=1",
        "-c:v", "libx264", "-profile:v", "main", "-level:v", "3.1", "-pix_fmt", "yuv420p",
        "-preset", "veryfast", "-tune", "zerolatency", "-b:v", "700k", "-maxrate", "700k",
        "-bufsize", "700k", "-g", "25", "-keyint_min", "25", "-sc_threshold", "0",
        "-force_key_frames", "expr:gte(t,n_forced*1)", "-c:a", "aac", "-b:a", "64k",
        "-ac", "1", "-ar", "48000",
        "-movflags", "empty_moov+default_base_moof+frag_keyframe", "-flush_packets", "1",
        "-f", "mp4", "pipe:1",
    ]


def test_mux_real_ffmpeg_fragments(muxed):
    out, p = muxed
    assert out[0][4:8] == b"ftyp"
    assert len(out) == 4
    r = _check(p)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "fragments=3" in r.stdout


def test_concat_has_no_audio_gaps(muxed):
    _, p = muxed
    r = _check(p)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "audio_gaps=0" in r.stdout
    v = float(re.search(r"video_s=([0-9.]+)", r.stdout).group(1))
    a = float(re.search(r"audio_s=([0-9.]+)", r.stdout).group(1))
    assert abs(v - a) <= 0.04


def test_mux_abort_frees_process():
    procs = []

    def popen(*a, **k):
        pr = subprocess.Popen(*a, **k)
        procs.append(pr)
        return pr

    m = Muxer(25, 64, 48, 24000, popen=popen)
    m.video(b"".join(_gradient_frames(10)))
    m.audio(_sine(0.4))
    m.abort()
    m.abort()
    deadline = time.time() + 2
    while procs[0].poll() is None and time.time() < deadline:
        time.sleep(0.05)
    assert procs[0].returncode is not None


def test_mux_error_on_bad_ffmpeg(tmp_path):
    s = tmp_path / "badffmpeg"
    s.write_text("#!/bin/sh\nexit 1\n")
    s.chmod(s.stat().st_mode | stat.S_IXUSR)
    m = Muxer(25, 64, 48, 24000, ffmpeg=str(s))
    m.close()
    with pytest.raises(MuxError):
        list(m.fragments())


def test_fake_muxer_counts():
    m = FakeMuxer(25, 4, 2, 24000)
    m.video(b"\x00" * (4 * 2 * 3 * 50))
    m.audio(b"\x00" * 100)
    m.close()
    assert list(m.fragments()) == [b"INIT", b"FRAG", b"FRAG"]
    assert m.video_frames == 50
    assert m.audio_bytes == 100
    assert m.aborted is False
    m.abort()
    assert m.aborted is True
