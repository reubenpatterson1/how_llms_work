import hmac
import json
import logging
import os
import re
import struct
import threading
import time
from pathlib import Path
from typing import Mapping

from flask import Flask, Response, jsonify, request

from .engine import QwenEngine
from .registry import STYLES, Voice, load_voices
from .synth import check_gpu, stream_pcm, synthesize

MAX_BODY = 4096
MAX_TEXT = 600
LOCK_WAIT = 1.0
STUCK_S = 45.0

log = logging.getLogger(__name__)


class _Holder:
    def __init__(self, clock):
        self.lock = threading.Lock()
        self.since = None
        self.clock = clock

    def acquire(self) -> bool:
        if not self.lock.acquire(timeout=LOCK_WAIT):
            return False
        self.since = self.clock()
        return True

    def release(self) -> None:
        self.since = None
        self.lock.release()


class _Stream:
    def __init__(self, chunks, release, log_fields):
        self.chunks = chunks
        self.release = release
        self.chars, self.rate, self.t0 = log_fields
        self.pcm_bytes = 0
        self.complete = False
        self.closed = False
        self.closed_lock = threading.Lock()

    def __iter__(self):
        try:
            for b in self.chunks:
                self.pcm_bytes += len(b)
                yield struct.pack("<I", len(b)) + b
            self.complete = True
            yield b"\x00\x00\x00\x00"
        except Exception as e:
            log.warning("stream engine error %s", type(e).__name__)
            return
        finally:
            self.close()

    def close(self) -> None:
        with self.closed_lock:
            if self.closed:
                return
            self.closed = True
        try:
            self.chunks.close()
        finally:
            self.release()
            log.info("stream status=%d chars=%d audio_s=%.2f ms=%d complete=%d", 200, self.chars,
                     self.pcm_bytes / 2 / self.rate if self.rate else 0.0, int((time.monotonic() - self.t0) * 1000), int(self.complete))


def create_app(engine, voices: dict[str, Voice], key: str, ready: threading.Event, clock=time.monotonic) -> Flask:
    app = Flask(__name__)
    holder = _Holder(clock)

    @app.after_request
    def no_store(resp):
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/healthz")
    def healthz():
        if ready.is_set():
            since = holder.since
            if since is not None and clock() - since > STUCK_S:
                return jsonify(error="stuck"), 503
            return Response(b"ok", status=200)
        return jsonify(error="not_ready"), 503

    def reply(name, status, error, chars=0):
        log.info("%s status=%d chars=%d audio_s=%.2f ms=%d%s", name, status, chars, 0.0, 0,
                 " complete=0" if name == "stream" else "")
        return jsonify(error=error), status

    def admit(name):
        sent = request.headers.get("X-Voice-Key", "")
        if not hmac.compare_digest(sent.encode(), key.encode()):
            return reply(name, 401, "unauthorized"), None
        body = None
        raw = b""
        if request.content_length is None or request.content_length <= MAX_BODY:
            raw = request.stream.read(MAX_BODY + 1)
        if len(raw) and len(raw) <= MAX_BODY:
            try:
                body = json.loads(raw)
            except (ValueError, RecursionError):
                body = None
        text = body.get("text") if isinstance(body, dict) else None
        chars = len(text) if isinstance(text, str) else 0
        if (not isinstance(body, dict) or set(body) != {"text", "voice", "style"}
                or not isinstance(text, str) or not 1 <= len(text) <= MAX_TEXT or not text.strip()
                or not isinstance(body["voice"], str) or body["voice"] not in voices
                or not isinstance(body["style"], str) or body["style"] not in STYLES):
            return reply(name, 400, "bad_request", chars), None
        if not ready.is_set():
            return reply(name, 503, "not_ready", chars), None
        if not holder.acquire():
            return reply(name, 503, "busy", chars), None
        return None, (body, text, chars)

    @app.post("/v1/render")
    def render():
        denied, ok = admit("render")
        if denied is not None:
            return denied
        body, text, chars = ok
        try:
            t0 = time.monotonic()
            wav, seconds = synthesize(engine, voices[body["voice"]], text, body["style"])
            ms = int((time.monotonic() - t0) * 1000)
        except Exception:
            return reply("render", 500, "failed", chars)
        finally:
            holder.release()
        log.info("render status=%d chars=%d audio_s=%.2f ms=%d", 200, chars, seconds, ms)
        resp = Response(wav, status=200, mimetype="audio/wav")
        resp.headers["X-Audio-Seconds"] = f"{seconds:.3f}"
        resp.headers["X-Render-Ms"] = str(ms)
        return resp

    @app.post("/v1/stream")
    def stream():
        denied, ok = admit("stream")
        if denied is not None:
            return denied
        body, text, chars = ok
        t0 = time.monotonic()
        try:
            rate, chunks = stream_pcm(engine, voices[body["voice"]], text, body["style"])
        except Exception:
            holder.release()
            log.info("stream status=500 chars=%d audio_s=0.00 ms=0 complete=0", chars)
            return jsonify(error="failed"), 500
        stream_body = _Stream(chunks, holder.release, (chars, rate, t0))
        resp = Response(stream_body, status=200, mimetype="application/octet-stream", direct_passthrough=True)
        resp.headers["X-Sample-Rate"] = str(rate)
        resp.headers["X-Audio-Format"] = "pcm_s16le_framed"
        resp.call_on_close(stream_body.close)
        return resp

    return app


def _torch_device_count() -> int:
    import torch
    return torch.cuda.device_count()


def _thread(fn) -> None:
    threading.Thread(target=fn, daemon=True).start()


def build(env: Mapping[str, str], engine=None, device_count=None, spawn=None, on_load_error=None) -> Flask:
    key_file = env.get("VOICE_KEY_FILE")
    if not key_file or not Path(key_file).is_file():
        raise RuntimeError("VOICE_KEY_FILE is not set or not a file")
    key = Path(key_file).read_text(encoding="utf-8").strip()
    if len(key) < 32:
        raise RuntimeError("VOICE_KEY_FILE contents are too short")
    voice_dir = env.get("VOICE_DIR")
    if not voice_dir or not Path(voice_dir).is_dir():
        raise RuntimeError("VOICE_DIR is not set or not a directory")
    voices = load_voices(Path(voice_dir))
    if not voices:
        raise RuntimeError("VOICE_DIR holds no voices")
    revision = env.get("VOICE_MODEL_REVISION", "")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise RuntimeError("VOICE_MODEL_REVISION must be 40 lowercase hex characters")
    check_gpu(env, device_count or _torch_device_count)
    engine = engine or QwenEngine(revision, env)
    ready = threading.Event()

    def loader():
        try:
            engine.load()
            ready.set()
        except Exception as e:
            log.error("model load failed: %s", type(e).__name__)
            (on_load_error or (lambda: os._exit(3)))()

    (spawn or _thread)(loader)
    return create_app(engine, voices, key, ready)
