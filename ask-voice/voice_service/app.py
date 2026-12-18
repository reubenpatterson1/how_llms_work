import hmac
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Mapping

from flask import Flask, Response, jsonify, request

from .engine import QwenEngine
from .registry import STYLES, Voice, load_voices
from .synth import check_gpu, synthesize

MAX_BODY = 4096
MAX_TEXT = 400

log = logging.getLogger(__name__)


def create_app(engine, voices: dict[str, Voice], key: str, ready: threading.Event) -> Flask:
    app = Flask(__name__)
    lock = threading.Lock()

    @app.after_request
    def no_store(resp):
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/healthz")
    def healthz():
        if ready.is_set():
            return Response(b"ok", status=200)
        return jsonify(error="not_ready"), 503

    def reply(status, error, chars=0):
        log.info("render status=%d chars=%d audio_s=%.2f ms=%d", status, chars, 0.0, 0)
        return jsonify(error=error), status

    @app.post("/v1/render")
    def render():
        sent = request.headers.get("X-Voice-Key", "")
        if not hmac.compare_digest(sent.encode(), key.encode()):
            return reply(401, "unauthorized")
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
            return reply(400, "bad_request", chars)
        if not ready.is_set():
            return reply(503, "not_ready", chars)
        if not lock.acquire(blocking=False):
            return reply(503, "busy", chars)
        try:
            t0 = time.monotonic()
            wav, seconds = synthesize(engine, voices[body["voice"]], text, body["style"])
            ms = int((time.monotonic() - t0) * 1000)
        except Exception:
            return reply(500, "failed", chars)
        finally:
            lock.release()
        log.info("render status=%d chars=%d audio_s=%.2f ms=%d", 200, chars, seconds, ms)
        resp = Response(wav, status=200, mimetype="audio/wav")
        resp.headers["X-Audio-Seconds"] = f"{seconds:.3f}"
        resp.headers["X-Render-Ms"] = str(ms)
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
