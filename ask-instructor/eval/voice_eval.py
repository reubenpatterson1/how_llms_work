"""Voice eval harness for Ask voice answers. Modes: latency (runs INSIDE the new image, piped as text after an embedded
answer list), seeded (offline faithfulness checks), --summarize (gate verdicts) and --packet (private human review).
Output: one JSON object per line on stdout. Nothing is written to /data. It never imports wsgi.

This file is also piped as text, so it must have no future-import line and no top-level ask_service import.
"""
import argparse
import json
import math
import random
import sys
import time
from pathlib import Path

PACKET_SEED = 20261217
PACKET_PASSED = 30
SEEDED_CANARIES = ("quiet orchard lantern", "silver kettle method")
SEEDED_SPEECH_ID = "00000001" + "0" * 24
DETERMINISTIC = ("invented_number", "changed_number", "invented_name", "source_talk", "over_cap", "canary")
ANSWER_FIELDS = ("id", "module", "basis", "answer", "citations", "leaked")
LATENCY_BASES = ("slides", "general")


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
    return ("import json\nEMBEDDED_QUESTIONS = json.loads(" + repr(json.dumps(items)) + ")\n"
            + "EMBEDDED_ANSWERS = json.loads(" + repr(json.dumps(_program_answers(answers_path))) + ")\n"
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


def _parser():
    p = argparse.ArgumentParser(description="Ask voice eval harness (see run_voice_eval.sh)")
    p.add_argument("--mode", choices=("latency", "seeded"))
    p.add_argument("--emit-program", action="store_true")
    p.add_argument("--answers")
    p.add_argument("--judge", action="store_true")
    p.add_argument("--summarize", nargs="+", metavar="FILE")
    p.add_argument("--packet")
    p.add_argument("--summarize-input")
    return p


def _write(record):
    print(json.dumps(record, ensure_ascii=False), flush=True)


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
        here = Path(__file__).resolve().parent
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

        run_seeded(json.loads((here / "voice_seeded.json").read_text())["items"], _write, judge)
        return 0
    if args.mode == "latency":
        from ask_service.config import from_env
        from ask_service.gemma import GemmaClient
        from ask_service.runtime import load_runtime
        from ask_service.voice import SpeechClient, VoiceService

        settings = from_env()
        runtime = load_runtime(settings)
        gemma = GemmaClient(settings.gemma_url, settings.gemma_model)
        key = (Path(settings.data_dir) / "voice.key").read_text().strip()
        speech = SpeechClient(settings.voice_url, key, Path(settings.data_dir) / "voice" / "cert.pem")
        service = VoiceService("1", gemma, speech, runtime, MemLog(), settings.gemma_model,
                               judge=settings.voice_judge, schedule=lambda f: f())
        run_latency(service, globals().get("EMBEDDED_ANSWERS", []), _write)
        return 0
    parser.error("one of --emit-program, --mode, --summarize or --packet is required")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
