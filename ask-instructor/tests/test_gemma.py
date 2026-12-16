import pytest
import requests

from ask_service.gemma import GemmaClient, GemmaError, GemmaTimeout


class Resp:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, post_reply=None, get_reply=None):
        self.post_reply = post_reply
        self.get_reply = get_reply
        self.posts = []
        self.gets = []

    def post(self, url, json=None, timeout=None):
        self.posts.append((url, json, timeout))
        if isinstance(self.post_reply, Exception):
            raise self.post_reply
        return self.post_reply

    def get(self, url, timeout=None):
        self.gets.append((url, timeout))
        if isinstance(self.get_reply, Exception):
            raise self.get_reply
        return self.get_reply


def test_chat_returns_content():
    s = FakeSession(post_reply=Resp(200, {"choices": [{"message": {"content": "hi"}}]}))
    body = {"a": 1}
    assert GemmaClient("http://g/v1", "m", session=s).chat(body) == "hi"
    assert s.posts == [("http://g/v1/chat/completions", body, 60.0)]


def test_chat_timeout_override():
    s = FakeSession(post_reply=Resp(200, {"choices": [{"message": {"content": "hi"}}]}))
    GemmaClient("http://g/v1", "m", session=s).chat({}, timeout=10.0)
    assert s.posts[0][2] == 10.0


def test_chat_non_200_raises():
    s = FakeSession(post_reply=Resp(500, {}))
    with pytest.raises(GemmaError):
        GemmaClient("http://g/v1", "m", session=s).chat({})


def test_chat_bad_shape_raises():
    s = FakeSession(post_reply=Resp(200, {}))
    with pytest.raises(GemmaError):
        GemmaClient("http://g/v1", "m", session=s).chat({})


def test_chat_timeout_raises():
    s = FakeSession(post_reply=requests.Timeout("slow"))
    with pytest.raises(GemmaError):
        GemmaClient("http://g/v1", "m", session=s).chat({})


def test_ready_cached():
    now = [100.0]
    s = FakeSession(get_reply=Resp(200, {}))
    c = GemmaClient("http://g/v1", "m", session=s, clock=lambda: now[0])
    assert c.ready() is True
    now[0] += 1.0
    assert c.ready() is True
    assert s.gets == [("http://g/v1/models", 2)]
    now[0] += 5.1
    assert c.ready() is True
    assert len(s.gets) == 2
    s.get_reply = RuntimeError("down")
    now[0] += 5.1
    assert c.ready() is False


def test_non_200_carries_status():
    with pytest.raises(GemmaError) as e:
        GemmaClient("http://g/v1", "m", session=FakeSession(post_reply=Resp(400, {}))).chat({})
    assert e.value.status == 400 and not isinstance(e.value, GemmaTimeout)


def test_timeout_is_gemma_timeout():
    with pytest.raises(GemmaTimeout) as e:
        GemmaClient("http://g/v1", "m", session=FakeSession(post_reply=requests.Timeout("slow"))).chat({})
    assert e.value.status is None


def test_connection_error_is_plain_gemma_error():
    with pytest.raises(GemmaError) as e:
        GemmaClient("http://g/v1", "m", session=FakeSession(post_reply=requests.ConnectionError("down"))).chat({})
    assert not isinstance(e.value, GemmaTimeout) and e.value.status is None
