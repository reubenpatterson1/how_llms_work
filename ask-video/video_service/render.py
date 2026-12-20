"""Render-process job loop: PCM in, framed fMP4 messages out (plan R53, R54, R72, R73)."""
import os
import threading
import time

import numpy as np

from video_service.models import make_model
from video_service.mux import Muxer

JOIN_ABORT_S = 5.0


class NoAudio(Exception):
    pass


def _send(out, lock, msg):
    with lock:
        out.send(msg)


def run_job(model, jid, source, jobs, out, send_lock, muxer_factory, clock=time.monotonic):
    t0 = clock()
    state = {"muxer": None, "fwd": None, "exc": None, "first_frag_ms": 0}

    def forward(muxer):
        try:
            first = True
            for b in muxer.fragments():
                if first:
                    _send(out, send_lock, ("init", jid, b))
                    first = False
                else:
                    if not state["first_frag_ms"]:
                        state["first_frag_ms"] = int((clock() - t0) * 1000)
                    _send(out, send_lock, ("frag", jid, b))
        except Exception as e:  # after abort() the muxer may raise; the caller decides
            state["exc"] = e

    def stop_muxer(abort):
        muxer, fwd = state["muxer"], state["fwd"]
        if muxer is None:
            return
        if abort:
            muxer.abort()
        fwd.join(JOIN_ABORT_S if abort else None)

    try:
        model.begin(source)
        prepare_ms = int((clock() - t0) * 1000)
        rate = None
        resampler = None
        buf = np.zeros(0, np.float32)
        audio_q = []
        total_in = 0
        ended = False
        frames_sent = 0
        fps = model.fps
        slice_n = model.slice_samples

        def handle(msg):
            nonlocal rate, resampler, buf, total_in, ended
            kind = msg[0]
            if kind not in ("pcm", "end", "cancel") or len(msg) < 2 or msg[1] != jid:
                return None
            if kind == "cancel":
                return "cancel"
            if kind == "end":
                if resampler is not None and not ended:
                    tail = resampler.resample_chunk(np.zeros(0, np.float32), last=True)
                    buf = np.concatenate([buf, tail.astype(np.float32)])
                ended = True
                return None
            data = msg[3]
            if rate is None:
                rate = msg[2]
                import soxr
                resampler = soxr.ResampleStream(rate, model.sample_rate, 1, dtype="float32")
            if ended or not data:
                return None
            total_in += len(data) // 2
            if state["muxer"] is not None:
                state["muxer"].audio(data)
            else:
                audio_q.append(data)
            x = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0
            buf = np.concatenate([buf, resampler.resample_chunk(x).astype(np.float32)])
            return None

        while True:
            if state["exc"] is not None:
                raise state["exc"]
            ready = len(buf) >= slice_n or (ended and len(buf) > 0)
            if ended and len(buf) == 0:
                break
            msg = None
            if jobs.poll(0 if ready else 0.05):
                msg = jobs.recv()
            while msg is not None:
                if handle(msg) == "cancel":
                    stop_muxer(True)
                    return "cancelled"
                msg = jobs.recv() if jobs.poll(0) else None
            if not (len(buf) >= slice_n or (ended and len(buf) > 0)):
                continue
            chunk = buf[:slice_n]
            buf = buf[slice_n:]
            if len(chunk) < slice_n:
                chunk = np.concatenate([chunk, np.zeros(slice_n - len(chunk), np.float32)])
            frames = model.render_slice(chunk)
            if ended:
                limit = -(-total_in * fps // rate)
                frames = frames[:max(0, limit - frames_sent)]
            if len(frames) == 0:
                continue
            if state["muxer"] is None:
                _, h, w = frames.shape[:3]
                muxer = muxer_factory(fps, w, h, rate)
                state["muxer"] = muxer
                state["fwd"] = threading.Thread(target=forward, args=(muxer,), daemon=True)
                state["fwd"].start()
                for data in audio_q:
                    muxer.audio(data)
                audio_q = []
            state["muxer"].video(frames.tobytes())
            frames_sent += len(frames)

        if total_in == 0 or state["muxer"] is None:
            raise NoAudio()
        state["muxer"].close()
        stop_muxer(False)
        if state["exc"] is not None:
            raise state["exc"]
        stats = {"media_s": total_in / rate, "frames": frames_sent,
                 "prepare_ms": prepare_ms, "first_frag_ms": state["first_frag_ms"]}
        _send(out, send_lock, ("done", jid, stats))
        return "done"
    except Exception as e:
        stop_muxer(True)
        _send(out, send_lock, ("error", jid, type(e).__name__))
        return "error"


def slot_main(slot, model_name, warm_source, env, jobs, out, model_factory=None,
              muxer_factory=None):
    if "FLASHHEAD_LOSSY_ACCEL" in os.environ or "FLASHHEAD_LOSSY_ACCEL" in env:
        raise RuntimeError("FLASHHEAD_LOSSY_ACCEL must not be set")
    muxer_factory = muxer_factory or Muxer
    model = model_factory(env) if model_factory else make_model(model_name, env)
    send_lock = threading.Lock()
    t0 = time.monotonic()
    model.load()
    t1 = time.monotonic()
    model.warm(warm_source)
    t2 = time.monotonic()
    _send(out, send_lock, ("ready", t1 - t0, t2 - t1))
    while True:
        try:
            msg = jobs.recv()
        except EOFError:
            return
        if msg[0] == "stop":
            return
        if msg[0] == "start":
            jid = msg[1]
            run_job(model, jid, msg[2], jobs, out, send_lock, muxer_factory)
            _send(out, send_lock, ("idle", jid))
