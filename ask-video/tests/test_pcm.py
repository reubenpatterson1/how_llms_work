import os
import tempfile

import pytest
import requests
import urllib3

from video_service.pcm import (MAX_BODY, PcmError, PcmSource, PinnedAdapter, POLL_S, STALL_S,
                               read_fingerprint)

URL = "https://ask.test:8443/video-pcm"
KEY = "SENTINEL_NOT_A_REAL_KEY_000"
FP = "ab" * 32


class Resp:
    def __init__(self, status=200, body=b"", headers=None):
        self.status_code = status
        self.content = body
        self.headers = headers or {}

    def close(self):
        pass


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kw):
        self.calls.append((url, kw))
        r = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(r, Exception):
            raise r
        return r


class Time:
    def __init__(self):
        self.t = 0.0

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s


def source(responses):
    tm = Time()
    sess = FakeSession(responses)
    return PcmSource(URL, KEY, FP, session=sess, clock=tm.clock, sleep=tm.sleep), sess, tm


def pcm_resp(n, rate=24000, done=False):
    return Resp(200, b"\x01\x00" * n, {"X-Sample-Rate": str(rate), "X-Done": "1" if done else "0"})


def test_pull_sequence_and_done():
    src, sess, _ = source([pcm_resp(10), Resp(200, b"", {}), pcm_resp(5, done=True)])
    out = list(src.pull("sp1"))
    assert [(r, len(b), d) for r, b, d in out] == [(24000, 20, False), (24000, 10, True)]
    assert [kw["params"][1] for _, kw in sess.calls] == [("from", "0"), ("from", "10"),
                                                         ("from", "10")]


def test_header_params_and_verify_false():
    src, sess, _ = source([pcm_resp(1, done=True)])
    list(src.pull("sp1"))
    url, kw = sess.calls[0]
    assert url == URL
    assert kw["headers"]["X-Video-Key"] == KEY
    assert kw["params"] == [("id", "sp1"), ("from", "0")]
    assert kw["verify"] is False and kw["timeout"] == (2, 5)


def test_404_gone_and_request_error():
    src, _, _ = source([Resp(404)])
    with pytest.raises(PcmError, match="gone"):
        list(src.pull("x"))
    src, _, _ = source([Resp(500)])
    with pytest.raises(PcmError, match="request"):
        list(src.pull("x"))
    src, _, _ = source([requests.ConnectionError("boom")])
    with pytest.raises(PcmError, match="request"):
        list(src.pull("x"))


def test_stall_after_10s():
    src, sess, tm = source([pcm_resp(4), Resp(200, b"", {})])
    gen = src.pull("x")
    assert next(gen)[0] == 24000
    with pytest.raises(PcmError, match="stall"):
        next(gen)
    assert STALL_S <= tm.t <= STALL_S + POLL_S


def test_bad_rate():
    for rate in (7999, 48001):
        src, _, _ = source([pcm_resp(2, rate=rate)])
        with pytest.raises(PcmError, match="bad_rate"):
            list(src.pull("x"))
    src, _, _ = source([Resp(200, b"\x00\x00", {})])
    with pytest.raises(PcmError, match="bad_rate"):
        list(src.pull("x"))


def test_odd_length_body_is_bad_length():
    src, _, _ = source([Resp(200, b"\x00\x00\x00", {"X-Sample-Rate": "24000"})])
    with pytest.raises(PcmError, match="bad_length"):
        list(src.pull("x"))


def test_body_over_cap_is_too_big():
    class Raw:
        def read(self, n, decode_content=True):
            assert n == MAX_BODY + 1
            return b"\x00" * n

    r = Resp(200, b"", {"X-Sample-Rate": "24000"})
    r.raw = Raw()
    src, _, _ = source([r])
    with pytest.raises(PcmError, match="too_big"):
        list(src.pull("x"))


def test_get_disallows_redirects_and_redirect_is_request_error():
    src, sess, _ = source([Resp(302, b"", {"Location": "http://elsewhere.test/"})])
    with pytest.raises(PcmError, match="request"):
        list(src.pull("x"))
    assert sess.calls[0][1]["allow_redirects"] is False


def test_default_session_ignores_proxy_env(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "https://proxy.test:3128")
    src = PcmSource(URL, KEY, FP, session=None)
    assert src.session.trust_env is False
    assert src.session.rebuild_proxies(requests.Request("GET", URL).prepare(), {}) == {}


@pytest.mark.parametrize("bad", ["", None, "ab" * 31, "zz" * 32])
def test_pinned_adapter_requires_64_hex(bad):
    with pytest.raises(ValueError, match="bad fingerprint"):
        PinnedAdapter(bad)


def test_read_fingerprint_formats():
    hexs = "0123456789abcdef" * 4
    colon = ":".join(hexs[i:i + 2] for i in range(0, 64, 2)).upper()
    with tempfile.TemporaryDirectory() as d:
        def rd(text):
            p = os.path.join(d, "fp")
            with open(p, "w") as f:
                f.write(text)
            return read_fingerprint(p)

        assert rd(hexs + "\n") == hexs
        assert rd(colon) == hexs
        assert rd("sha256 Fingerprint=" + colon + "\n") == hexs
        with pytest.raises(ValueError, match="bad fingerprint"):
            rd(hexs[:63])


def test_pinned_adapter_sets_assert_fingerprint():
    a = PinnedAdapter(FP)
    assert a.poolmanager.connection_pool_kw["assert_fingerprint"] == FP


def test_default_session_is_pinned():
    src = PcmSource(URL, KEY, FP, session=None)
    ad = src.session.get_adapter("https://ask.test:8443/video-pcm")
    assert isinstance(ad, PinnedAdapter)
    assert ad.poolmanager.connection_pool_kw["assert_fingerprint"] == FP


def test_empty_body_without_rate_polls_again():
    src, sess, tm = source([Resp(200, b"", {"X-Done": "0"}), pcm_resp(3, done=True)])
    out = list(src.pull("x"))
    assert out == [(24000, b"\x01\x00" * 3, True)]
    assert len(sess.calls) == 2 and tm.t == POLL_S


def test_done_with_no_audio_yields_none_rate():
    src, sess, _ = source([Resp(200, b"", {"X-Done": "1"})])
    assert list(src.pull("x")) == [(None, b"", True)]
    assert len(sess.calls) == 1


def test_stop_ends_pull():
    src, sess, _ = source([pcm_resp(2)])
    flag = []
    gen = src.pull("x", stop=lambda: bool(flag))
    assert next(gen)[0] == 24000
    flag.append(1)
    assert list(gen) == []
    assert len(sess.calls) == 1


@pytest.mark.parametrize("exc", [urllib3.exceptions.ProtocolError("reset"),
                                 urllib3.exceptions.ReadTimeoutError(None, "u", "t")])
def test_mid_body_urllib3_errors_map_to_request(exc):
    class Raw:
        def read(self, n, decode_content=True):
            raise exc

    r = Resp(200, b"", {"X-Sample-Rate": "24000"})
    r.raw = Raw()
    src, _, _ = source([r])
    with pytest.raises(PcmError, match="request"):
        list(src.pull("x"))


def test_response_closed_on_error_status_and_identity_encoding():
    closed = []
    r = Resp(500)
    r.close = lambda: closed.append(1)
    src, sess, _ = source([r])
    with pytest.raises(PcmError, match="request"):
        list(src.pull("x"))
    assert closed == [1]
    assert sess.calls[0][1]["headers"]["Accept-Encoding"] == "identity"


@pytest.mark.parametrize("bad", ["http://ask.test/x", "", None, "ftp://ask.test"])
def test_url_must_be_https(bad):
    with pytest.raises(ValueError, match="https url required"):
        PcmSource(bad, KEY, FP, session=FakeSession([Resp(200)]))
