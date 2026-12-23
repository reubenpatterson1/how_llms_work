"""Video worker client and the in-memory video job store (listener of the voice service)."""
from __future__ import annotations

import hashlib
import logging
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import requests

from .voice import PcmView, _Frames, _HealthCache

log = logging.getLogger("ask_service")

IDENTITY = "reuben"
HEALTH_TTL = 5.0
HEALTH_TIMEOUT = 2
STREAM_TIMEOUT = (2, 10)
BUSY_RETRY_S = 0.3
STORE_MAX = 8
STORE_TTL = 600.0
MAX_JOB_BYTES = 8 * 1024 * 1024
MAX_FRAME = 2 * 1024 * 1024
VIDEO_THREADS = 4
SLOW_START_S = 5.0
JOB_TIMEOUT_S = 90.0
START_MIN_MS = 3000  # start buffer: 3 s gives F2 slack (owner lever, 2026-12-21)
START_PAD_MS = 1000
MS_PER_WORD = 420
CHUNK_MS = 1000
IDLE_MAX = 1_048_576
IDLE_RETRY_S = 30.0
SWEEP_S = 0.25
KEY_MIN = 32


class VideoError(Exception):
    pass


class VideoClient(_HealthCache):
    def __init__(self, base_url: str, key: str, cert_path: Path, session=None, clock=time.monotonic,
                 spawn=None, sleep=time.sleep):
        super().__init__(base_url, cert_path, session, clock, spawn)
        self.key = key
        self.sleep = sleep

    def _post(self, speech_id: str):
        try:
            return self.session.post(
                f"{self.base}/v1/stream",
                json={"speech_id": speech_id, "identity": IDENTITY},
                headers={"X-Video-Key": self.key},
                timeout=STREAM_TIMEOUT,
                verify=str(self.cert_path),
                stream=True,
                allow_redirects=False,
            )
        except (requests.RequestException, OSError):
            raise VideoError("request") from None

    def stream(self, speech_id: str) -> tuple[str, _Frames]:
        resp = self._post(speech_id)
        if resp.status_code == 503:
            resp.close()
            self.sleep(BUSY_RETRY_S)
            resp = self._post(speech_id)
            if resp.status_code == 503:
                resp.close()
                raise VideoError("busy")
        if not (resp.status_code == 200
                and resp.headers.get("Content-Type", "").startswith("application/octet-stream")
                and resp.headers.get("X-Video-Format") == "fmp4_framed"):
            resp.close()
            raise VideoError("bad_response")
        return resp.headers.get("X-Video-Mime"), _Frames(resp, max_frame=MAX_FRAME, even=False, error=VideoError)

    def idle(self) -> bytes | None:
        r = None
        try:
            r = self.session.get(f"{self.base}/v1/idle?identity={IDENTITY}", headers={"X-Video-Key": self.key},
                                 timeout=STREAM_TIMEOUT, verify=str(self.cert_path), stream=True, allow_redirects=False)
            if r.status_code == 200:
                data = r.raw.read(IDLE_MAX + 1)
                if len(data) <= IDLE_MAX:
                    return bytes(data)
        except Exception:
            pass
        finally:
            if r is not None:
                try:
                    r.close()
                except Exception:
                    pass
        return None


@dataclass
class VideoJob:
    speech_id: str
    invite_name: str
    row_id: str
    created: float
    speech_created: float | None = None
    state: str = "planned"
    status: str | None = None
    chunks: list[bytes] = field(default_factory=list)
    size: int = 0
    mime: str | None = None
    ready: bool = False
    ready_at: float | None = None
    started_at: float | None = None
    first_at: float | None = None
    frag_at: list[float] = field(default_factory=list)
    played: int | None = None
    fallback: str | None = None
    frames: object | None = None


class VideoService:
    def __init__(self, mode: str, client, voice, logdb, key: str, clock=time.monotonic, schedule=None):
        self.mode = mode
        self.client = client
        self.voice = voice
        self.logdb = logdb
        self.key = key
        self.clock = clock
        self._pooled = schedule is None
        self.schedule = schedule or self._schedule_pool
        self._lock = threading.Lock()
        self._jobs: dict[str, VideoJob] = {}
        self._active = 0
        self._pool: ThreadPoolExecutor | None = None
        self._idle_lock = threading.Lock()
        self._idle: bytes | None = None
        self._idle_next: float | None = None
        self.intros: list[bytes] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _schedule_pool(self, fn) -> None:
        if self._pool is None:
            raise RuntimeError("video service not started")
        self._pool.submit(fn)

    # ---- eligibility and planning ----

    def enabled_for(self, invite) -> bool:
        return self.mode == "1" or (self.mode == "owner" and invite.role == "owner")

    def available_for(self, invite) -> bool:
        return self.enabled_for(invite) and self.voice.available_for(invite) and self.client.healthy()

    def _purge_locked(self) -> None:
        now = self.clock()
        for sid in [s for s, j in self._jobs.items() if now - j.created > STORE_TTL]:
            del self._jobs[sid]

    def _has_room_locked(self) -> bool:
        self._purge_locked()
        return len(self._jobs) < STORE_MAX or any(j.state == "final" for j in self._jobs.values())

    def decide(self, invite, requested: bool, voice_status) -> str | None:
        if not self.enabled_for(invite):
            return "off_setting"
        if not requested:
            return "not_requested"
        if voice_status is not None:
            return "no_voice"
        if not self.client.healthy():
            return "unhealthy"
        with self._lock:
            if not self._has_room_locked():
                return "busy"
        return None

    def plan(self, invite, row_id: str, speech_id: str) -> bool:
        with self._lock:
            self._purge_locked()
            for job in list(self._jobs.values()):
                if job.invite_name == invite.name and job.state != "final":
                    self._finalize_locked(job, "superseded")
            if len(self._jobs) >= STORE_MAX:
                victim = next((s for s, j in self._jobs.items() if j.state == "final"), None)
                if victim is None:
                    return False
                del self._jobs[victim]
            self._jobs[speech_id] = VideoJob(speech_id, invite.name, row_id, self.clock())
            return True

    # ---- voice listener (called under the voice lock; takes only the video lock, defers all work) ----

    def render_started(self, speech_id: str, created: float) -> None:
        with self._lock:
            job = self._jobs.get(speech_id)
            if job is None or job.state != "planned":
                return
            job.state = "streaming"
            job.started_at = self.clock()
            job.speech_created = created
            if self._active >= VIDEO_THREADS:
                self._finalize_locked(job, "busy")
                return
            self._active += 1
        try:
            self.schedule(lambda: self._read(job))
        except Exception:
            with self._lock:
                self._active -= 1
                self._finalize_locked(job, "render_failed")

    def voice_final(self, speech_id: str, has_audio: bool) -> None:
        if has_audio:
            return
        with self._lock:
            job = self._jobs.get(speech_id)
            if job is not None and job.state != "final" and len(job.chunks) < 2:
                self._finalize_locked(job, "no_voice")

    # ---- reader ----

    def _read(self, job: VideoJob) -> None:
        try:
            self._read_stream(job)
        except Exception as exc:
            log.warning("video reader failed: %s", type(exc).__name__)
            with self._lock:
                self._finalize_locked(job, "partial" if len(job.chunks) > 1 else "render_failed")
        finally:
            with self._lock:
                self._active -= 1

    def _read_stream(self, job: VideoJob) -> None:
        with self._lock:
            if job.state == "final":
                return
        try:
            mime, frames = self.client.stream(job.speech_id)
        except VideoError as exc:
            with self._lock:
                self._finalize_locked(job, "busy" if str(exc) == "busy" else "render_failed")
            return
        except Exception:
            with self._lock:
                self._finalize_locked(job, "render_failed")
            return
        with self._lock:
            if job.state == "final":
                frames.close()
                return
            job.mime = mime
            job.frames = frames
        view = None
        seen = 0
        try:
            for index, frame in enumerate(frames):
                latest = None
                if index > 0:
                    latest = self.voice.view(job.speech_id, seen)   # no lock of ours is held
                    if latest is not None:
                        view = latest
                        seen = latest.samples
                with self._lock:
                    if job.state == "final":
                        return
                    if job.size + len(frame) > MAX_JOB_BYTES:
                        self._finalize_locked(job, "partial")
                        return
                    now = self.clock()
                    job.chunks.append(frame)
                    job.size += len(frame)
                    if index > 0:
                        job.frag_at.append(now)
                        if job.first_at is None:
                            job.first_at = now
                        self._eval_ready_locked(job, view)
            with self._lock:
                if job.state == "final":
                    return
                if len(job.chunks) > 1:
                    self._eval_ready_locked(job, view, ended=True)
                    self._finalize_locked(job, "ok")
                else:
                    self._finalize_locked(job, "render_failed")
        except Exception:
            with self._lock:
                self._finalize_locked(job, "partial" if len(job.chunks) > 1 else "render_failed")
        finally:
            try:
                frames.close()
            except Exception:
                pass

    @staticmethod
    def _speed(job: VideoJob) -> float:
        n = len(job.frag_at)
        if n >= 2:
            span = job.frag_at[-1] - job.frag_at[0]
            if span > 0:
                return (n - 1) / span
        return 1.0

    def _eval_ready_locked(self, job: VideoJob, view: PcmView | None, ended: bool = False) -> None:
        if job.ready:
            return
        media = max(0, len(job.chunks) - 1)
        if view is None:
            length = 0
        elif view.done:
            length = view.audio_ms
        else:
            length = max(view.audio_ms, (view.body_words or 0) * MS_PER_WORD)
        need = max(START_MIN_MS, math.ceil(length * (1 - self._speed(job))) + START_PAD_MS)
        if media * CHUNK_MS >= need or (ended and media > 0):
            job.ready = True
            if job.ready_at is None:
                job.ready_at = self.clock()

    # ---- deadlines ----

    def sweep(self) -> None:
        now = self.clock()
        with self._lock:
            waiting = [j.speech_id for j in self._jobs.values() if j.state == "streaming" and len(j.chunks) < 2]
        views = {sid: self.voice.view(sid) for sid in waiting}   # outside the video lock
        with self._lock:
            for job in list(self._jobs.values()):
                if job.state == "final":
                    continue
                view = views.get(job.speech_id)
                if (job.state == "streaming" and len(job.chunks) < 2 and view is not None
                        and view.ready_at is not None and now - view.ready_at >= SLOW_START_S):
                    self._finalize_locked(job, "slow_start")
                elif now - job.created >= JOB_TIMEOUT_S:
                    self._finalize_locked(job, "timeout")

    def _finalize_locked(self, job: VideoJob, status: str) -> None:
        if job.state == "final":
            return
        job.state = "final"
        job.status = status
        if job.frames is not None:
            try:
                job.frames.abort()   # closes only the response; the reader exits at its next read return
            except Exception:
                pass
        first_ms = None
        if job.first_at is not None and job.speech_created is not None:
            first_ms = int((job.first_at - job.speech_created) * 1000)
        chunks = max(0, len(job.chunks) - 1)
        try:
            self.logdb.update_video(job.row_id, video_status=status, ms_first_frame=first_ms, video_chunks=chunks)
        except Exception as exc:
            log.warning("video log write failed: %s", type(exc).__name__)
        ready_ms = underrun = "-"
        if job.ready_at is not None:
            if job.started_at is not None:
                ready_ms = int((job.ready_at - job.started_at) * 1000)
            underrun = int(all(at + 0.5 <= job.ready_at + k for k, at in enumerate(job.frag_at) if at > job.ready_at))
        speed = "%.2f" % self._speed(job) if len(job.frag_at) >= 2 else "-"
        tag = hashlib.sha256(job.row_id.encode()).hexdigest()[:8]
        log.info("video job tag=%s status=%s chunks=%d first_ms=%s start_to_ready_ms=%s speed=%s underrun_free=%s",
                 tag, status, chunks, "-" if first_ms is None else first_ms, ready_ms, speed, underrun)

    # ---- routes ----

    def _log_write(self, row_id: str, **fields) -> None:
        try:
            self.logdb.update_video(row_id, **fields)
        except Exception as exc:
            log.warning("video log write failed: %s", type(exc).__name__)

    def _get_locked(self, speech_id: str, invite_name: str) -> VideoJob | None:
        self._purge_locked()
        job = self._jobs.get(speech_id)
        return job if job is not None and job.invite_name == invite_name else None

    def status(self, speech_id: str, invite_name: str, played: int | None = None, fb: str | None = None) -> dict | None:
        with self._lock:
            job = self._get_locked(speech_id, invite_name)
            if job is None:
                return None
            if played in (1, 2) and job.played is None:
                job.played = played
                self._log_write(job.row_id, video_played=played)
            if fb in ("wait", "media_error") and job.fallback is None:
                job.fallback = fb
                self._log_write(job.row_id, video_fallback=fb)
            final = job.state == "final"
            if job.ready or (final and len(job.chunks) > 1):
                state = "ready"
            elif final:
                state = "off"
            else:
                state = "pending"
            return {"state": state, "chunks": len(job.chunks), "chunk_ms": CHUNK_MS, "mime": job.mime, "done": final}

    def chunks(self, speech_id: str, invite_name: str, k: int, n: int) -> bytes | None:
        with self._lock:
            job = self._get_locked(speech_id, invite_name)
            if job is None or not 0 <= k < n <= len(job.chunks):
                return None
            return b"".join(job.chunks[k:n])

    def pcm(self, speech_id: str, start: int) -> PcmView | None:
        with self._lock:
            self._purge_locked()
            job = self._jobs.get(speech_id)
            if job is None or job.state != "streaming":
                return None
        return self.voice.view(speech_id, start)

    def _fetch_idle(self) -> bytes | None:
        with self._idle_lock:
            if self._idle is not None:
                return self._idle
            now = self.clock()
            if self._idle_next is not None and now < self._idle_next:
                return None
            self._idle_next = now + IDLE_RETRY_S
        try:
            data = self.client.idle()
        except Exception:
            data = None
        if data is not None:
            with self._idle_lock:
                self._idle = data
        return data

    def idle_for(self, invite) -> bytes | None:
        if not self.enabled_for(invite):
            return None
        return self._fetch_idle()

    def intro_count(self, invite) -> int:
        return len(self.intros) if self.enabled_for(invite) else 0

    def intro_for(self, invite, n: int) -> bytes | None:
        return self.intros[n - 1] if 1 <= n <= self.intro_count(invite) else None

    # ---- lifecycle ----

    def _watchdog(self) -> None:
        while not self._stop.wait(SWEEP_S):
            try:
                self.sweep()
            except Exception as exc:
                log.warning("video sweep failed: %s", type(exc).__name__)

    def start(self) -> None:
        if self._pool is not None:
            return
        self._pool = ThreadPoolExecutor(VIDEO_THREADS)
        self._thread = threading.Thread(target=self._watchdog, daemon=True)
        self._thread.start()
        threading.Thread(target=self._fetch_idle, daemon=True).start()
        self.client.healthy()

    def stop(self, timeout: float = 5.0) -> bool:
        """Stop the watchdog; True if its thread has ended."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            return not self._thread.is_alive()
        return True


def load_intros(folder: Path) -> list[bytes]:
    clips: list[bytes] = []
    while True:
        path = folder / f"{len(clips) + 1}.mp4"
        try:
            with path.open("rb") as f:
                data = f.read(IDLE_MAX + 1)
        except FileNotFoundError:
            break
        except OSError as exc:
            log.warning("intro clip %s unreadable: %s", path.name, type(exc).__name__)
            break
        if not data or len(data) > IDLE_MAX:
            log.warning("intro clip %s is empty or over %d bytes", path.name, IDLE_MAX)
            break
        clips.append(data)
    log.info("intro clips loaded: %d", len(clips))
    return clips


def build_video(settings, voice, logdb, key_path: Path | None = None,
                cert_path: Path | None = None) -> VideoService | None:
    if settings.video == "0":
        return None
    key_path = key_path or settings.data_dir / "video.key"
    cert_path = cert_path or settings.data_dir / "video" / "cert.pem"
    reason = None
    key = ""
    if voice is None:
        reason = "voice is off"
    elif not settings.video_url.startswith("https://"):
        reason = "video_url must start with https://"
    elif not key_path.is_file():
        reason = f"key file {key_path.name} is missing"
    else:
        try:
            key = key_path.read_text().strip()
        except (OSError, UnicodeDecodeError):
            reason = f"key file {key_path.name} is unreadable"
        else:
            if len(key) < KEY_MIN:
                reason = f"key file {key_path.name} is too short"
            elif not cert_path.is_file():
                reason = f"cert file {cert_path.name} is missing"
    if reason:
        log.error("video disabled: %s", reason)
        return None
    service = VideoService(settings.video, VideoClient(settings.video_url, key, cert_path), voice, logdb, key)
    service.intros = load_intros(settings.data_dir / "video" / "intro")
    voice.listener = service
    return service
