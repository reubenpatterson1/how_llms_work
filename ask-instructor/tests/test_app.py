import importlib
import io
import logging
import json
import shutil
import sys
from dataclasses import replace

import pytest
from flask import Flask

from ask_service.app import create_app
from ask_service.checks import LEAD_IN
from ask_service.config import from_env
from ask_service.gemma import GemmaError
from ask_service.stt import NoSpeech, SttError, TooLong
from conftest import OK, PICK, ROUTE

K = "k" * 32
H = {"X-Ask-Key": K, "X-Ask-Invite": "TESTER", "X-Requested-With": "ask-instructor"}
BODY = {"module": "part4", "question": "q", "source": "typed"}
AUDIO = b"\x1a\x45\xdf\xa3" + b"abc"


def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.data == b"ok"


def test_key_required(client):
    for path in ["/me?module=part4", "/log"]:
        assert client.get(path, headers={"X-Ask-Invite": "TESTER"}).status_code == 401
    r = client.post("/answer", headers={**H, "X-Ask-Key": "wrong"}, json=BODY)
    assert (r.status_code, r.get_json()) == (401, {"error": "unauthorized"})


def test_me(client):
    j = client.get("/me?module=part4", headers=H).get_json()
    assert j == {"allowed": True, "ready": True, "widget": "/ask-instructor/widget.js?v=1",
                 "label": "Module 4", "no_ask": ["s18"], "cross_part": False, "has_pack": True, "voice": False}
    assert client.get("/me?module=part4", headers={**H, "X-Ask-Invite": "nope"}).get_json() == {"allowed": False}
    assert client.get("/me?module=part9", headers=H).get_json() == {"allowed": False}


def test_answer_ok_and_logged(client, deps):
    deps.gemma.replies = [PICK, OK]
    r = client.post("/answer", headers=H, json={"module": "part4", "question": " Why two waves? ",
                                                "source": "typed", "slide_id": "s5", "stage": 2,
                                                "learner": "u_1"})
    j = r.get_json()
    assert r.status_code == 200 and j["in_scope"] is True and j["answer"] == "Two waves."
    assert j["basis"] == "slides"
    assert j["citations"] == [{"slide_id": "s5", "number": 2, "title": "The Build Agent's Pipeline",
                               "module": "part4", "label": "Module 4"}]
    row = deps.logdb.recent()[0]
    assert (row["id"], row["invite_name"], row["learner"], row["question"], row["extra_slide"],
            row["stage"]) == (j["id"], "Ana", "u_1", "Why two waves?", "part4/s0a:1", 2)
    assert (row["citations"], row["basis"], row["route_status"], row["route_parts"], row["parts_used"],
            row["budget"], row["shrinks"], row["ms_route"]) == (
        ["part4/s5"], "slides", "single", ["part4"], ["part4"], None, 0, 0)
    assert row["ms_total"] is not None and row["error"] is None


def test_answer_unknown_slide_and_stage_clamp(client, deps):
    deps.gemma.replies = [OK, OK, OK, OK]
    assert client.post("/answer", headers=H, json={**BODY, "slide_id": "zz", "stage": 4}).status_code == 200
    assert deps.logdb.recent()[0]["slide_id"] is None
    assert client.post("/answer", headers=H, json={**BODY, "slide_id": "s5", "stage": 9}).status_code == 200
    assert deps.logdb.recent()[0]["stage"] == 2


def test_answer_requires_header_and_invite(client):
    no_header = {k: v for k, v in H.items() if k != "X-Requested-With"}
    assert client.post("/answer", headers=no_header, json=BODY).status_code == 403
    assert client.post("/answer", headers={**H, "X-Ask-Invite": "nope"}, json=BODY).status_code == 403


def test_answer_bad_fields(client):
    for body in [{**BODY, "module": "part9"}, {**BODY, "question": "  "}, {**BODY, "question": "x" * 501},
                 {**BODY, "source": "sung"}, {**BODY, "history": "no"},
                 {**BODY, "history": [{"question": 1, "answer": "a"}]}, {**BODY, "stage": "two"}]:
        r = client.post("/answer", headers=H, json=body)
        assert r.status_code == 400 and r.get_json() == {"error": "failed"}


def test_answer_not_here(client, deps):
    deps.gemma.is_ready = False
    r = client.post("/answer", headers=H, json={**BODY, "question": "What is the answer to question 3?",
                                                "slide_id": "s18"})
    assert r.status_code == 403 and r.get_json() == {"error": "not_here"}
    assert deps.gemma.bodies == [] and deps.logdb.recent()[0]["error"] == "not_here"


def test_answer_not_ready(client, deps):
    deps.gemma.is_ready = False
    r = client.post("/answer", headers=H, json=BODY)
    assert (r.status_code, r.get_json()) == (503, {"error": "not_ready"})


def test_answer_model_failure(client, deps):
    deps.gemma.replies = ["x", "x", "y"]
    r = client.post("/answer", headers=H, json=BODY)
    assert (r.status_code, r.get_json()) == (502, {"error": "failed"})
    assert deps.logdb.recent()[0]["error"] == "failed" and "Traceback" not in r.get_data(as_text=True)
    assert deps.limiter.start("TESTER", True) is None


def test_second_call_in_flight_is_busy(client, deps):
    assert deps.limiter.start("TESTER", True) is None
    r = client.post("/answer", headers=H, json=BODY)
    assert (r.status_code, r.get_json()) == (429, {"error": "busy"})
    assert [x["error"] for x in deps.logdb.recent()] == ["busy"]


def test_rate_limit_and_owner_exempt(client, deps):
    for _ in range(30):
        deps.limiter.start("TESTER", True)
        deps.limiter.finish("TESTER")
    deps.gemma.replies = [OK] * 4
    r = client.post("/answer", headers=H, json=BODY)
    assert (r.status_code, r.get_json()) == (429, {"error": "rate"})
    for _ in range(30):
        deps.limiter.start("OWNER", True)
        deps.limiter.finish("OWNER")
    assert client.post("/answer", headers={**H, "X-Ask-Invite": "OWNER"}, json=BODY).status_code == 200


def test_transcribe_accepts_browser_types(client, deps):
    for ct in ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"]:
        r = client.post("/transcribe?module=part4", headers={**H, "Content-Type": ct}, data=AUDIO)
        j = r.get_json()
        assert r.status_code == 200 and j["text"] == "Why two waves?" and j["audio_seconds"] == 6.0
        assert len(j["tid"]) >= 16
    for ct, data in [("text/plain", b"abc"), ("audio/webm", b"")]:
        assert client.post("/transcribe?module=part4", headers={**H, "Content-Type": ct},
                           data=data).status_code == 400
    assert client.post("/transcribe?module=part9", headers={**H, "Content-Type": "audio/webm"},
                       data=AUDIO).status_code == 400


def test_transcribe_errors(client, deps):
    for exc, status, code in [(NoSpeech(), 422, "no_speech"), (TooLong(), 413, "too_long")]:
        deps.transcriber.raises = exc
        r = client.post("/transcribe?module=part4", headers={**H, "Content-Type": "audio/webm"}, data=AUDIO)
        assert (r.status_code, r.get_json()) == (status, {"error": code})
    r = client.post("/transcribe?module=part4", headers={**H, "Content-Type": "audio/webm"},
                    data=b"x" * 1_572_865)
    assert (r.status_code, r.get_json()) == (413, {"error": "too_long"})
    assert [x["error"] for x in deps.logdb.recent()] == ["too_long", "too_long", "no_speech"]
    assert deps.logdb.recent()[2]["question"] is None


def test_transcribe_garbage_is_failed(client, deps):
    deps.transcriber.raises = SttError("bad")
    r = client.post("/transcribe?module=part4", headers={**H, "Content-Type": "audio/webm"}, data=AUDIO)
    assert (r.status_code, r.get_json()) == (502, {"error": "failed"})
    assert "Traceback" not in r.get_data(as_text=True)
    deps.transcriber.raises = RuntimeError("boom")
    r = client.post("/transcribe?module=part4", headers={**H, "Content-Type": "audio/webm"}, data=AUDIO)
    assert (r.status_code, r.get_json()) == (502, {"error": "failed"})


def test_tid_links_stt_time(client, deps):
    tid = client.post("/transcribe?module=part4", headers={**H, "Content-Type": "audio/webm"},
                      data=AUDIO).get_json()["tid"]
    deps.gemma.replies = [OK, OK]
    client.post("/answer", headers=H, json={**BODY, "question": "Why two waves?", "source": "spoken",
                                            "tid": tid})
    assert deps.logdb.recent()[0]["ms_stt"] is not None


def test_feedback(client, deps):
    deps.gemma.replies = [OK, OK]
    i = client.post("/answer", headers=H, json=BODY).get_json()["id"]
    assert client.post("/feedback", headers=H, json={"id": i, "rating": "up"}).status_code == 204
    assert deps.logdb.recent()[0]["rating"] == "up"
    assert client.post("/feedback", headers={**H, "X-Ask-Invite": "OWNER"},
                       json={"id": i, "rating": "down"}).status_code == 404
    assert client.post("/feedback", headers=H, json={"id": i, "rating": "meh"}).status_code == 400


def test_log_owner_only(client, deps):
    assert client.get("/log", headers=H).status_code == 403
    deps.logdb.add(invite_name="Ana", module="part4")
    deps.logdb.add(invite_name="Bo", module="part1")
    O = {**H, "X-Ask-Invite": "OWNER"}
    assert client.get("/log", headers=O).get_json() == {"rows": deps.logdb.recent()}
    assert [r["invite_name"] for r in client.get("/log?name=Ana", headers=O).get_json()["rows"]] == ["Ana"]
    assert [r["module"] for r in client.get("/log?module=part1", headers=O).get_json()["rows"]] == ["part1"]


def test_no_store(client):
    assert client.get("/me?module=part4", headers=H).headers["Cache-Control"] == "no-store"


def test_build_deps(tmp_path, built_pack, monkeypatch):
    data = tmp_path / "datadir"
    shutil.copytree(built_pack, data / "packs" / "part4")
    (data / "rules.txt").write_text("Rules for {label}.\n{answer_policy}\n")
    (data / "canaries.txt").write_text("A\n\n  B  \n")
    (data / "service.key").write_text("k" * 32 + "\n")
    monkeypatch.setenv("ASK_DATA_DIR", str(data))
    monkeypatch.setenv("ASK_STT", "off")
    sys.modules.pop("ask_service.wsgi", None)
    try:
        wsgi = importlib.import_module("ask_service.wsgi")
        assert isinstance(wsgi.app, Flask)
        deps = wsgi.build_deps(from_env())
        assert deps.runtime.canaries == ("A", "B")
        assert deps.key == "k" * 32
        assert deps.runtime.system(True, ("part4",)).startswith("Rules for course.")
        assert type(deps.transcriber).__name__ == "OffTranscriber"
        (data / "service.key").write_text("short")
        try:
            wsgi.build_deps(from_env())
            raise AssertionError("expected RuntimeError")
        except RuntimeError:
            pass
    finally:
        sys.modules.pop("ask_service.wsgi", None)


def test_answer_unexpected_pipeline_error_is_logged(client, deps):
    deps.gemma.replies = [PICK, RuntimeError("boom")]
    r = client.post("/answer", headers=H, json=BODY)
    assert (r.status_code, r.get_json()) == (502, {"error": "failed"})
    assert "Traceback" not in r.get_data(as_text=True)
    assert deps.logdb.recent()[0]["error"] == "failed" and len(deps.logdb.recent()) == 1
    assert deps.limiter.start("TESTER", True) is None


def test_transcribe_body_without_length_is_bounded(client, deps):
    r = client.post("/transcribe?module=part4", headers={**H, "Content-Type": "audio/webm"},
                    environ_overrides={"wsgi.input": io.BytesIO(b"x" * 2_000_000),
                                       "wsgi.input_terminated": True},
                    content_length=None)
    assert (r.status_code, r.get_json()) == (413, {"error": "too_long"})
    assert deps.transcriber.calls == 0


def test_json_body_limits(client, deps):
    ct = "application/json"
    r = client.post("/answer", headers=H, data=b"{" + b" " * 70_000 + b"}", content_type=ct)
    assert (r.status_code, r.get_json()) == (413, {"error": "too_long"})
    assert deps.logdb.recent() == []
    r = client.post("/answer", headers=H, data=b"[" * 5000, content_type=ct)
    assert (r.status_code, r.get_json()) == (400, {"error": "failed"})
    assert client.post("/answer", headers=H, data=b"\xff\xfe", content_type=ct).status_code == 400
    assert client.post("/feedback", headers=H, data=b"[1]", content_type=ct).status_code == 400


def test_requested_with_must_match(client):
    r = client.post("/answer", headers={**H, "X-Requested-With": "something-else"}, json=BODY)
    assert (r.status_code, r.get_json()) == (403, {"error": "forbidden"})


def test_question_length_depends_on_source(client, deps):
    r = client.post("/answer", headers=H, json={**BODY, "question": "x" * 501})
    assert (r.status_code, r.get_json()) == (400, {"error": "failed"})
    tid = client.post("/transcribe?module=part4", headers={**H, "Content-Type": "audio/webm"},
                      data=AUDIO).get_json()["tid"]
    deps.gemma.replies = [PICK, OK, OK]
    r = client.post("/answer", headers=H, json={**BODY, "question": "x" * 900, "source": "spoken",
                                                "tid": tid})
    assert r.status_code == 200
    r = client.post("/answer", headers=H, json={**BODY, "question": "x" * 1001, "source": "spoken"})
    assert (r.status_code, r.get_json()) == (400, {"error": "failed"})


def test_transcribe_rejects_non_audio_container(client, deps):
    r = client.post("/transcribe?module=part4", headers={**H, "Content-Type": "audio/webm"},
                    data=b"#EXTM3U\n#EXT-X-VERSION:3\n")
    assert (r.status_code, r.get_json()) == (502, {"error": "failed"})
    assert deps.transcriber.calls == 0
    assert deps.logdb.recent()[0]["error"] == "failed"


def test_transcribe_accepts_mp4_container(client, deps):
    r = client.post("/transcribe?module=part4", headers={**H, "Content-Type": "audio/mp4"},
                    data=b"\x00\x00\x00\x18ftypmp42" + b"x" * 32)
    assert r.status_code == 200
    assert deps.transcriber.calls == 1


def test_transcribe_failure_is_logged_with_traceback(client, deps, caplog):
    deps.transcriber.raises = RuntimeError("boom")
    with caplog.at_level(logging.ERROR, logger="ask_service"):
        client.post("/transcribe?module=part4", headers={**H, "Content-Type": "audio/webm"}, data=AUDIO)
    assert any(r.name == "ask_service" and r.exc_info for r in caplog.records)


def test_build_deps_warns_without_canaries(tmp_path, built_pack, monkeypatch, caplog):
    data = tmp_path / "datadir"
    shutil.copytree(built_pack, data / "packs" / "part4")
    (data / "rules.txt").write_text("Rules for {label}.\n{answer_policy}\n")
    (data / "service.key").write_text("k" * 32 + "\n")
    monkeypatch.setenv("ASK_DATA_DIR", str(data))
    monkeypatch.setenv("ASK_STT", "off")
    sys.modules.pop("ask_service.wsgi", None)
    try:
        with caplog.at_level(logging.WARNING, logger="ask_service"):
            importlib.import_module("ask_service.wsgi")
        assert any("canaries.txt is missing or empty" in r.getMessage() for r in caplog.records)
    finally:
        sys.modules.pop("ask_service.wsgi", None)


def test_build_deps_rules_without_answer_policy_raises(tmp_path, built_pack, monkeypatch):
    data = tmp_path / "datadir"
    shutil.copytree(built_pack, data / "packs" / "part4")
    (data / "rules.txt").write_text("Rules for {label}.\n")
    (data / "service.key").write_text("k" * 32 + "\n")
    monkeypatch.setenv("ASK_DATA_DIR", str(data))
    monkeypatch.setenv("ASK_STT", "off")
    sys.modules.pop("ask_service.wsgi", None)
    try:
        try:
            importlib.import_module("ask_service.wsgi")
            raise AssertionError("expected RuntimeError")
        except RuntimeError:
            pass
    finally:
        sys.modules.pop("ask_service.wsgi", None)


def test_answer_response_keeps_v1_fields(client, deps):
    deps.gemma.replies = [PICK, OK]
    j = client.post("/answer", headers=H, json=BODY).get_json()
    assert j["in_scope"] is True and j["citations"][0]["slide_id"] == "s5" and set(j) == {"id", "in_scope", "basis", "answer", "citations"}


def test_me_packless(client2):
    assert client2.get("/me?module=part5", headers=H).get_json() == {"allowed": True, "ready": True,
        "widget": "/ask-instructor/widget.js?v=1", "label": "Part 5", "no_ask": ["quiz"], "cross_part": True, "has_pack": False, "voice": False}
    assert client2.get("/me?module=part4", headers=H).get_json()["cross_part"] is True


def test_answer_packless(client2, deps2):
    deps2.gemma.replies = [ROUTE("part4"), PICK, OK]
    j = client2.post("/answer", headers=H, json={**BODY, "module": "part5", "slide_id": "p5-where"}).get_json()
    assert j["citations"] == [{"slide_id": "s5", "number": 2, "title": "The Build Agent's Pipeline", "module": "part4", "label": "Module 4"}]
    row = deps2.logdb.recent()[0]
    assert (row["module"], row["slide_id"], row["stage"], row["route_status"]) == ("part5", "p5-where", None, "ok")
    deps2.gemma.replies = [ROUTE("part4"), PICK, OK]
    client2.post("/answer", headers=H, json={**BODY, "module": "part5", "slide_id": "bad id!"})
    assert deps2.logdb.recent()[0]["slide_id"] is None


def test_answer_packless_not_here(client2, deps2):
    r = client2.post("/answer", headers=H, json={**BODY, "module": "part5", "slide_id": "quiz"})
    assert (r.status_code, r.get_json()) == (403, {"error": "not_here"}) and deps2.gemma.bodies == []


def test_transcribe_packless_uses_fallback_terms(client2, deps2):
    deps2.runtime.packs["part4"] = replace(deps2.runtime.packs["part4"], terms=("Decompose",))
    assert client2.post("/transcribe?module=part5", headers={**H, "Content-Type": "audio/webm"}, data=AUDIO).status_code == 200
    assert deps2.transcriber.terms == ("Decompose",)


def test_answer_general_basis(client, deps):
    deps.gemma.replies = [PICK, json.dumps({"basis": "general", "answer": "LoRA adds adapters.", "citations": ["part4/s5"]})]
    j = client.post("/answer", headers=H, json=BODY).get_json()
    assert (j["basis"], j["in_scope"], j["citations"]) == ("general", False, []) and j["answer"].startswith(LEAD_IN)
    row = deps.logdb.recent()[0]
    assert (row["basis"], row["in_scope"]) == ("general", False)


def test_failed_answer_logs_route_fields(client2, deps2):
    deps2.gemma.replies = [ROUTE("part4", "part3"), PICK] + [GemmaError("x", status=400)] * 4
    r = client2.post("/answer", headers=H, json={**BODY, "slide_id": "s5"})
    row = deps2.logdb.recent()[0]
    assert r.status_code == 502 and (row["error"], row["budget"], row["shrinks"], row["route_status"]) == ("failed", "over", 3, "ok")


def test_answer_unknown_module(client2):
    assert client2.post("/answer", headers=H, json={**BODY, "module": "part9"}).status_code == 400


READY = {"state": "ready", "samples": 4, "rate": 24000, "audio_ms": 0, "done": True}


class FakeVoice:
    def __init__(self, decide=None, sid="s" * 32, avail=True): self.d, self.sid, self.avail, self.calls = decide, sid, avail, []
    def available_for(self, inv): return self.avail
    def decide(self, inv, requested, checked): self.calls.append(("decide", inv.name, requested, checked.basis)); return self.d
    def submit(self, inv, row_id, checked):
        self.calls.append(("submit", row_id, self.limiter.start(inv.code, counted=False))); self.limiter.finish(inv.code); return self.sid
    def status(self, sid, name, played=None):
        self.calls.append(("status", played)); return READY if (sid, name) == (self.sid, "Ana") else None
    def slice(self, sid, name, start):
        self.calls.append(("slice", start)); return b"PCMDATA!"[2 * start:] if (sid, name) == (self.sid, "Ana") and start <= 4 else None


def with_voice(deps, fv): fv.limiter = deps.limiter; deps.voice = fv; return create_app(deps).test_client()


def test_me_voice_flag(deps):
    assert with_voice(deps, FakeVoice()).get("/me?module=part4", headers=H).get_json()["voice"] is True
    deps.voice = None; assert create_app(deps).test_client().get("/me?module=part4", headers=H).get_json()["voice"] is False


@pytest.mark.parametrize("bad", [1, "true", None, {}])
def test_answer_voice_must_be_bool(client, bad):
    assert client.post("/answer", headers=H, json={**BODY, "voice": bad}).status_code == 400


def test_answer_without_voice_service_logs_off_setting(client, deps):
    deps.gemma.replies = [PICK, OK]; j = client.post("/answer", headers=H, json={**BODY, "voice": True}).get_json()
    assert "speech_id" not in j and deps.logdb.recent()[0]["voice_status"] == "off_setting"


def test_answer_queues_after_limiter_and_returns_speech_id(deps):
    fv = FakeVoice(); c = with_voice(deps, fv); deps.gemma.replies = [PICK, OK]
    j = c.post("/answer", headers=H, json={**BODY, "voice": True}).get_json()
    assert j["speech_id"] == "s" * 32 and set(j) == {"id", "in_scope", "basis", "answer", "citations", "speech_id"}
    assert fv.calls[0] == ("decide", "Ana", True, "slides") and fv.calls[1] == ("submit", j["id"], None)
    assert deps.logdb.recent()[0]["voice_status"] is None


def test_answer_ineligible_and_busy(deps):
    c = with_voice(deps, FakeVoice(decide="not_requested")); deps.gemma.replies = [PICK, OK]
    j = c.post("/answer", headers=H, json=BODY).get_json()
    assert "speech_id" not in j and deps.logdb.recent()[0]["voice_status"] == "not_requested"
    c = with_voice(deps, FakeVoice(sid=None)); deps.gemma.replies = [PICK, OK]
    assert "speech_id" not in c.post("/answer", headers=H, json={**BODY, "voice": True}).get_json()
    assert deps.logdb.recent()[0]["voice_status"] == "busy"


def test_speech_routes(deps):
    fv = FakeVoice(); c = with_voice(deps, fv); sid = "s" * 32
    assert c.get(f"/speech?id={sid}", headers={"X-Ask-Invite": "TESTER"}).status_code == 401
    r = c.get(f"/speech?id={sid}", headers=H); assert (r.status_code, r.get_json(), r.headers["Cache-Control"]) == (200, READY, "no-store")
    r = c.get(f"/speech?id={sid}&from=0", headers=H); assert (r.status_code, r.mimetype, r.data) == (200, "application/octet-stream", b"PCMDATA!")
    r = c.get(f"/speech?id={sid}&from=4", headers=H); assert (r.status_code, r.data) == (200, b"")
    for q in [f"id={sid}&from=5", f"id={sid}&from=-1", f"id={sid}&from=x", f"id={sid}&from=01", f"id={sid}&from=", "id=nope", "id=nope&from=0",
              f"id={sid}&from=%D9%A1", f"id={sid}&from=%2B1", f"id={sid}&from=0%0A"]:
        r = c.get(f"/speech?{q}", headers=H); assert (r.status_code, r.get_json()) == (404, {"error": "gone"}), q
    r = c.get(f"/speech?id={sid}", headers={**H, "X-Ask-Invite": "OWNER"}); assert r.status_code == 404
    r = c.get(f"/speech?id={sid}&from=0", headers={**H, "X-Ask-Invite": "OWNER"}); assert (r.status_code, r.get_json()) == (404, {"error": "gone"})
    r = c.get(f"/speech?id={sid}&from=0", headers=H)
    assert (r.headers["Cache-Control"], r.headers["Content-Length"]) == ("no-store", "8")
    for hdrs in ({"X-Ask-Key": K}, {"X-Ask-Key": K, "X-Ask-Invite": "nope"}):
        r = c.get(f"/speech?id={sid}", headers=hdrs); assert (r.status_code, r.get_json()) == (404, {"error": "gone"})
    for n in (13, 5000):
        r = c.get(f"/speech?id={sid}&from={'1' * n}", headers=H); assert (r.status_code, r.get_json()) == (404, {"error": "gone"}), n
    deps.voice = None; assert create_app(deps).test_client().get(f"/speech?id={sid}", headers=H).status_code == 404


def test_speech_p_marks_first_play_and_slices_never_mark(deps):
    fv = FakeVoice(); c = with_voice(deps, fv); sid = "s" * 32
    for q in ["", "&p=1", "&p=2", "&p=yes", "&from=0&p=1"]: c.get(f"/speech?id={sid}{q}", headers=H)
    assert [x for x in fv.calls if x[0] in ("status", "slice")] == [("status", None), ("status", 1), ("status", 2), ("status", None), ("slice", 0)]


def test_answer_requested_false_when_voice_missing_or_false(deps):
    fv = FakeVoice(decide="not_requested"); c = with_voice(deps, fv)
    for body in (BODY, {**BODY, "voice": False}):
        deps.gemma.replies = [PICK, OK]; assert c.post("/answer", headers=H, json=body).status_code == 200
    assert [x[2] for x in fv.calls if x[0] == "decide"] == [False, False]


class RaisingVoice(FakeVoice):
    def __init__(self, **raising):
        super().__init__(); self.raising = raising
    def _maybe(self, name):
        if name in self.raising: raise RuntimeError("secret")
    def available_for(self, inv): self._maybe("available_for"); return True
    def decide(self, inv, requested, checked): self._maybe("decide"); return super().decide(inv, requested, checked)
    def submit(self, inv, row_id, checked): self._maybe("submit"); return super().submit(inv, row_id, checked)


V1 = {"id", "in_scope", "basis", "answer", "citations"}


def test_me_survives_voice_exception(deps, caplog):
    c = with_voice(deps, RaisingVoice(available_for=1))
    with caplog.at_level(logging.WARNING, logger="ask_service"):
        r = c.get("/me?module=part4", headers=H)
    assert (r.status_code, r.get_json()["voice"]) == (200, False) and "secret" not in caplog.text


def test_answer_survives_decide_exception(deps, caplog):
    c = with_voice(deps, RaisingVoice(decide=1)); deps.gemma.replies = [PICK, OK]
    with caplog.at_level(logging.WARNING, logger="ask_service"):
        r = c.post("/answer", headers=H, json={**BODY, "voice": True})
    assert r.status_code == 200 and set(r.get_json()) == V1 and "secret" not in caplog.text
    assert deps.logdb.recent()[0]["voice_status"] == "unhealthy"


def test_answer_survives_submit_exception(deps, caplog):
    c = with_voice(deps, RaisingVoice(submit=1)); deps.gemma.replies = [PICK, OK]
    with caplog.at_level(logging.WARNING, logger="ask_service"):
        r = c.post("/answer", headers=H, json={**BODY, "voice": True})
    assert r.status_code == 200 and set(r.get_json()) == V1 and "secret" not in caplog.text
    assert deps.logdb.recent()[0]["voice_status"] == "busy"


def _voice_data_dir(tmp_path, built_pack, monkeypatch, key=True):
    data = tmp_path / "datadir"
    shutil.copytree(built_pack, data / "packs" / "part4")
    (data / "rules.txt").write_text("Rules for {label}.\n{answer_policy}\n")
    (data / "service.key").write_text("k" * 32 + "\n")
    (data / "voice").mkdir()
    (data / "voice" / "cert.pem").write_text("not a real cert\n")
    if key:
        (data / "voice.key").write_text("SENTINEL_NOT_A_REAL_KEY_000".ljust(40, "0") + "\n")
    for k, v in {"ASK_DATA_DIR": str(data), "ASK_STT": "off", "ASK_VOICE": "1",
                 "ASK_VOICE_URL": "https://127.0.0.1:8450"}.items():
        monkeypatch.setenv(k, v)


def test_wsgi_builds_and_starts_voice_once(tmp_path, built_pack, monkeypatch):
    from ask_service.voice import VoiceService
    starts = []
    monkeypatch.setattr(VoiceService, "start", lambda self: starts.append(self))
    _voice_data_dir(tmp_path, built_pack, monkeypatch)
    sys.modules.pop("ask_service.wsgi", None)
    try:
        wsgi = importlib.import_module("ask_service.wsgi")
        assert wsgi._deps.voice is not None and starts == [wsgi._deps.voice]
    finally:
        sys.modules.pop("ask_service.wsgi", None)


def test_wsgi_without_voice_key_still_imports(tmp_path, built_pack, monkeypatch):
    _voice_data_dir(tmp_path, built_pack, monkeypatch, key=False)
    sys.modules.pop("ask_service.wsgi", None)
    try:
        wsgi = importlib.import_module("ask_service.wsgi")
        assert wsgi._deps.voice is None
    finally:
        sys.modules.pop("ask_service.wsgi", None)


def test_dockerfile_cmd_never_preloads_or_reloads():
    from pathlib import Path
    cmd = [l for l in (Path(__file__).parent.parent / "Dockerfile").read_text().splitlines() if l.startswith("CMD")]
    assert len(cmd) == 1 and "--preload" not in cmd[0] and "--reload" not in cmd[0]
