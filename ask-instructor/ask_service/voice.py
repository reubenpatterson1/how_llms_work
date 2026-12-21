"""Speech service client (health, framed PCM stream) and in-memory job store."""
from __future__ import annotations

import logging
import secrets
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

import requests

from .spoken import JUDGE_TIMEOUT, MAX_RENDER_CHARS, judge_body, parse_faithful, prepare, rewrite

log = logging.getLogger("ask_service")

VOICE_NAME = "reuben"
VOICE_STYLE = "teacher_warm"
HEALTH_TTL = 5.0
HEALTH_TIMEOUT = 2
RENDER_TIMEOUT = (2, 15)
STORE_TTL = 600.0
STORE_MAX = 32
START_BUFFER_MS = 2000
MIN_RATE = 8000
MAX_RATE = 48000
MAX_FRAME_BYTES = 4 * 1024 * 1024
BUSY_RETRY_S = 0.3
REWRITE_WORKERS = 2
QUEUE_CAP = 3
MAX_WAIT = 8.0
MAX_AGE = 15.0
JOB_DEADLINE = 45.0
MAX_PCM_SECONDS = 60
KEY_MIN = 32


class SpeechError(Exception):
    pass


def _spawn_thread(fn: Callable[[], None]) -> None:
    threading.Thread(target=fn, daemon=True).start()


def _read_exact(resp, n: int, error=SpeechError) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = resp.raw.read(n - len(buf))
        if not chunk:
            raise error("truncated")
        buf.extend(chunk)
    return bytes(buf)


class _Frames:
    """Iterator of PCM frames; close() closes the response even before the first read."""

    def __init__(self, resp, max_frame: int = MAX_FRAME_BYTES, even: bool = True, error=None):
        self._resp = resp
        self._max_frame = max_frame
        self._even = even
        self._error = error or SpeechError
        self.complete = False
        self._gen = self._run()
        self._close_lock = threading.Lock()
        self._closed = False

    def _run(self) -> Iterator[bytes]:
        try:
            while True:
                n = int.from_bytes(_read_exact(self._resp, 4, self._error), "little")
                if n == 0:
                    self.complete = True
                    return
                if (self._even and n % 2) or n > self._max_frame:
                    raise self._error("bad_frame")
                yield _read_exact(self._resp, n, self._error)
        except self._error:
            raise
        except Exception:
            raise self._error("stream") from None
        finally:
            self._close_resp()

    def __iter__(self):
        return self

    def __next__(self) -> bytes:
        return next(self._gen)

    def _close_resp(self) -> None:
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
        self._resp.close()

    def abort(self) -> None:
        # Closes only the response; safe to call from another thread while the generator runs.
        # resp.close() waits on the buffer lock a blocked reader holds, so shut the socket's read side first.
        try:
            shutdown = getattr(getattr(self._resp, "raw", None), "shutdown", None)
            if shutdown is not None:
                shutdown()
        except Exception:
            pass
        self._close_resp()

    def close(self) -> None:
        self._gen.close()
        self._close_resp()


class _HealthCache:
    def __init__(self, base_url: str, cert_path: Path, session=None, clock=time.monotonic, spawn=None):
        self.base = base_url.rstrip("/")
        self.cert_path = cert_path
        self.session = session or requests.Session()
        self.clock = clock
        self.spawn = spawn or _spawn_thread
        self._lock = threading.Lock()
        self._healthy = False
        self._checked: float | None = None
        self._in_flight = False

    def healthy(self) -> bool:
        with self._lock:
            stale = self._checked is None or self.clock() - self._checked > HEALTH_TTL
            start = stale and not self._in_flight
            if start:
                self._in_flight = True
            value = self._healthy
        if start:
            try:
                self.spawn(self.refresh)
            except BaseException:
                with self._lock:
                    self._in_flight = False
                raise
        return value

    def refresh(self) -> bool:
        try:
            r = self.session.get(f"{self.base}/healthz", timeout=HEALTH_TIMEOUT, verify=str(self.cert_path))
            ok = r.status_code == 200
        except Exception:  # includes OSError from a missing cert file
            ok = False
        with self._lock:
            self._healthy = ok
            self._checked = self.clock()
            self._in_flight = False
        return ok


class SpeechClient(_HealthCache):
    def __init__(self, base_url: str, key: str, cert_path: Path, session=None, clock=time.monotonic,
                 spawn=None, sleep=time.sleep):
        super().__init__(base_url, cert_path, session, clock, spawn)
        self.key = key
        self.sleep = sleep

    def _post(self, text: str):
        try:
            return self.session.post(
                f"{self.base}/v1/stream",
                json={"text": text, "voice": VOICE_NAME, "style": VOICE_STYLE},
                headers={"X-Voice-Key": self.key},
                timeout=RENDER_TIMEOUT,
                verify=str(self.cert_path),
                stream=True,
            )
        except (requests.RequestException, OSError):
            raise SpeechError("request") from None

    def stream(self, text: str) -> tuple[int, Iterator[bytes]]:
        if len(text) > MAX_RENDER_CHARS:
            raise SpeechError("too_long")
        resp = self._post(text)
        if resp.status_code == 503:
            resp.close()
            self.sleep(BUSY_RETRY_S)
            resp = self._post(text)
        rate = None
        if resp.status_code == 200 and resp.headers.get("Content-Type", "").startswith("application/octet-stream"):
            try:
                rate = int(resp.headers.get("X-Sample-Rate", ""))
            except ValueError:
                rate = None
        if rate is None or not MIN_RATE <= rate <= MAX_RATE:
            resp.close()
            raise SpeechError("bad_response")
        return rate, _Frames(resp)


# Memory is bounded by STORE_MAX jobs x (the 60 s PCM cap plus at most one frame of MAX_FRAME_BYTES, 4 MiB).
@dataclass
class Job:
    speech_id: str
    invite_name: str
    row_id: str
    basis: str
    written: str
    reference: str
    created: float
    state: str = "pending"
    pcm: bytearray = field(default_factory=bytearray)
    rate: int | None = None
    done: bool = False
    reason: str | None = None
    enqueued: float | None = None
    rendering: bool = False
    spoken: str | None = None
    body_words: int | None = None
    retried: bool = False
    shortened: bool = False
    ms_rewrite: int | None = None
    ms_first_audio: int | None = None
    ms_first_chunk: int | None = None
    ms_done: int | None = None
    render_ms: int | None = None
    frame_ms: list[int] = field(default_factory=list)
    frame_samples: list[int] = field(default_factory=list)
    played: int | None = None
    ready_at: float | None = None

    @property
    def samples(self) -> int:
        return len(self.pcm) // 2

    @property
    def audio_ms(self) -> int:
        return self.samples * 1000 // self.rate if self.rate else 0

    @property
    def final(self) -> bool:
        return self.state == "off" or self.done


@dataclass(frozen=True)
class PcmView:
    pcm: bytes
    rate: int | None
    samples: int
    done: bool
    audio_ms: int
    body_words: int | None
    ready_at: float | None
    created: float


class JobStore:
    def __init__(self, clock, ttl: float = STORE_TTL, cap: int = STORE_MAX):
        self.clock = clock
        self.ttl = ttl
        self.cap = cap
        self._jobs: dict[str, Job] = {}

    def purge(self) -> None:
        now = self.clock()
        for sid in [s for s, j in self._jobs.items() if now - j.created > self.ttl]:
            del self._jobs[sid]

    def get(self, speech_id: str) -> Job | None:
        self.purge()
        return self._jobs.get(speech_id)

    def has_room(self) -> bool:
        self.purge()
        return len(self._jobs) < self.cap or any(j.final for j in self._jobs.values())

    def add(self, job: Job) -> bool:
        self.purge()
        if len(self._jobs) >= self.cap:
            victim = next((s for s, j in self._jobs.items() if j.final), None)
            if victim is None:
                return False
            del self._jobs[victim]
        self._jobs[job.speech_id] = job
        return True

    def jobs(self) -> list[Job]:
        return list(self._jobs.values())


def reference_text(runtime, checked) -> str:
    parts = [checked.answer]
    if checked.basis == "slides":
        for cite in checked.citations:
            module, _, slide_id = cite.partition("/")
            pack = runtime.packs.get(module)
            slide = pack.slide(slide_id) if pack else None
            if slide:
                parts.extend(st.text for st in slide.stages)
    return "\n".join(parts)


class VoiceService:
    def __init__(self, mode: str, gemma, speech, runtime, logdb, model: str, judge: bool = False,
                 clock=time.monotonic, schedule=None):
        self.mode = mode
        self.gemma = gemma
        self.speech = speech
        self.runtime = runtime
        self.logdb = logdb
        self.model = model
        self.judge = judge
        self.clock = clock
        self._pooled = schedule is None
        self.schedule = schedule or self._schedule_pool
        self._store = JobStore(clock)
        self._queue: deque[Job] = deque()
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._pool: ThreadPoolExecutor | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.listener = None

    def _notify(self, name: str, *args) -> None:
        if self.listener is None:
            return
        try:
            getattr(self.listener, name)(*args)
        except Exception as exc:
            log.warning("video listener failed: %s", type(exc).__name__)

    def _schedule_pool(self, fn) -> None:
        self._pool.submit(fn)

    def _ms(self, since: float) -> int:
        return int((self.clock() - since) * 1000)

    def enabled_for(self, invite) -> bool:
        return self.mode == "1" or (self.mode == "owner" and invite.role == "owner")

    def available_for(self, invite) -> bool:
        return self.enabled_for(invite) and self.speech.healthy()

    def decide(self, invite, requested: bool, checked) -> str | None:
        if not self.enabled_for(invite):
            return "off_setting"
        if not requested:
            return "not_requested"
        if checked.basis not in ("slides", "general") or checked.leaked:
            return "skipped_basis"
        if not self.speech.healthy():
            return "unhealthy"
        with self._lock:
            others = sum(1 for j in self._queue if j.invite_name != invite.name)
            if not self._store.has_room() or others >= QUEUE_CAP:
                return "busy"
        return None

    def _finalize_locked(self, job: Job, reason: str) -> None:
        # update_voice (sqlite, 10 s busy timeout) runs under the service lock per the brief, so a slow
        # write may stall status/slice polls for up to 10 s (accepted).
        if job.final:
            return
        job.reason = reason
        if job.samples == 0:
            job.state = "off"
        else:
            job.state = "ready"
            if job.ms_first_chunk is None:
                job.ms_first_chunk = self._ms(job.created)
                job.ready_at = self.clock()
        job.done = True
        job.rendering = False
        self._notify("voice_final", job.speech_id, job.samples > 0)
        if reason == "superseded" and job.ms_rewrite is None:
            self._log_write(job.row_id, voice_status=reason)
            return
        self._log_write(
            job.row_id, voice_status=reason, spoken=(None if reason == "check_canary" else job.spoken),
            voice_retried=job.retried, voice_shortened=job.shortened, ms_rewrite=job.ms_rewrite,
            ms_first_chunk=job.ms_first_chunk)

    def _log_write(self, row_id: str, **fields) -> None:
        try:
            self.logdb.update_voice(row_id, **fields)
        except Exception as exc:
            log.warning("voice log write failed: %s", type(exc).__name__)

    def _finalize(self, job: Job, reason: str) -> None:
        with self._lock:
            self._finalize_locked(job, reason)

    def submit(self, invite, row_id: str, checked) -> str | None:
        if self._pooled and self._pool is None:
            raise RuntimeError("voice service not started")
        with self._lock:
            for job in self._store.jobs():
                if job.invite_name == invite.name and not job.final and not job.rendering:
                    if job in self._queue:
                        self._queue.remove(job)
                    self._finalize_locked(job, "superseded")
            if not self._store.has_room():
                return None
            speech_id = secrets.token_hex(16)
            job = Job(speech_id, invite.name, row_id, checked.basis, checked.answer,
                      reference_text(self.runtime, checked), self.clock())
            if not self._store.add(job):
                return None
        self.schedule(lambda: self.run_rewrite(speech_id))
        return speech_id

    def run_rewrite(self, speech_id: str) -> None:
        try:
            self._run_rewrite(speech_id)
        except Exception as exc:
            log.warning("voice rewrite failed: %s", type(exc).__name__)
            with self._lock:
                job = self._store.get(speech_id)
                if job is not None:
                    self._finalize_locked(job, "rewrite_failed")

    def _run_rewrite(self, speech_id: str) -> None:
        with self._lock:
            job = self._store.get(speech_id)
            if job is None or job.final:
                return
        rw = rewrite(self.gemma.chat, self.model, job.written, job.basis, self.clock)
        with self._lock:
            if job.final:
                return
            job.retried = rw.retried
            job.ms_rewrite = rw.ms
        if rw.status is not None:
            self._finalize(job, "rewrite_failed")
            return
        prepared = prepare(rw.body, job.written, job.reference, job.basis, speech_id, self.runtime.canaries)
        if prepared.status is not None:
            with self._lock:
                job.spoken = prepared.spoken
                job.shortened = prepared.shortened
                self._finalize_locked(job, prepared.status)
            return
        if len(prepared.spoken) > MAX_RENDER_CHARS:
            with self._lock:
                job.spoken = prepared.spoken
                job.shortened = prepared.shortened
                self._finalize_locked(job, "render_failed")
            return
        if self.judge:
            try:
                faithful = parse_faithful(self.gemma.chat(judge_body(self.model, job.written, prepared.spoken),
                                                          JUDGE_TIMEOUT)) is True
            except Exception:
                faithful = False
            if not faithful:
                with self._lock:
                    job.spoken = prepared.spoken
                    job.shortened = prepared.shortened
                    self._finalize_locked(job, "check_judge")
                return
        with self._lock:
            if job.final:
                return
            job.spoken = prepared.spoken
            job.shortened = prepared.shortened
            job.body_words = prepared.body_words
            if len(self._queue) >= QUEUE_CAP:
                self._finalize_locked(job, "busy")
                return
            job.enqueued = self.clock()
            self._queue.append(job)
            self._cond.notify()

    def render_next(self, timeout: float | None = 0) -> bool:
        """Render one queued job. timeout=None (like 0) means do not wait for a job."""
        with self._lock:
            if not self._queue and timeout:
                self._cond.wait(timeout)
            job = None
            while self._queue:
                cand = self._queue.popleft()
                if cand.final:
                    continue
                job = cand
                break
            if job is None:
                return False
            now = self.clock()
            if now - job.enqueued > MAX_WAIT or now - job.created > MAX_AGE:
                self._finalize_locked(job, "busy")
                return True
            job.rendering = True
            self._notify("render_started", job.speech_id, job.created)
        t0 = self.clock()
        frames = None
        try:
            try:
                rate, frames = self.speech.stream(job.spoken)
            except SpeechError:
                job.render_ms = self._ms(t0)
                self._finalize(job, "render_failed")
                return True
            reason = None
            try:
                for frame in frames:
                    with self._lock:
                        if job.rate is None:
                            job.rate = rate
                        job.pcm.extend(frame)
                        job.frame_ms.append(self._ms(job.created))
                        job.frame_samples.append(job.samples)
                        if job.ms_first_audio is None:
                            job.ms_first_audio = job.frame_ms[-1]
                        if job.state == "pending" and job.audio_ms >= START_BUFFER_MS:
                            job.state = "ready"
                            job.ms_first_chunk = self._ms(job.created)
                            job.ready_at = self.clock()
                    if self.clock() - job.created > JOB_DEADLINE:
                        frames.close()
                        reason = "timeout"
                        break
                    if job.samples > MAX_PCM_SECONDS * rate:
                        frames.close()
                        reason = "partial"
                        break
                else:
                    job.ms_done = self._ms(job.created)
                    reason = "ok"
            except SpeechError:
                reason = "partial" if job.samples > 0 else "render_failed"
            job.render_ms = self._ms(t0)
            self._finalize(job, reason)
        except Exception as exc:
            log.warning("voice render failed: %s", type(exc).__name__)
            if frames is not None:
                try:
                    frames.close()
                except Exception:
                    pass
            self._finalize(job, "partial" if job.samples > 0 else "render_failed")
        return True

    def status(self, speech_id: str, invite_name: str, played: int | None = None) -> dict | None:
        with self._lock:
            job = self._store.get(speech_id)
            if job is None or job.invite_name != invite_name:
                return None
            if played in (1, 2) and job.played is None:
                job.played = played
                self._log_write(job.row_id, voice_played=played)
            return {"state": job.state, "samples": job.samples, "rate": job.rate,
                    "audio_ms": job.audio_ms, "done": job.done}

    def slice(self, speech_id: str, invite_name: str, start: int) -> bytes | None:
        with self._lock:
            job = self._store.get(speech_id)
            if job is None or job.invite_name != invite_name or not 0 <= start <= job.samples:
                return None
            return bytes(job.pcm[2 * start:2 * job.samples])

    def view(self, speech_id: str, start: int = 0) -> PcmView | None:
        with self._lock:
            job = self._store.get(speech_id)
            if job is None or not 0 <= start <= job.samples:
                return None
            return PcmView(bytes(job.pcm[2 * start:2 * job.samples]), job.rate, job.samples, job.done,
                           job.audio_ms, job.body_words, job.ready_at, job.created)

    def _render_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.render_next(timeout=1.0)
            except Exception as exc:
                log.warning("voice render loop error: %s", type(exc).__name__)
                time.sleep(0.1)

    def start(self) -> None:
        if self._pool is not None:
            return
        self._pool = ThreadPoolExecutor(REWRITE_WORKERS)
        self._thread = threading.Thread(target=self._render_loop, daemon=True)
        self._thread.start()
        self.speech.healthy()

    def stop(self, timeout: float = 5.0) -> bool:
        """Stop the render loop (used by the eval harness); True if its thread has ended."""
        self._stop.set()
        with self._lock:
            self._cond.notify_all()
        if self._thread is not None:
            self._thread.join(timeout)
            return not self._thread.is_alive()
        return True


def build_voice(settings, runtime, gemma, logdb, key_path: Path | None = None,
                cert_path: Path | None = None) -> VoiceService | None:
    if settings.voice == "0":
        return None
    key_path = key_path or settings.data_dir / "voice.key"
    cert_path = cert_path or settings.data_dir / "voice" / "cert.pem"
    reason = None
    if not settings.voice_url.startswith("https://"):
        reason = "voice_url must start with https://"
    elif not key_path.is_file():
        reason = f"key file {key_path.name} is missing"
    else:
        try:
            key = key_path.read_text().strip()
        except OSError:
            key = ""
        if len(key) < KEY_MIN:
            reason = f"key file {key_path.name} is too short"
        elif not cert_path.is_file():
            reason = f"cert file {cert_path.name} is missing"
    if reason:
        log.error("voice disabled: %s", reason)
        return None
    speech = SpeechClient(settings.voice_url, key, cert_path)
    return VoiceService(settings.voice, gemma, speech, runtime, logdb, settings.gemma_model,
                        judge=settings.voice_judge)
