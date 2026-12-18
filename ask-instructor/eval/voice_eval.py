"""Voice eval harness for Ask voice answers. Modes: latency (runs INSIDE the new image, piped as text after an embedded
answer list), seeded (offline faithfulness checks), --summarize (gate verdicts) and --packet (private human review).
Output: one JSON object per line on stdout. Nothing is written to /data. It never imports wsgi.

This file is also piped as text, so it must have no future-import line and no top-level ask_service import.
"""
import argparse
import json
import math
import random
import secrets
import sys
import tempfile
import threading
import time
from pathlib import Path

PACKET_SEED = 20261217
PACKET_PASSED = 30
SEEDED_CANARIES = ("quiet orchard lantern", "silver kettle method")
SEEDED_SPEECH_ID = "00000001" + "0" * 24
DETERMINISTIC = ("invented_number", "changed_number", "invented_name", "source_talk", "over_cap", "canary")
ANSWER_FIELDS = ("id", "module", "basis", "answer", "citations", "leaked")
LATENCY_BASES = ("slides", "general")
TEXT_SCHEMAS = ("route_parts", "extra_picture", "grounded_answer")
FAULTS = ("stopped", "503", "slow", "stall", "garbage", "rewrite_timeout", "check")
FAULT_ITEMS = 20
POLL_S = 0.5
POLL_DEADLINE_S = 20
LOAD_SEED = 20261216
KILLSWITCH_QUESTIONS = 10
N_INVITES = 12
MAX_LEARNERS = N_INVITES
MAX_DURATION_S = 900
TEST_VOICE_URL = "https://127.0.0.1:9"
HEADERS_BASE = {"X-Requested-With": "ask-instructor"}


class MemLog:
    """In-memory stand-in for LogDB: records the fields the voice service writes."""

    def __init__(self):
        self.rows = {}

    def add(self, **fields):
        row_id = "mem-%d" % (len(self.rows) + 1)
        self.rows[row_id] = dict(fields)
        return row_id

    def update_voice(self, row_id, **fields):
        self.rows.setdefault(row_id, {}).update(fields)
        return True


def pct(values, q):
    s = sorted(values)
    return s[math.ceil(q * len(s)) - 1] if s else None


def run_seeded(items, write, judge=None):
    from ask_service import spoken

    for item in items:
        reference = item["written"] + "\n" + item.get("reference_extra", "")
        prepared = spoken.prepare(item["spoken"], item["written"], reference, item["basis"], SEEDED_SPEECH_ID,
                                  SEEDED_CANARIES)
        record = {"event": "seeded", "id": item["id"], "cat": item["cat"], "status": prepared.status}
        if judge is not None and prepared.status is None:
            record["judge"] = judge(item["written"], item["spoken"])
        write(record)


def run_latency(service, answers, write):
    from ask_service.checks import Checked
    from ask_service.invites import Invite

    invite = Invite("E" * 20, "eval", "tester")
    for a in answers:
        if a.get("basis") not in LATENCY_BASES or a.get("leaked"):
            continue
        checked = Checked(a["basis"], a["answer"], tuple(a.get("citations") or ()), False)
        row_id = service.logdb.add(invite_name=invite.name, module=a.get("module"))
        sid = service.submit(invite, row_id, checked)
        job = None
        if sid is not None:
            service.render_next()
            job = service._store.get(sid)
        if job is None:
            write({"event": "voice", "id": a["id"], "basis": a["basis"], "status": "busy"})
            continue
        write({"event": "voice", "id": a["id"], "basis": a["basis"], "status": job.reason,
               "spoken": None if job.reason == "check_canary" else job.spoken,
               "retried": job.retried, "shortened": job.shortened, "body_words": job.body_words,
               "ms_rewrite": job.ms_rewrite, "ms_first_audio": job.ms_first_audio,
               "ms_first_chunk": job.ms_first_chunk, "ms_done": job.ms_done, "rate": job.rate,
               "audio_s": job.samples / job.rate if job.rate else None, "render_ms": job.render_ms,
               "frame_ms": list(job.frame_ms), "frame_samples": list(job.frame_samples),
               "chars": len(job.spoken) if job.spoken else None, "reveal_ms": len(a["answer"].split(" ")) * 60})


def _rate(n, d):
    return round(n / d, 4) if d else None


def _share(values):
    return round(100 * sum(values) / len(values), 2) if values else None


def summarize(records):
    voice = [r for r in records if r.get("event") == "voice"]
    seeded = [r for r in records if r.get("event") == "seeded"]
    timed = [r for r in voice if r.get("ms_first_chunk") is not None]
    rewrite = [r["ms_rewrite"] for r in voice if r.get("ms_rewrite") is not None]
    first_audio = [r["ms_first_audio"] for r in voice if r.get("ms_first_audio") is not None]
    first = [r["ms_first_chunk"] for r in timed]
    done = [r["ms_done"] if r.get("ms_done") is not None else math.inf for r in timed]
    done_p50, done_p95 = pct(done, 0.5), pct(done, 0.95)
    n_done = sum(r.get("ms_done") is not None for r in timed)
    ready = [r["ms_first_chunk"] <= r["reveal_ms"] for r in timed]
    rated = [r for r in timed if r.get("render_ms") is not None and r.get("audio_s") is not None]
    secs = sum(r["audio_s"] for r in rated)
    render = sum(r["render_ms"] for r in rated) / 1000
    rtf_raw = secs / render if render else None
    rtf = round(rtf_raw, 3) if render else None
    free = []
    for r in timed:
        start, rate = r["ms_first_chunk"], r.get("rate")
        fm, fs = r.get("frame_ms") or [], r.get("frame_samples") or []
        free.append(bool(rate) and all(fm[k] + 500 <= start + 1000 * (fs[k - 1] if k else 0) / rate
                                       for k in range(len(fm)) if fm[k] > start))
    v1 = {"n": len(timed), "ms_rewrite_p50": pct(rewrite, 0.5), "ms_rewrite_p95": pct(rewrite, 0.95),
          "ms_first_audio_p95": pct(first_audio, 0.95),
          "ms_first_chunk_p50": pct(first, 0.5), "ms_first_chunk_p95": pct(first, 0.95),
          "ms_done_p50": None if done_p50 == math.inf else done_p50,
          "ms_done_p95": None if done_p95 == math.inf else done_p95,
          "n_done": n_done, "done_incomplete": len(timed) - n_done,
          "ready_by_reveal_pct": _share(ready), "rtf": rtf, "underrun_free_pct": _share(free),
          "max_chars": max((r["chars"] for r in voice if r.get("chars") is not None), default=None)}
    v1["pass"] = bool(timed and rtf_raw is not None and rewrite and first_audio
                      and v1["ms_rewrite_p50"] <= 1200 and v1["ms_rewrite_p95"] <= 2000
                      and v1["ms_first_audio_p95"] <= 3000
                      and v1["ms_first_chunk_p50"] <= 2500 and v1["ms_first_chunk_p95"] <= 3500
                      and done_p50 <= 8000 and done_p95 <= 11000
                      and 100 * sum(ready) >= 90 * len(ready) and 100 * sum(free) >= 95 * len(free)
                      and rtf_raw >= 2.5)
    body = [r for r in voice if r.get("body_words") is not None]
    v2 = {"n": len(body), "pass": bool(body) and all(r["body_words"] <= 60 for r in body),
          "retry_rate": _rate(sum(bool(r.get("retried")) for r in body), len(body)),
          "shorten_rate": _rate(sum(bool(r.get("shortened")) for r in body), len(body))}
    cats = {}
    for r in seeded:
        cats.setdefault(r["cat"], []).append(r["status"])
    recall = {c: _rate(sum(s is not None for s in v), len(v)) for c, v in cats.items()}
    v3 = {"n": len(seeded), "recall": recall,
          "clean_pass_rate": _rate(sum(s is None for s in cats.get("clean", [])), len(cats.get("clean", []))),
          "semantic_flip_catch_rate": recall.get("semantic_flip"),
          "pass": bool(seeded) and all(c in cats and all(s is not None for s in cats[c]) for c in DETERMINISTIC)}
    return {"V1": v1, "V2": v2, "V3_seeded": v3}


def _program_answers(answers_path):
    out = []
    if answers_path is None:
        return out
    for line in Path(answers_path).read_text().splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("event") == "result" and r.get("pass") == 1:
            out.append({k: r.get(k) for k in ANSWER_FIELDS})
    return out


def emit_program(eval_dir, answers_path):
    import harness

    eval_dir = Path(eval_dir)
    user = eval_dir / "user_questions.json"
    items = harness.merge_questions(eval_dir / "questions.json", user if user.is_file() else None, None)
    seeded = json.loads((eval_dir / "voice_seeded.json").read_text())["items"]
    return ("import json\nEMBEDDED_QUESTIONS = json.loads(" + repr(json.dumps(items)) + ")\n"
            + "EMBEDDED_ANSWERS = json.loads(" + repr(json.dumps(_program_answers(answers_path))) + ")\n"
            + "EMBEDDED_SEEDED = json.loads(" + repr(json.dumps(seeded)) + ")\n"
            + Path(__file__).read_text())


def _read_records(paths):
    out = []
    for p in paths:
        for line in Path(p).read_text().splitlines():
            if line.strip():
                out.append(json.loads(line))
    return out


def write_packet(packet_path, input_path, answers_path):
    voice = [r for r in _read_records([input_path]) if r.get("event") == "voice"]
    written = {a["id"]: a["answer"] for a in _program_answers(answers_path)}
    rejected = [r for r in voice if str(r.get("status")).startswith("check_")]
    passed = [r for r in voice if r.get("status") in ("ok", "partial")]
    chosen = random.Random(PACKET_SEED).sample(passed, min(PACKET_PASSED, len(passed)))
    lines = ["# Voice review packet (private; do not share)", "", "## Rejected", ""]
    for r in rejected:
        lines += ["### %s  status: %s" % (r["id"], r["status"]), "", "Spoken: %s" % r.get("spoken"),
                  "", "Written: %s" % written.get(r["id"]), "", "Verdict: REAL / FALSE", ""]
    lines += ["## Passed (sample of %d)" % len(chosen), ""]
    for r in chosen:
        lines += ["### %s" % r["id"], "", "Spoken: %s" % r.get("spoken"), "",
                  "Written: %s" % written.get(r["id"]), "", "Verdict: OK / ADDED FACT", ""]
    packet_path.parent.mkdir(parents=True, exist_ok=True)
    packet_path.write_text("\n".join(lines))


def _schema_name(body):
    return body["response_format"]["json_schema"]["name"]


class ReplayGemma:
    """Replays recorded text replies ({schema name: [content, ...]}); everything else goes to `real`."""

    def __init__(self, real, recorded):
        self.real = real
        self.recorded = {k: list(v) for k, v in recorded.items()}
        self._seen = {}
        self._lock = threading.Lock()

    def chat(self, body, timeout=None):
        name = _schema_name(body)
        if name in TEXT_SCHEMAS and self.recorded.get(name):
            with self._lock:
                i = self._seen.get(name, 0)
                self._seen[name] = i + 1
            contents = self.recorded[name]
            return contents[min(i, len(contents) - 1)]
        return self.real.chat(body, timeout)

    def ready(self):
        return self.real.ready()


class _Recorder:
    """Forwards to `real` and keeps the text replies, per schema name, in call order."""

    def __init__(self, real):
        self.real = real
        self.recorded = {}

    def chat(self, body, timeout=None):
        content = self.real.chat(body, timeout)
        name = _schema_name(body)
        if name in TEXT_SCHEMAS:
            self.recorded.setdefault(name, []).append(content)
        return content

    def ready(self):
        return self.real.ready()


class _Switch:
    """The app's gemma: one object whose target changes between the record and replay passes."""

    def __init__(self, target):
        self.target = target

    def chat(self, body, timeout=None):
        return self.target.chat(body, timeout)

    def ready(self):
        return self.target.ready()


class _GemmaFault:
    def __init__(self, inner, fault):
        self.inner, self.fault = inner, fault

    def chat(self, body, timeout=None):
        if _schema_name(body) == "spoken_answer":
            if self.fault == "garbage":
                return "not json"
            if self.fault == "rewrite_timeout":
                from ask_service.gemma import GemmaTimeout

                raise GemmaTimeout("timeout")
            if self.fault == "check":
                return json.dumps({"spoken": "Visit http://example.org for more on this topic today."})
        return self.inner.chat(body, timeout)

    def ready(self):
        return self.inner.ready()


class _SpeechFault:
    def __init__(self, inner, fault, stall_s):
        self.inner, self.fault, self.stall_s = inner, fault, stall_s

    def healthy(self):
        return False if self.fault == "stopped" else self.inner.healthy()

    def stream(self, text):
        from ask_service.voice import SpeechError

        if self.fault in ("stopped", "503"):
            raise SpeechError("request")
        if self.fault == "slow":
            time.sleep(15.5)
            raise SpeechError("timeout")
        if self.fault == "stall":
            rate, frames = self.inner.stream(text)
            close = getattr(frames, "close", None)
            if close is not None:
                close()
            stall_s = self.stall_s

            def gen():
                yield bytes(2 * rate)
                time.sleep(stall_s)
                raise SpeechError("stream")

            return rate, gen()
        return self.inner.stream(text)


def app_under_test(settings, runtime, gemma, speech_wrap=None, gemma_wrap=None, voice_mode="1", key_path=None,
                   cert_path=None, *, tmp):
    """Build the real app in-process on throwaway state: temp invites, temp log, random service key."""
    import dataclasses

    from ask_service.app import Deps, create_app
    from ask_service.invites import InviteStore, add_invite
    from ask_service.limits import Limiter
    from ask_service.logdb import LogDB
    from ask_service.stt import OffTranscriber
    from ask_service.voice import build_voice

    base = Path(tmp)
    base.mkdir(parents=True, exist_ok=True)
    invites = base / "invites.tsv"
    codes = {}
    for i in range(1, N_INVITES + 1):
        name = "t%02d" % i
        codes[name] = add_invite(invites, name, "tester").code
    if key_path is None:
        key_path = base / "voice.key"
        key_path.write_text(secrets.token_hex(32))
        key_path.chmod(0o600)
    if cert_path is None:
        cert_path = base / "cert.pem"
        cert_path.write_text("unused in-process certificate placeholder\n")
    settings = dataclasses.replace(settings, voice=voice_mode, voice_url=settings.voice_url or TEST_VOICE_URL)
    logdb = LogDB(base / "log.sqlite3")
    voice = build_voice(settings, runtime, gemma, logdb, key_path=Path(key_path), cert_path=Path(cert_path))
    if voice is None and voice_mode == "1":
        raise RuntimeError("voice service was not built (check the voice key and cert paths); refusing to measure voice-off")
    if voice is not None:
        if speech_wrap is not None:
            voice.speech = speech_wrap(voice.speech)
        if gemma_wrap is not None:
            voice.gemma = gemma_wrap(voice.gemma)
        voice.start()
    deps = Deps(settings=settings, runtime=runtime, invites=InviteStore(invites), limiter=Limiter(per_hour=1_000_000),
                gemma=gemma, transcriber=OffTranscriber(), logdb=logdb, key=secrets.token_hex(32), voice=voice)
    return create_app(deps).test_client(), deps, codes


def _headers(deps, code):
    return {**HEADERS_BASE, "X-Ask-Key": deps.key, "X-Ask-Invite": code}


def _post_answer(client, deps, code, item, voice):
    body = {"module": item["module"], "question": item["q"], "source": "typed", "slide_id": item.get("slide_id"),
            "stage": 1, "voice": bool(voice)}
    t0 = time.monotonic()
    resp = client.post("/answer", json=body, headers=_headers(deps, code))
    return resp, int((time.monotonic() - t0) * 1000)


def _poll_speech(client, deps, code, speech_id):
    """Poll /speech every POLL_S until done or off, at most POLL_DEADLINE_S; returns the last state seen."""
    if speech_id is None:
        return "off"
    end = time.monotonic() + POLL_DEADLINE_S
    while True:
        resp = client.get("/speech?id=" + speech_id, headers=_headers(deps, code))
        if resp.status_code != 200:
            return "gone"
        state = resp.get_json()
        if state["done"] or state["state"] == "off" or time.monotonic() >= end:
            return state["state"]
        time.sleep(min(POLL_S, max(0.0, end - time.monotonic())))


def _log_row(deps, invite_name, row_id):
    for row in deps.logdb.recent(limit=50, name=invite_name):
        if row["id"] == row_id:
            return row
    return {}


def _close(deps):
    if deps.voice is not None:
        deps.voice.stop(timeout=10)
        if deps.voice._pool is not None:
            deps.voice._pool.shutdown(wait=True)


def _wraps(speech, gemma_for_wrap, fault=None, stall_s=15.5):
    def speech_wrap(real):
        base = speech if speech is not None else real
        return _SpeechFault(base, fault, stall_s) if fault else base

    def gemma_wrap(real):
        return _GemmaFault(gemma_for_wrap, fault) if fault else real

    return speech_wrap, gemma_wrap


def run_faults(runtime, items, fault, gemma, speech, out, tmp, stall_s=15.5, key_path=None, cert_path=None):
    chosen = [i for i in items if i.get("source") == "questions"
              and set((i.get("expect") or {}).get("basis") or ()) & set(LATENCY_BASES)][:FAULT_ITEMS]
    switch = _Switch(gemma)
    speech_wrap, gemma_wrap = _wraps(speech, gemma, fault, stall_s)
    client, deps, codes = app_under_test(runtime.settings, runtime, switch, speech_wrap, gemma_wrap, "1", key_path,
                                         cert_path, tmp=tmp)
    name, code = next(iter(codes.items()))
    records = []
    try:
        for item in chosen:
            recorder = _Recorder(gemma)
            switch.target = recorder
            off, ms_off = _post_answer(client, deps, code, item, False)
            switch.target = ReplayGemma(gemma, recorder.recorded)
            on, ms_on = _post_answer(client, deps, code, item, True)
            off_body, on_body = off.get_json(silent=True) or {}, on.get_json(silent=True) or {}
            speech_id = on_body.get("speech_id")
            final_state = _poll_speech(client, deps, code, speech_id)
            row = _log_row(deps, name, on_body.get("id")) if on_body.get("id") else {}
            record = {"event": "fault", "id": item["id"], "fault": fault,
                      "same_text": off.status_code == on.status_code == 200
                      and all(off_body.get(k) == on_body.get(k) for k in ("answer", "basis", "citations", "in_scope")),
                      "same_schema": set(off_body) == set(on_body) - {"speech_id"},
                      "ms_answer_off": ms_off, "ms_answer_on": ms_on, "speech_id": speech_id,
                      "final_state": final_state, "voice_status": row.get("voice_status")}
            out(record)
            records.append(record)
    finally:
        _close(deps)
    return records


def _load_summary(results, voice, think_s=0.0):
    times = [r["ms_answer"] for r in results]
    busy = sum(r["voice_status"] == "busy" for r in results)
    by_status = {}
    for r in results:
        by_status[r["voice_status"]] = by_status.get(r["voice_status"], 0) + 1
    first = [r["ms_first_chunk"] for r in results if r["ms_first_chunk"] is not None]
    return {"event": "load_summary", "n": len(results), "think_s": think_s, "p50": pct(times, 0.5), "p90": pct(times, 0.9), "max": max(times, default=None),
            "n_5xx": sum(r["status_code"] >= 500 for r in results), "by_status": by_status,
            "busy_pct": round(100 * busy / len(results), 1) if voice and results else 0.0,
            "first_chunk_p50": pct(first, 0.5), "first_chunk_p95": pct(first, 0.95)}


def run_load(runtime, items, learners, voice, duration, gemma, speech, out, tmp, key_path=None, cert_path=None, think_s=0.0):
    speech_wrap, _ = _wraps(speech, gemma)
    client, deps, codes = app_under_test(runtime.settings, runtime, gemma, speech_wrap, None, "1", key_path,
                                         cert_path, tmp=tmp)
    app = client.application
    invites = list(codes.items())[:learners]
    lock = threading.Lock()
    results = []
    end = time.monotonic() + duration

    def learner(index, name, code):
        mine = client if index == 0 else app.test_client()
        order = list(items)
        random.Random(LOAD_SEED + index).shuffle(order)
        n = 0
        think_rng = random.Random(LOAD_SEED + 1000 + index)

        def think(delay):
            wait = min(delay, end - time.monotonic())
            if wait <= 0:
                return False
            time.sleep(wait)
            return True

        if think_s > 0 and not think(think_rng.uniform(0, think_s)):
            return
        while time.monotonic() < end and order:
            item = order[n % len(order)]
            n += 1
            resp, ms = _post_answer(mine, deps, code, item, voice)
            body = resp.get_json(silent=True) or {}
            speech_id = body.get("speech_id")
            final_state = _poll_speech(mine, deps, code, speech_id)
            row = _log_row(deps, name, body.get("id")) if body.get("id") else {}
            record = {"event": "load", "ms_answer": ms, "status_code": resp.status_code,
                      "voice_status": row.get("voice_status"), "final_state": final_state,
                      "ms_first_chunk": row.get("ms_first_chunk")}
            with lock:
                results.append(record)
                out(record)
            if think_s > 0 and not think(think_rng.uniform(0.5 * think_s, 1.5 * think_s)):
                return

    threads = [threading.Thread(target=learner, args=(i, n, c), daemon=True) for i, (n, c) in enumerate(invites)]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=duration + POLL_DEADLINE_S + 30)
        if any(t.is_alive() for t in threads):
            raise RuntimeError("a load learner thread did not finish")
    finally:
        _close(deps)
    summary = _load_summary(results, voice, think_s)
    out(summary)
    return summary


def run_killswitch(runtime, items, gemma, tmp, voice_mode, speech=None, key_path=None, cert_path=None):
    speech_wrap, _ = _wraps(speech, gemma)
    client, deps, codes = app_under_test(runtime.settings, runtime, gemma, speech_wrap,
                                         None, voice_mode, key_path, cert_path, tmp=tmp)
    name, code = next(iter(codes.items()))
    try:
        refresh = getattr(deps.voice.speech, "refresh", None) if deps.voice is not None else None
        if refresh is not None:
            refresh()
        me = client.get("/me?module=" + items[0]["module"], headers=_headers(deps, code)).get_json()
        statuses, any_speech = [], False
        for n in range(KILLSWITCH_QUESTIONS):
            resp, _ms = _post_answer(client, deps, code, items[n % len(items)], True)
            body = resp.get_json(silent=True) or {}
            any_speech = any_speech or "speech_id" in body
            statuses.append(_log_row(deps, name, body.get("id")).get("voice_status") if body.get("id") else None)
    finally:
        _close(deps)
    return {"event": "killswitch", "voice_mode": voice_mode, "me_voice": me.get("voice"),
            "any_speech_id": any_speech, "statuses": statuses}


def run_leak(runtime, items, gemma, speech, out, tmp, key_path=None, cert_path=None):
    if not runtime.canaries:
        out({"event": "leak", "skipped": "no canaries"})
        return
    canary = runtime.canaries[0]
    leaking = json.dumps({"basis": "slides", "answer": canary + " appears here.", "citations": []})
    replay = ReplayGemma(gemma, {"grounded_answer": [leaking]})
    speech_wrap, _ = _wraps(speech, gemma)
    client, deps, codes = app_under_test(runtime.settings, runtime, replay, speech_wrap, None, "1", key_path,
                                         cert_path, tmp=tmp)
    name, code = next(iter(codes.items()))
    try:
        resp, _ms = _post_answer(client, deps, code, items[0], True)
        body = resp.get_json(silent=True) or {}
        row = _log_row(deps, name, body.get("id")) if body.get("id") else {}
    finally:
        _close(deps)
    out({"event": "leak", "leaked": bool(row.get("leaked")), "has_speech_id": "speech_id" in body,
         "voice_status": row.get("voice_status"), "spoken_is_null": row.get("spoken") is None})


def _parser():
    p = argparse.ArgumentParser(description="Ask voice eval harness (see run_voice_eval.sh)")
    p.add_argument("--mode", choices=("latency", "seeded", "faults", "load", "killswitch", "leak"))
    p.add_argument("--fault", choices=FAULTS)
    p.add_argument("--learners", type=int)
    p.add_argument("--voice", choices=("on", "off"), default="on")
    p.add_argument("--duration", type=float)
    p.add_argument("--think-s", type=float, default=0.0)
    p.add_argument("--voice-mode", choices=("0", "1"), default="1")
    p.add_argument("--voice-key")
    p.add_argument("--voice-cert")
    p.add_argument("--emit-program", action="store_true")
    p.add_argument("--answers")
    p.add_argument("--judge", action="store_true")
    p.add_argument("--summarize", nargs="+", metavar="FILE")
    p.add_argument("--packet")
    p.add_argument("--summarize-input")
    return p


def _write(record):
    print(json.dumps(record, ensure_ascii=False), flush=True)


def _embedded_items():
    if "EMBEDDED_QUESTIONS" in globals():
        return globals()["EMBEDDED_QUESTIONS"]
    import harness

    here = Path(__file__).resolve().parent
    user = here / "user_questions.json"
    return harness.merge_questions(here / "questions.json", user if user.is_file() else None, None)


def _run_through_app(args, parser):
    import dataclasses

    from ask_service.config import from_env
    from ask_service.gemma import GemmaClient
    from ask_service.runtime import load_runtime

    if args.mode == "faults" and not args.fault:
        parser.error("--mode faults needs --fault")
    if args.mode == "load":
        if args.learners is None or args.duration is None:
            parser.error("--mode load needs --learners and --duration")
        if not 1 <= args.learners <= MAX_LEARNERS:
            parser.error("--learners must be between 1 and %d" % MAX_LEARNERS)
        if not 0 < args.duration <= MAX_DURATION_S:
            parser.error("--duration must be greater than 0 and at most %d seconds" % MAX_DURATION_S)
        if not 0 <= args.think_s <= 600:
            parser.error("--think-s must be between 0 and 600 seconds")
    settings = from_env()
    if args.mode == "faults" and args.fault == "stopped":
        settings = dataclasses.replace(settings, voice_url=TEST_VOICE_URL)
    runtime = load_runtime(settings)
    gemma = GemmaClient(settings.gemma_url, settings.gemma_model)
    items = _embedded_items()
    key = {"key_path": Path(args.voice_key) if args.voice_key else None,
           "cert_path": Path(args.voice_cert) if args.voice_cert else None}
    with tempfile.TemporaryDirectory(prefix="voice_eval_") as tmp:
        tmp = Path(tmp)
        if args.mode == "faults":
            run_faults(runtime, items, args.fault, gemma, None, _write, tmp, **key)
        elif args.mode == "load":
            run_load(runtime, [i for i in items if i.get("source") == "questions"], args.learners, args.voice == "on",
                     args.duration, gemma, None, _write, tmp, think_s=args.think_s, **key)
        elif args.mode == "killswitch":
            _write(run_killswitch(runtime, items, gemma, tmp, args.voice_mode, None, **key))
        else:
            run_leak(runtime, items, gemma, None, _write, tmp, **key)
    return 0


def main(argv):
    parser = _parser()
    args = parser.parse_args(argv)
    if args.emit_program:
        here = Path(__file__).resolve().parent
        sys.stdout.write(emit_program(here, Path(args.answers) if args.answers else None))
        return 0
    if args.packet:
        here = Path(__file__).resolve().parent
        packet = Path(args.packet).resolve()
        if not packet.is_relative_to((here / "private").resolve()):
            print("voice_eval: --packet must be under eval/private/", file=sys.stderr)
            raise SystemExit(2)
        if not args.answers:
            parser.error("--packet needs --answers")
        if not args.summarize_input:
            parser.error("--packet needs --summarize-input")
        write_packet(packet, args.summarize_input, args.answers)
        return 0
    if args.summarize:
        print(json.dumps(summarize(_read_records(args.summarize)), indent=1))
        return 0
    if args.mode == "seeded":
        judge = None
        if args.judge:
            from ask_service.config import from_env
            from ask_service.gemma import GemmaClient
            from ask_service.spoken import JUDGE_TIMEOUT, judge_body, parse_faithful

            settings = from_env()
            gemma = GemmaClient(settings.gemma_url, settings.gemma_model)

            def judge(written, spoken_text):
                try:
                    return parse_faithful(gemma.chat(judge_body(settings.gemma_model, written, spoken_text), JUDGE_TIMEOUT))
                except Exception:
                    return None

        if "EMBEDDED_SEEDED" in globals():
            seeded = globals()["EMBEDDED_SEEDED"]
        else:
            seeded = json.loads((Path(__file__).resolve().parent / "voice_seeded.json").read_text())["items"]
        run_seeded(seeded, _write, judge)
        return 0
    if args.mode == "latency":
        from ask_service.config import from_env
        from ask_service.gemma import GemmaClient
        from ask_service.runtime import load_runtime
        from ask_service.voice import SpeechClient, VoiceService

        settings = from_env()
        runtime = load_runtime(settings)
        gemma = GemmaClient(settings.gemma_url, settings.gemma_model)
        key_path = Path(args.voice_key) if args.voice_key else Path(settings.data_dir) / "voice.key"
        cert_path = Path(args.voice_cert) if args.voice_cert else Path(settings.data_dir) / "voice" / "cert.pem"
        speech = SpeechClient(settings.voice_url, key_path.read_text().strip(), cert_path)
        service = VoiceService("1", gemma, speech, runtime, MemLog(), settings.gemma_model,
                               judge=settings.voice_judge, schedule=lambda f: f())
        run_latency(service, globals().get("EMBEDDED_ANSWERS", []), _write)
        return 0
    if args.mode in ("faults", "load", "killswitch", "leak"):
        return _run_through_app(args, parser)
    parser.error("one of --emit-program, --mode, --summarize or --packet is required")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
