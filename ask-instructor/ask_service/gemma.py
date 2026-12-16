"""Client for the model server (OpenAI-compatible chat endpoint)."""
import time

import requests


class GemmaError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class GemmaTimeout(GemmaError):
    pass


class GemmaClient:
    def __init__(self, base_url: str, model: str, session=None, timeout: float = 60.0, clock=time.monotonic):
        self.base_url = base_url
        self.model = model
        self.session = session or requests.Session()
        self.timeout = timeout
        self.clock = clock
        self._ready_at: float | None = None
        self._ready_value = False

    def chat(self, body: dict, timeout: float | None = None) -> str:
        try:
            resp = self.session.post(f"{self.base_url}/chat/completions", json=body, timeout=timeout if timeout is not None else self.timeout)
        except requests.Timeout as e:
            raise GemmaTimeout(f"request timed out: {e!r}") from e
        except requests.RequestException as e:
            raise GemmaError(f"request failed: {e!r}") from e
        if resp.status_code != 200:
            raise GemmaError(f"model server returned {resp.status_code}", status=resp.status_code)
        try:
            content = resp.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise GemmaError("bad response shape") from e
        if not isinstance(content, str):
            raise GemmaError("bad response shape")
        return content

    def ready(self) -> bool:
        now = self.clock()
        if self._ready_at is not None and now - self._ready_at < 5.0:
            return self._ready_value
        try:
            value = self.session.get(f"{self.base_url}/models", timeout=2).status_code == 200
        except Exception:
            value = False
        self._ready_at = now
        self._ready_value = value
        return value
