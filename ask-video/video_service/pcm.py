"""PCM puller pinned to the ask certificate by SHA-256 fingerprint (plan R70, R76)."""
import re
import time

import requests
import urllib3
from requests.adapters import HTTPAdapter
from urllib3.exceptions import InsecureRequestWarning

urllib3.disable_warnings(InsecureRequestWarning)

POLL_S = 0.2
STALL_S = 10.0
TIMEOUT = (2, 5)
MAX_BODY = 1 << 20

_HEX64 = re.compile(r"[0-9a-f]{64}")


def read_fingerprint(path):
    with open(path, "r", encoding="ascii") as f:
        text = f.read()
    if "=" in text:
        text = text.split("=", 1)[1]
    text = "".join(text.split()).replace(":", "").lower()
    if not _HEX64.fullmatch(text):
        raise ValueError("bad fingerprint")
    return text


class PinnedAdapter(HTTPAdapter):
    def __init__(self, fingerprint):
        if not isinstance(fingerprint, str) or not _HEX64.fullmatch(fingerprint):
            raise ValueError("bad fingerprint")
        self._fingerprint = fingerprint
        super().__init__()

    def init_poolmanager(self, *a, **kw):
        kw["assert_fingerprint"] = self._fingerprint
        return super().init_poolmanager(*a, **kw)


class PcmError(Exception):
    pass


class PcmSource:
    def __init__(self, url, key, fingerprint, session=None, clock=time.monotonic,
                 sleep=time.sleep):
        if not isinstance(url, str) or not url.startswith("https://"):
            raise ValueError("https url required")
        self.url = url
        self.key = key
        self.clock = clock
        self.sleep = sleep
        if session is None:
            session = requests.Session()
            session.trust_env = False  # a proxy would bypass the adapter's pin
            session.mount("https://", PinnedAdapter(fingerprint))
        self.session = session

    @staticmethod
    def _read_body(r):
        raw = getattr(r, "raw", None)
        if raw is None:
            body = r.content
        else:
            body = raw.read(MAX_BODY + 1, decode_content=True)
        if len(body) > MAX_BODY:
            raise PcmError("too_big")
        return body

    def pull(self, speech_id, stop=lambda: False):
        k = 0
        last_progress = self.clock()
        while True:
            if stop():
                return
            r = None
            try:
                r = self.session.get(self.url, params=[("id", speech_id), ("from", str(k))],
                                     headers={"X-Video-Key": self.key,
                                              "Accept-Encoding": "identity"},
                                     timeout=TIMEOUT, verify=False, allow_redirects=False,
                                     stream=True)
                if r.status_code == 404:
                    raise PcmError("gone")
                if r.status_code != 200:
                    raise PcmError("request")
                body = self._read_body(r)
            except (requests.RequestException, urllib3.exceptions.HTTPError):
                raise PcmError("request") from None
            finally:
                if r is not None:
                    r.close()
            done = r.headers.get("X-Done") == "1"
            if not body:
                if done:
                    yield (None, b"", True)
                    return
            else:
                try:
                    rate = int(r.headers.get("X-Sample-Rate"))
                except (TypeError, ValueError):
                    raise PcmError("bad_rate") from None
                if not 8000 <= rate <= 48000:
                    raise PcmError("bad_rate")
                if len(body) % 2:
                    raise PcmError("bad_length")
                k += len(body) // 2
                last_progress = self.clock()
                yield (rate, body, done)
                if done:
                    return
            if self.clock() - last_progress >= STALL_S:
                raise PcmError("stall")
            self.sleep(POLL_S)
