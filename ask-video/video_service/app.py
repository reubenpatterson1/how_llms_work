"""Worker HTTP API, startup guard and slot wiring (plan R52, R58, R72-R78)."""
import hmac
import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from flask import Flask, Response, jsonify, request

from video_service.framing import END, frame
from video_service.identity import load_identities
from video_service.models import MODELS
from video_service.pcm import PcmError, PcmSource, read_fingerprint
from video_service.slots import DRAIN_S, SlotPool, spawn_start

log = logging.getLogger("video_service.app")

MAX_BODY = 1024
ID_RE = re.compile(r"[0-9a-f]{32}")
MIME = 'video/mp4; codecs="avc1.4D401F, mp4a.40.2"'
FIRST_WAIT_S = 30.0
FEEDER_JOIN_S = 6.0
_PCM_URL_RE = re.compile(r"^https://[^/\s]+:8443/video-pcm$")


def _send(slot, msg):
    with slot.send_lock:
        slot.jobs.send(msg)


class _Out:
    """Reads one slot's `out` pipe, keeping only messages for the current job tag."""

    def __init__(self, slot, jid, clock):
        self.slot = slot
        self.jid = jid
        self.clock = clock

    def read(self, limit=None):
        """Next message for this jid; None once `limit` has passed; EOFError if the pipe ends."""
        while True:
            if limit is not None and self.clock() >= limit:
                return None
            try:
                if not self.slot.out.poll(0.5):
                    continue
                msg = self.slot.out.recv()
            except (OSError, ValueError):
                raise EOFError()
            if len(msg) >= 2 and msg[1] == self.jid:
                return msg


class _Body:
    """Response iterable whose close() runs the cleanup. With direct_passthrough Werkzeug
    returns the iterable as is and never calls Response.close, so call_on_close would not fire."""

    def __init__(self, gen, on_close):
        self._gen = gen
        self._on_close = on_close

    def __iter__(self):
        return self._gen

    def close(self):
        try:
            self._gen.close()
        finally:
            self._on_close()


def create_app(pool, identities, key, pcm_factory, clock=time.monotonic):
    app = Flask(__name__, static_folder=None)
    app.extensions["pool"] = pool
    key_bytes = key.encode("utf-8")

    @app.after_request
    def _no_store(resp):
        resp.headers["Cache-Control"] = "no-store"
        return resp

    def authorized():
        given = request.headers.get("X-Video-Key", "").encode("utf-8", "replace")
        return hmac.compare_digest(given, key_bytes)

    def error(status, name, slot_index=-1):
        log.info("stream status=%d media_s=%.2f first_ms=%d prepare_ms=%d speed=%.2f "
                 "slot=%d complete=%d", status, 0.0, 0, 0, 0.0, slot_index, 0)
        return jsonify({"error": name}), status

    @app.get("/healthz")
    def healthz():
        state = pool.state()
        if state == "ok":
            return Response(b"ok", status=200)
        return jsonify({"error": state}), 503

    def parse_body():
        raw = request.stream.read(MAX_BODY + 1)
        if len(raw) > MAX_BODY:
            return None
        try:
            data = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            return None
        if not isinstance(data, dict) or set(data) != {"speech_id", "identity"}:
            return None
        sid, name = data["speech_id"], data["identity"]
        if not isinstance(sid, str) or not ID_RE.fullmatch(sid):
            return None
        if not isinstance(name, str) or name not in identities:
            return None
        return sid, identities[name]

    @app.post("/v1/stream")
    def stream():
        t0 = clock()
        if not authorized():
            return jsonify({"error": "unauthorized"}), 401
        parsed = parse_body()
        if parsed is None:
            return error(400, "bad_request")
        speech_id, identity = parsed
        if pool.state() == "not_ready":
            return error(503, "not_ready")
        slot = pool.acquire()
        if slot is None:
            return error(503, "busy")

        jid = slot.jid
        out = _Out(slot, jid, clock)
        stop = threading.Event()
        st = {"idle": False, "complete": False, "closed": False, "stats": None}
        feeder = None

        def feed():
            try:
                src = pcm_factory()
                for rate, data, _done in src.pull(speech_id, stop=stop.is_set):
                    if stop.is_set():
                        return
                    if data:
                        _send(slot, ("pcm", jid, rate, data))
                if not stop.is_set():
                    _send(slot, ("end", jid))
            except Exception as e:  # any source failure cancels the job
                reason = e.args[0] if isinstance(e, PcmError) and e.args else type(e).__name__
                log.info("pcm failure reason=%s", reason)
                try:
                    _send(slot, ("cancel", jid))
                except Exception:
                    pass

        def drain():
            if st["idle"]:
                return
            limit = clock() + DRAIN_S
            while True:
                try:
                    msg = out.read(limit)
                except EOFError:
                    return
                if msg is None:
                    return
                if msg[0] == "idle":
                    st["idle"] = True
                    return

        def cancel_async():
            # the request thread must never block on the jobs pipe: a feeder stuck in send
            # holds send_lock; killing the process on release makes every blocked send fail
            def run():
                try:
                    _send(slot, ("cancel", jid))
                except Exception:
                    pass
            threading.Thread(target=run, daemon=True).start()

        def cleanup(status):
            if st["closed"]:
                return
            st["closed"] = True
            try:
                stop.set()
                if not st["complete"]:
                    cancel_async()
                drain()
                if feeder is not None:
                    feeder.join(FEEDER_JOIN_S)
            finally:
                pool.release(slot, kill=not st["idle"])
            stats = st["stats"] or {}
            media_s = float(stats.get("media_s", 0.0))
            elapsed = clock() - t0
            speed = media_s / elapsed if st["complete"] and elapsed > 0 else 0.0
            log.info("stream status=%d media_s=%.2f first_ms=%d prepare_ms=%d speed=%.2f "
                     "slot=%d complete=%d", status, media_s,
                     int(stats.get("first_frag_ms", 0)), int(stats.get("prepare_ms", 0)),
                     speed, slot.index, 1 if st["complete"] else 0)

        def fail():
            cleanup(500)
            return jsonify({"error": "failed"}), 500

        try:
            try:
                _send(slot, ("start", jid, str(identity.source)))
            except Exception:
                return fail()
            thread = threading.Thread(target=feed, daemon=True)
            thread.start()
            feeder = thread

            init = first = None
            deadline = clock() + FIRST_WAIT_S
            while first is None:
                try:
                    msg = out.read(deadline)
                except EOFError:
                    return fail()
                if msg is None:  # silent render process: fail() cancels the job
                    return fail()
                kind = msg[0]
                if kind == "init":
                    init = msg[2]
                elif kind == "frag" and init is not None:
                    first = msg[2]
                elif kind == "idle":
                    st["idle"] = True
                    return fail()
                elif kind in ("error", "done", "frag"):
                    return fail()
            try:
                frame_init, frame_first = frame(init), frame(first)
            except ValueError:
                return fail()

            def body():
                yield frame_init
                yield frame_first
                while True:
                    try:
                        msg = out.read(clock() + FIRST_WAIT_S)
                    except EOFError:
                        return
                    if msg is None:  # silent render process: cleanup cancels and kills
                        return
                    kind = msg[0]
                    if kind == "frag":
                        try:
                            data = frame(msg[2])
                        except ValueError:
                            return
                        yield data
                    elif kind == "done":
                        st["stats"] = msg[2]
                        st["complete"] = True
                        yield END
                        return
                    else:
                        if kind == "idle":
                            st["idle"] = True
                        return

            resp = Response(_Body(body(), lambda: cleanup(200)), status=200, mimetype="application/octet-stream",
                            direct_passthrough=True)
            resp.headers["X-Video-Format"] = "fmp4_framed"
            resp.headers["X-Chunk-Ms"] = "1000"
            resp.headers["X-Video-Mime"] = MIME
            return resp
        except BaseException:
            cleanup(500)
            raise

    @app.get("/v1/idle")
    def idle():
        if not authorized():
            return jsonify({"error": "unauthorized"}), 401
        ident = identities.get(request.args.get("identity", ""))
        if ident is None:
            return jsonify({"error": "unknown"}), 404
        if ident.idle is None:
            return jsonify({"error": "no_idle"}), 404
        try:
            data = Path(ident.idle).read_bytes()
        except OSError:
            log.warning("idle loop unreadable")
            return jsonify({"error": "idle_unreadable"}), 500
        return Response(data, mimetype="video/mp4")

    return app


def _count_gpus():
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=index", "--format=csv,noheader"],
                           capture_output=True, text=True, timeout=20, check=True)
    except (OSError, subprocess.SubprocessError):
        return 0
    return len([ln for ln in r.stdout.splitlines() if ln.strip()])


def build(env, model_factory=None, gpu_count=None, start_process=None, pcm_factory=None):
    key_file = env.get("VIDEO_KEY_FILE")
    if not key_file or not os.path.isfile(key_file):
        raise RuntimeError("VIDEO_KEY_FILE is not set or not a file")
    try:
        key = Path(key_file).read_text().strip()
    except (OSError, UnicodeDecodeError):
        raise RuntimeError("VIDEO_KEY_FILE is unreadable") from None
    if len(key) < 32:
        raise RuntimeError("VIDEO_KEY_FILE contents are too short")
    identity_dir = env.get("IDENTITY_DIR")
    identities = load_identities(Path(identity_dir)) if identity_dir else {}
    if not identities:
        raise RuntimeError("IDENTITY_DIR holds no valid identity")
    slots_raw = env.get("VIDEO_SLOTS")
    if slots_raw not in ("1", "2", "3"):
        raise RuntimeError("VIDEO_SLOTS must be 1, 2 or 3")
    n = int(slots_raw)
    model = env.get("VIDEO_MODEL")
    if model_factory is None and model not in MODELS:
        raise RuntimeError("VIDEO_MODEL must be one of flashhead-lite")
    url = env.get("ASK_PCM_URL", "")
    if not _PCM_URL_RE.match(url):
        raise RuntimeError("ASK_PCM_URL must match https://<host>:8443/video-pcm")
    try:
        fingerprint = read_fingerprint(env["ASK_PCM_FINGERPRINT_FILE"])
    except (KeyError, OSError, ValueError):
        raise RuntimeError("ASK_PCM_FINGERPRINT_FILE is missing or invalid") from None
    if env.get("HF_HUB_OFFLINE") != "1":
        raise RuntimeError("HF_HUB_OFFLINE must be 1")
    if "FLASHHEAD_LOSSY_ACCEL" in env:
        raise RuntimeError("FLASHHEAD_LOSSY_ACCEL must not be set")
    if not re.fullmatch(r"[0-9]+", env.get("CUDA_VISIBLE_DEVICES", "")):
        raise RuntimeError("CUDA_VISIBLE_DEVICES must be exactly one numeric GPU index")
    if (gpu_count or _count_gpus)() != 1:
        raise RuntimeError("exactly one visible GPU is required")

    warm_source = str(identities[sorted(identities)[0]].source)
    pool = SlotPool(n, start_process or spawn_start(model, warm_source, env))
    pool.start()
    if pcm_factory is None:
        def pcm_factory():
            return PcmSource(url, key, fingerprint)
    return create_app(pool, identities, key, pcm_factory)
