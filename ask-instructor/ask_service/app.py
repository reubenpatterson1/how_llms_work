"""The ask service's web layer: Flask routes over the packs, pipeline, limiter and log."""
from __future__ import annotations

import hmac
import json
import logging
import re
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Callable

from flask import Flask, Response, jsonify, request
from werkzeug.exceptions import HTTPException

from .config import Settings
from .invites import InviteStore
from .limits import Limiter
from .logdb import LogDB
from .packs import SLIDE_ID_RE
from .pipeline import answer_question
from .runtime import Runtime
from .stt import NoSpeech, SttError, TooLong

log = logging.getLogger("ask_service")

MAX_AUDIO_BYTES = 1_572_864
MAX_JSON_BYTES = 65_536
TID_TTL = 300


@dataclass
class Deps:
    settings: Settings
    runtime: Runtime
    invites: InviteStore
    limiter: Limiter
    gemma: object
    transcriber: object
    logdb: LogDB
    key: str
    clock: Callable[[], float] = time.monotonic
    voice: object | None = None
    video: object | None = None


def _error(code: str, status: int):
    return jsonify({"error": code}), status


def _valid_history(history) -> bool:
    return isinstance(history, list) and all(
        isinstance(h, dict) and isinstance(h.get("question"), str) and isinstance(h.get("answer"), str)
        for h in history)


def create_app(deps: Deps) -> Flask:
    app = Flask(__name__)
    tids: dict[str, tuple[int, float]] = {}
    tids_lock = threading.Lock()

    def purge_tids(now: float) -> None:
        for tid in [t for t, (_ms, stored) in tids.items() if now - stored > TID_TTL]:
            del tids[tid]

    def store_tid(ms_stt: int) -> str:
        tid = secrets.token_hex(16)
        now = deps.clock()
        with tids_lock:
            purge_tids(now)
            tids[tid] = (ms_stt, now)
        return tid

    def pop_tid(tid) -> int | None:
        with tids_lock:
            purge_tids(deps.clock())
            entry = tids.pop(tid, None)
        return entry[0] if entry else None

    @app.after_request
    def no_store(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(Exception)
    def unexpected(exc):
        if isinstance(exc, HTTPException):
            return exc
        log.error("unexpected error", exc_info=exc)
        return _error("failed", 502)

    def key_ok() -> bool:
        given = request.headers.get("X-Ask-Key", "")
        return hmac.compare_digest(given.encode(), deps.key.encode())

    def invite():
        return deps.invites.lookup(request.headers.get("X-Ask-Invite"))

    def has_header() -> bool:
        return request.headers.get("X-Requested-With") == "ask-instructor"

    def read_json():
        """Return (dict, None) or (None, error response); reads at most MAX_JSON_BYTES."""
        if request.content_length is not None and request.content_length > MAX_JSON_BYTES:
            return None, _error("too_long", 413)
        raw = request.stream.read(MAX_JSON_BYTES + 1)
        if len(raw) > MAX_JSON_BYTES:
            return None, _error("too_long", 413)
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            return None, _error("failed", 400)
        if not isinstance(data, dict):
            return None, _error("failed", 400)
        return data, None

    @app.get("/healthz")
    def healthz():
        return "ok", 200

    @app.get("/me")
    def me():
        if not key_ok():
            return _error("unauthorized", 401)
        inv = invite()
        rt = deps.runtime
        module = request.args.get("module", "")
        pack = rt.packs.get(module)
        entry = rt.packless.get(module)
        if inv is None or (pack is None and entry is None):
            return jsonify({"allowed": False})
        label, no_ask = (pack.label, pack.no_ask()) if pack is not None else (entry.label, list(entry.no_ask))
        voice_ok = False
        if deps.voice is not None:
            try:
                voice_ok = bool(deps.voice.available_for(inv))
            except Exception as exc:
                log.warning("voice available_for failed: %s", type(exc).__name__)
        video_ok = video_enabled = False
        intros = 0
        if deps.video is not None:
            try:
                video_enabled = bool(deps.video.enabled_for(inv))
                video_ok = bool(deps.video.available_for(inv))
                intros = deps.video.intro_count(inv)
            except Exception as exc:
                log.warning("video available_for failed: %s", type(exc).__name__)
        return jsonify({"allowed": True, "ready": deps.gemma.ready(),
                        "widget": f"/ask-instructor/widget.js?v={deps.settings.widget_version}",
                        "label": label, "no_ask": no_ask,
                        "cross_part": bool(deps.settings.router and len(rt.packs) > 1),
                        "has_pack": pack is not None,
                        "voice": voice_ok, "video": video_ok, "video_enabled": video_enabled, "intros": intros})

    @app.post("/transcribe")
    def transcribe():
        if not key_ok():
            return _error("unauthorized", 401)
        inv = invite()
        if inv is None or not has_header():
            return _error("forbidden", 403)
        module = request.args.get("module", "")
        if module not in deps.runtime.packs and module not in deps.runtime.packless:
            return _error("failed", 400)
        terms = deps.runtime.packs[deps.runtime.home(module)].terms
        content_type = request.content_type or ""
        if not (content_type.startswith("audio/webm") or content_type.startswith("audio/mp4")):
            return _error("failed", 400)

        def log_error(code: str) -> None:
            deps.logdb.add(invite_name=inv.name, module=module, source="spoken", error=code)

        if request.content_length is not None and request.content_length > MAX_AUDIO_BYTES:
            log_error("too_long")
            return _error("too_long", 413)
        body = request.stream.read(MAX_AUDIO_BYTES + 1)
        if not body:
            return _error("failed", 400)
        if len(body) > MAX_AUDIO_BYTES:
            log_error("too_long")
            return _error("too_long", 413)
        if not (body[:4] == b"\x1a\x45\xdf\xa3" or body[4:8] == b"ftyp"):
            log_error("failed")
            return _error("failed", 502)
        busy = deps.limiter.start(inv.code, counted=False)
        if busy is not None:
            return _error(busy, 429)
        try:
            started = deps.clock()
            try:
                heard = deps.transcriber.transcribe(body, terms)
            except NoSpeech:
                log_error("no_speech")
                return _error("no_speech", 422)
            except TooLong:
                log_error("too_long")
                return _error("too_long", 413)
            except Exception:
                log.exception("transcribe failed")
                log_error("failed")
                return _error("failed", 502)
            ms_stt = int(round((deps.clock() - started) * 1000))
        finally:
            deps.limiter.finish(inv.code)
        tid = store_tid(ms_stt)
        return jsonify({"text": heard.text, "audio_seconds": heard.audio_seconds, "tid": tid})

    @app.post("/answer")
    def answer():
        started = deps.clock()
        if not key_ok():
            return _error("unauthorized", 401)
        inv = invite()
        if inv is None or not has_header():
            return _error("forbidden", 403)
        data, bad = read_json()
        if bad is not None:
            return bad
        module = data.get("module")
        question = data.get("question")
        source = data.get("source")
        slide_id = data.get("slide_id")
        stage = data.get("stage", 1)
        learner = data.get("learner")
        history = data.get("history")
        tid = data.get("tid")
        if not isinstance(module, str) or (module not in deps.runtime.packs and module not in deps.runtime.packless):
            return _error("failed", 400)
        if not isinstance(question, str):
            return _error("failed", 400)
        question = question.strip()
        if not 1 <= len(question) <= (1000 if source == "spoken" else 500):
            return _error("failed", 400)
        if source not in ("spoken", "typed"):
            return _error("failed", 400)
        if slide_id is not None and not isinstance(slide_id, str):
            return _error("failed", 400)
        if not isinstance(stage, int) or isinstance(stage, bool):
            return _error("failed", 400)
        if learner is not None and not isinstance(learner, str):
            return _error("failed", 400)
        if history is not None and not _valid_history(history):
            return _error("failed", 400)
        if tid is not None and not isinstance(tid, str):
            return _error("failed", 400)
        if "voice" in data and not isinstance(data["voice"], bool):
            return _error("failed", 400)
        if "video" in data and not isinstance(data["video"], bool):
            return _error("failed", 400)
        requested = data.get("voice") is True
        learner = learner[:64] if learner is not None else None
        history = [{"question": h["question"], "answer": h["answer"]} for h in (history or [])][-3:]
        rt = deps.runtime
        pack = rt.packs.get(module)
        if pack is not None:
            slide = pack.slide(slide_id) if slide_id is not None else None
            if slide is not None:
                stage = max(1, min(stage, len(slide.stages)))
                log_slide, log_stage = slide.id, stage
            else:
                stage = 1
                log_slide, log_stage = None, None
            no_ask_here = slide is not None and not slide.ask
        else:
            slide = None
            stage = 1
            log_slide = slide_id if slide_id is not None and SLIDE_ID_RE.fullmatch(slide_id) else None
            log_stage = None
            no_ask_here = slide_id is not None and slide_id in rt.packless[module].no_ask
        ms_stt = pop_tid(tid) if tid is not None else None
        fields = dict(invite_name=inv.name, learner=learner, module=module, source=source,
                      slide_id=log_slide, stage=log_stage, question=question)

        def fail(code: str, status: int, **extra):
            deps.logdb.add(**fields, **extra, error=code, ms_stt=ms_stt,
                           ms_total=int(round((deps.clock() - started) * 1000)))
            return _error(code, status)

        if no_ask_here:
            return fail("not_here", 403)
        if not deps.gemma.ready():
            return fail("not_ready", 503)
        blocked = deps.limiter.start(inv.code, counted=inv.role != "owner")
        if blocked is not None:
            return fail(blocked, 429)
        try:
            result = answer_question(deps.gemma, rt, module, slide, stage, history, question,
                                     clock=deps.clock)
        except Exception:
            log.exception("answer failed")
            return fail("failed", 502)
        finally:
            deps.limiter.finish(inv.code)
        route_fields = dict(route_status=result.route_status, route_parts=list(result.route_parts),
                            parts_used=list(result.parts_used), budget=result.budget,
                            shrinks=result.shrinks, ms_route=result.ms_route)
        if result.error is not None or result.checked is None:
            return fail("failed", 502, ms_pick=result.ms_pick, ms_answer=result.ms_answer,
                        retried=result.retried, **route_fields)
        checked = result.checked
        extra_slide = f"{result.extra[0]}/{result.extra[1]}:{result.extra[2]}" if result.extra is not None else None
        if deps.voice is None:
            voice_status = "off_setting"
        else:
            try:
                voice_status = deps.voice.decide(inv, requested, checked)
            except Exception as exc:
                log.warning("voice decide failed: %s", type(exc).__name__)
                voice_status = "unhealthy"
        if deps.video is None:
            video_status = "off_setting"
        else:
            try:
                video_status = deps.video.decide(inv, data.get("video") is True, voice_status)
            except Exception as exc:
                log.warning("video decide failed: %s", type(exc).__name__)
                video_status = "unhealthy"
        row_id = deps.logdb.add(**fields, voice_status=voice_status, video_status=video_status, answer=checked.answer, in_scope=checked.in_scope,
                                basis=checked.basis, citations=list(checked.citations),
                                extra_slide=extra_slide, ms_pick=result.ms_pick,
                                ms_answer=result.ms_answer, retried=result.retried,
                                leaked=checked.leaked, ms_stt=ms_stt,
                                ms_total=int(round((deps.clock() - started) * 1000)), **route_fields)
        citations = []
        for cited in checked.citations:
            m, _, sid = cited.partition("/")
            cited_pack = rt.packs.get(m)
            cited_slide = cited_pack.slide(sid) if cited_pack is not None else None
            if cited_slide is not None:
                citations.append({"slide_id": cited_slide.id, "number": cited_slide.number,
                                  "title": cited_slide.title, "module": m, "label": cited_pack.label})
        response = {"id": row_id, "in_scope": checked.in_scope, "basis": checked.basis,
                    "answer": checked.answer, "citations": citations}
        if voice_status is None:
            try:
                speech_id = deps.voice.submit(inv, row_id, checked)
            except Exception as exc:
                log.warning("voice submit failed: %s", type(exc).__name__)
                speech_id = None
            planned = False
            if video_status is None and speech_id is not None:
                try:
                    planned = bool(deps.video.plan(inv, row_id, speech_id))
                except Exception as exc:
                    log.warning("video plan failed: %s", type(exc).__name__)
            if speech_id is None:
                try:
                    deps.logdb.update_voice(row_id, voice_status="busy")
                except Exception as exc:
                    log.warning("voice log update failed: %s", type(exc).__name__)
            else:
                response["speech_id"] = speech_id
            if video_status is None:
                if planned:
                    response["video"] = True
                else:
                    try:
                        deps.logdb.update_video(row_id, video_status="no_voice" if speech_id is None else "busy")
                    except Exception as exc:
                        log.warning("video log update failed: %s", type(exc).__name__)
        return jsonify(response)

    @app.get("/speech")
    def speech():
        if not key_ok():
            return _error("unauthorized", 401)
        inv = invite()
        if inv is None or deps.voice is None:
            return _error("gone", 404)
        speech_id = request.args.get("id", "")
        start = request.args.get("from")
        if start is not None:
            if not re.fullmatch(r"(0|[1-9][0-9]{0,11})", start):
                return _error("gone", 404)
            pcm = deps.voice.slice(speech_id, inv.name, int(start))
            if pcm is None:
                return _error("gone", 404)
            return Response(pcm, mimetype="application/octet-stream")
        p = request.args.get("p")
        played = 1 if p == "1" else 2 if p == "2" else None
        status = deps.voice.status(speech_id, inv.name, played)
        if status is None:
            return _error("gone", 404)
        return jsonify(status)

    @app.get("/video")
    def video():
        if not key_ok():
            return _error("unauthorized", 401)
        inv = invite()
        if inv is None or deps.video is None:
            return _error("gone", 404)
        if request.args.get("idle") == "1":
            data = deps.video.idle_for(inv)
            if data is None:
                return _error("gone", 404)
            return Response(data, mimetype="video/mp4")
        intro = request.args.get("intro")
        if intro is not None:
            data = deps.video.intro_for(inv, int(intro)) if re.fullmatch(r"[1-9][0-9]?", intro) else None
            if data is None:
                return _error("gone", 404)
            return Response(data, mimetype="video/mp4")
        speech_id = request.args.get("id", "")
        if not re.fullmatch(r"[0-9a-f]{32}", speech_id):
            return _error("gone", 404)
        first, last = request.args.get("from"), request.args.get("to")
        if first is not None or last is not None:
            pat = r"(0|[1-9][0-9]{0,5})"
            if first is None or last is None or not re.fullmatch(pat, first) or not re.fullmatch(pat, last):
                return _error("gone", 404)
            data = deps.video.chunks(speech_id, inv.name, int(first), int(last))
            if data is None:
                return _error("gone", 404)
            return Response(data, mimetype="video/mp4")
        p = request.args.get("p")
        fb = request.args.get("fb")
        status = deps.video.status(speech_id, inv.name, 1 if p == "1" else 2 if p == "2" else None,
                                   fb if fb in ("wait", "media_error") else None)
        if status is None:
            return _error("gone", 404)
        return jsonify(status)

    @app.get("/video-pcm")
    def video_pcm():
        if deps.video is None:
            return _error("gone", 404)
        given = request.headers.get("X-Video-Key", "")
        if not hmac.compare_digest(given.encode(), deps.video.key.encode()):
            return _error("unauthorized", 401)
        speech_id = request.args.get("id", "")
        start = request.args.get("from", "")
        if not re.fullmatch(r"[0-9a-f]{32}", speech_id) or not re.fullmatch(r"(0|[1-9][0-9]{0,11})", start):
            return _error("gone", 404)
        view = deps.video.pcm(speech_id, int(start))
        if view is None:
            return _error("gone", 404)
        response = Response(view.pcm, mimetype="application/octet-stream")
        response.headers["X-Samples"] = str(view.samples)
        response.headers["X-Done"] = "1" if view.done else "0"
        if view.rate is not None:
            response.headers["X-Sample-Rate"] = str(view.rate)
        return response

    @app.post("/feedback")
    def feedback():
        if not key_ok():
            return _error("unauthorized", 401)
        inv = invite()
        if inv is None or not has_header():
            return _error("forbidden", 403)
        data, bad = read_json()
        if bad is not None:
            return bad
        if not isinstance(data.get("id"), str) or data.get("rating") not in ("up", "down"):
            return _error("failed", 400)
        if not deps.logdb.set_rating(data["id"], inv.name, data["rating"]):
            return _error("failed", 404)
        return "", 204

    @app.get("/log", endpoint="log")
    def log_rows():
        if not key_ok():
            return _error("unauthorized", 401)
        inv = invite()
        if inv is None or inv.role != "owner":
            return _error("forbidden", 403)
        rows = deps.logdb.recent(limit=200, name=request.args.get("name") or None,
                                 module=request.args.get("module") or None)
        return jsonify({"rows": rows})

    return app
