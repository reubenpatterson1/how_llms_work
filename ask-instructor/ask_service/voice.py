"""Speech service client (health, framed PCM stream) and in-memory job store."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

import requests

from .spoken import MAX_RENDER_CHARS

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


class SpeechError(Exception):
    pass


def _spawn_thread(fn: Callable[[], None]) -> None:
    threading.Thread(target=fn, daemon=True).start()


def _read_exact(resp, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = resp.raw.read(n - len(buf))
        if not chunk:
            raise SpeechError("truncated")
        buf.extend(chunk)
    return bytes(buf)


class _Frames:
    """Iterator of PCM frames; close() closes the response even before the first read."""

    def __init__(self, resp):
        self._resp = resp
        self._gen = self._run()
        self._closed = False

    def _run(self) -> Iterator[bytes]:
        try:
            while True:
                n = int.from_bytes(_read_exact(self._resp, 4), "little")
                if n == 0:
                    return
                if n % 2 or n > MAX_FRAME_BYTES:
                    raise SpeechError("bad_frame")
                yield _read_exact(self._resp, n)
        except SpeechError:
            raise
        except Exception:
            raise SpeechError("stream") from None
        finally:
            self._close_resp()

    def __iter__(self):
        return self

    def __next__(self) -> bytes:
        return next(self._gen)

    def _close_resp(self) -> None:
        if not self._closed:
            self._closed = True
            self._resp.close()

    def close(self) -> None:
        self._gen.close()
        self._close_resp()


class SpeechClient:
    def __init__(self, base_url: str, key: str, cert_path: Path, session=None, clock=time.monotonic,
                 spawn=None, sleep=time.sleep):
        self.base = base_url.rstrip("/")
        self.key = key
        self.cert_path = cert_path
        self.session = session or requests.Session()
        self.clock = clock
        self.spawn = spawn or _spawn_thread
        self.sleep = sleep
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


# Memory is bounded by Task 8's 45 s job deadline x STORE_MAX jobs (about 7 MB of PCM per job).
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

    @property
    def samples(self) -> int:
        return len(self.pcm) // 2

    @property
    def audio_ms(self) -> int:
        return self.samples * 1000 // self.rate if self.rate else 0

    @property
    def final(self) -> bool:
        return self.state == "off" or self.done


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
