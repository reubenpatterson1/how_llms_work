from __future__ import annotations

import threading
import time
from typing import Callable, Dict, List


class _KeyInfo:
    __slots__ = ("timestamps", "in_flight")

    def __init__(self) -> None:
        self.timestamps: List[float] = []
        self.in_flight: bool = False


class Limiter:
    """Per-key in-flight guard plus a per-hour cap on counted starts."""

    def __init__(self, per_hour: int = 30, clock: Callable[[], float] = time.monotonic) -> None:
        self._per_hour = per_hour
        self._clock = clock
        self._lock = threading.Lock()
        self._data: Dict[str, _KeyInfo] = {}

    def start(self, key: str, counted: bool) -> str | None:
        now = self._clock()
        with self._lock:
            info = self._data.setdefault(key, _KeyInfo())
            if info.in_flight:
                return "busy"
            if counted:
                cutoff = now - 3600
                info.timestamps = [t for t in info.timestamps if t > cutoff]
                if len(info.timestamps) >= self._per_hour:
                    return "rate"
                info.timestamps.append(now)
            info.in_flight = True
            return None

    def finish(self, key: str) -> None:
        with self._lock:
            info = self._data.get(key)
            if info:
                info.in_flight = False
