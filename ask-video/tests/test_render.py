import math
import multiprocessing
import queue
import threading

import numpy as np
import pytest

from video_service.models import FakeModel
from video_service.mux import FakeMuxer
from video_service.render import run_job, slot_main

RATE = 24000


def recv(r):
    assert r.out_r.poll(5), "timed out waiting for render output"
    return r.out_r.recv()


def pcm(seconds, rate=RATE):
    n = int(round(seconds * rate))
    t = np.arange(n) / rate
    return (np.sin(2 * np.pi * 220 * t) * 8000).astype("<i2").tobytes()


class Rig:
    def __init__(self, model=None):
        self.jobs_r, self.jobs_s = multiprocessing.Pipe(duplex=False)
        self.out_r, self.out_s = multiprocessing.Pipe(duplex=False)
        self.model = model or FakeModel()
        self.muxers = []
        self.lock = threading.Lock()
        # one ordered sender thread, so a large PCM backlog cannot block the test
        self._sq = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        while True:
            self.jobs_s.send(self._sq.get())

    @property
    def jobs_send(self):
        return self._sq.put

    def factory(self, *a, **kw):
        m = FakeMuxer(*a, **kw)
        self.muxers.append(m)
        return m

    def send_audio(self, jid, seconds, piece=0.4):
        data = pcm(seconds)
        step = int(piece * RATE) * 2
        for i in range(0, len(data), step):
            self.jobs_send(("pcm", jid, RATE, data[i:i + step]))

    def run(self, jid=1):
        return run_job(self.model, jid, "src.png", self.jobs_r, self.out_s, self.lock,
                       self.factory)

    def messages(self):
        msgs = []
        while self.out_r.poll(0):
            msgs.append(self.out_r.recv())
        return msgs


def test_run_job_streams_init_frags_done():
    r = Rig()
    r.send_audio(7, 1.0)
    r.jobs_send(("end", 7))
    assert r.run(7) == "done"
    msgs = r.messages()
    assert all(m[1] == 7 for m in msgs)
    kinds = [m[0] for m in msgs]
    assert kinds[0] == "init" and kinds[-1] == "done"
    assert set(kinds[1:-1]) == {"frag"} and len(kinds) > 2
    stats = msgs[-1][2]
    assert stats["frames"] == 25 and stats["media_s"] == 1.0
    assert set(stats) == {"media_s", "frames", "prepare_ms", "first_frag_ms"}
    assert r.muxers[0].audio_bytes == len(pcm(1.0))
    assert r.model.begins == 1


def test_trim_final_slice():
    r = Rig()
    r.send_audio(1, 1.3)
    r.jobs_send(("end", 1))
    assert r.run(1) == "done"
    assert r.messages()[-1][2]["frames"] == 33
    assert r.muxers[0].video_frames == 33


def test_resampled_length():
    seen = []

    class Spy(FakeModel):
        def render_slice(self, samples):
            seen.append(np.array(samples))
            return super().render_slice(samples)

    r = Rig(Spy(frames_per_slice=10))
    r.send_audio(1, 3.0)
    r.jobs_send(("end", 1))
    assert r.run(1) == "done"
    assert all(len(x) == r.model.slice_samples for x in seen)
    allx = np.concatenate(seen)
    n_real = len(np.trim_zeros(allx, "b"))
    assert abs(n_real - 3 * RATE * 2 // 3) <= 32


def test_cancel_mid_job_aborts_and_no_done():
    rig = []

    class CancelAfterFirst(FakeModel):
        def render_slice(self, samples):
            frames = super().render_slice(samples)
            if self.slices == 1:
                rig[0].jobs_send(("cancel", 1))
            return frames

    r = Rig(CancelAfterFirst())
    rig.append(r)
    r.send_audio(1, 1.5)
    assert r.run(1) == "cancelled"
    msgs = r.messages()
    kinds = [m[0] for m in msgs]
    assert len(r.muxers) == 1 and r.muxers[0].aborted
    assert "done" not in kinds and "error" not in kinds
    assert kinds[0] == "init"


def test_model_failure_sends_error():
    r = Rig(FakeModel(fail_at=1))
    r.send_audio(1, 2.0)
    r.jobs_send(("end", 1))
    assert r.run(1) == "error"
    msgs = r.messages()
    assert msgs[-1] == ("error", 1, "RuntimeError")
    assert r.muxers[0].aborted
    assert "done" not in [m[0] for m in msgs]


def test_no_audio_is_error():
    r = Rig()
    r.jobs_send(("end", 1))
    assert r.run(1) == "error"
    assert r.messages() == [("error", 1, "NoAudio")]


def test_slot_main_ready_then_idle_after_each_job():
    r = Rig()
    t = threading.Thread(target=slot_main, args=(0, "x", "warm.png", {}, r.jobs_r, r.out_s),
                         kwargs={"model_factory": lambda env: r.model,
                                 "muxer_factory": r.factory}, daemon=True)
    t.start()
    ready = recv(r)
    assert ready[0] == "ready" and ready[1] >= 0 and ready[2] >= 0
    assert r.model.begins == 1  # warm
    for jid in (1, 2):
        r.jobs_send(("start", jid, "src.png"))
        r.send_audio(jid, 0.5)
        r.jobs_send(("end", jid))
        while True:
            m = recv(r)
            if m[0] == "idle":
                assert m[1] == jid
                break
    r.jobs_send(("junk",))
    r.jobs_send(("stop",))
    t.join(5)
    assert not t.is_alive()


@pytest.mark.parametrize("value", ["0", "1"])
def test_slot_main_refuses_lossy_accel(monkeypatch, value):
    r = Rig()
    monkeypatch.setenv("FLASHHEAD_LOSSY_ACCEL", value)
    with pytest.raises(RuntimeError, match="FLASHHEAD_LOSSY_ACCEL must not be set"):
        slot_main(0, "x", "w", {}, r.jobs_r, r.out_s,
                  model_factory=lambda env: r.model, muxer_factory=r.factory)
    assert not r.out_r.poll(0)


def test_two_jobs_back_to_back_one_idle_each():
    r = Rig()
    t = threading.Thread(target=slot_main, args=(0, "x", "warm.png", {}, r.jobs_r, r.out_s),
                         kwargs={"model_factory": lambda env: r.model,
                                 "muxer_factory": r.factory}, daemon=True)
    t.start()
    assert recv(r)[0] == "ready"
    r.jobs_send(("start", 1, "src.png"))
    r.send_audio(1, 0.5)
    r.jobs_send(("end", 1))
    msgs = [recv(r)]
    while msgs[-1][0] != "idle":  # the front waits for idle before the next start
        msgs.append(recv(r))
    r.jobs_send(("start", 2, "src.png"))
    r.jobs_send(("pcm", 1, RATE, pcm(0.4)))
    r.jobs_send(("cancel", 1))
    r.send_audio(2, 1.0)
    r.jobs_send(("pcm", 1, RATE, pcm(0.4)))
    r.jobs_send(("cancel", 1))
    r.jobs_send(("end", 2))
    while msgs[-1] != ("idle", 2):
        msgs.append(recv(r))
    r.jobs_send(("stop",))
    t.join(10)
    assert not t.is_alive()
    for jid in (1, 2):
        mine = [m for m in msgs if len(m) > 1 and m[1] == jid]
        assert [m[0] for m in mine].count("idle") == 1 and mine[-1] == ("idle", jid)
        assert [m[0] for m in mine].count("done") == 1
    done2 = [m for m in msgs if m[0] == "done" and m[1] == 2][0]
    assert done2[2]["media_s"] == 1.0
