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
        self.url = url
        self.key = key
        self.clock = clock
        self.sleep = sleep
        if session is None:
            session = requests.Session()
            session.mount("https://", PinnedAdapter(fingerprint))
        self.session = session

    def pull(self, speech_id, stop=lambda: False):
        k = 0
        last_progress = self.clock()
        while True:
            if stop():
                return
            try:
                r = self.session.get(self.url, params=[("id", speech_id), ("from", str(k))],
                                     headers={"X-Video-Key": self.key}, timeout=TIMEOUT,
                                     verify=False)
            except requests.RequestException:
                raise PcmError("request")
            if r.status_code == 404:
                raise PcmError("gone")
            if r.status_code != 200:
                raise PcmError("request")
            body = r.content
            done = r.headers.get("X-Done") == "1"
            if not body:
                if done:
                    yield (None, b"", True)
                    return
            else:
                try:
                    rate = int(r.headers.get("X-Sample-Rate"))
                except (TypeError, ValueError):
                    raise PcmError("bad_rate")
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
