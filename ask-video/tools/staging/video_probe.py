"""Staging probe for the ask video gates F1, F2, F4, F8, and clip capture for F3 (standard library only).

Invites come only from ASK_PROBE_INVITES (comma-separated); records use the labels a, b, c, d and never hold
an invite, id, URL or answer text.
ASK_PROBE_GATE holds the site gate login as user:password (sent as a Basic Authorization header when set).

F1 prints FAIL with n/a values when there is no server log (or no matching first_ms), or when there are no
video-on or no video-off latency records.
F8 runs phases A (alone), B (3 loaders voice+video), C (3 loaders voice only).
"""
import argparse
import base64
import hashlib
import json
import math
import os
import re
import statistics
import sys
import threading
import time
import http.client
import urllib.parse
from pathlib import Path

POLL_S = 0.5
STOP_S = 60.0
ROUND_GAP_S = 60.0
LABELS = "abcd"
SERVER_LINE = re.compile(r"video job tag=(\S+) status=(\S+) chunks=(\S+) first_ms=(\S+) "
                         r"start_to_ready_ms=(\S+) speed=(\S+) underrun_free=(\S+)")


def underrun_free(ready_ms, arrivals_ms):
    """Spec F2: every media fragment k (0-based) arriving after start satisfies arrival + 500 <= start + 1000 k.

    Here start (the first argument) is when the client holds the first chunks: the end of the tick that first
    reports ready, after that tick's range fetch. Fragments with arrival <= start are excluded.
    """
    if ready_ms is None:
        return None
    return all(at + 500 <= ready_ms + 1000 * k for k, at in enumerate(arrivals_ms) if at > ready_ms)


def _kind(url):
    """Request kind from the path only: answer, speech, video, with -range when the query has a from."""
    parts = urllib.parse.urlsplit(url)
    name = parts.path.rstrip("/").rsplit("/", 1)[-1] or "other"
    if name not in ("answer", "speech", "video"):
        name = "other"
    return name + ("-range" if "from=" in parts.query else "")


def _repo_root():
    for p in Path(__file__).resolve().parents:
        if (p / ".git").exists():
            return p
    return None


def _inside_repo(path):
    root = _repo_root()
    if root is None:
        return False
    try:
        Path(path).resolve().relative_to(root)
        return True
    except ValueError:
        return False


class Probe:
    def __init__(self, base, module, questions, invites, mode, out_path, save_dir=None):
        self.base = base
        self.module = module
        self.questions = questions
        self.invites = invites
        self.mode = mode
        self.out_path = out_path
        self.save_dir = save_dir
        self.lock = threading.Lock()
        self.next_index = 0
        self._local = threading.local()
        self.gate = threading.Condition()
        self.loaders_in_answer = 0
        self.d_in_answer = 0
        self.gate_timeouts = 0

    # ---- plumbing ----

    def take_index(self):
        with self.lock:
            i = self.next_index
            self.next_index += 1
        return i

    def write(self, record):
        with self.lock:
            with open(self.out_path, "a") as f:
                f.write(json.dumps(record) + "\n")

    def _open(self, method, url, headers, data):
        """One HTTP exchange on this thread's keep-alive connection; reconnect once on any exception."""
        parts = urllib.parse.urlsplit(url)
        key = (parts.scheme, parts.netloc)
        path = parts.path + ("?" + parts.query if parts.query else "")
        conns = self._local.__dict__.setdefault("conns", {})
        for attempt in (0, 1):
            conn = conns.get(key)
            if conn is None:
                cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
                conn = conns[key] = cls(parts.netloc, timeout=30)
            try:
                conn.request(method, path, body=data, headers=headers)
                resp = conn.getresponse()
                body = resp.read()
                return resp.status, body
            except Exception:
                conns.pop(key, None)
                try:
                    conn.close()
                except Exception:
                    pass
                if attempt:
                    raise

    def _close_conns(self):
        for conn in self._local.__dict__.pop("conns", {}).values():
            try:
                conn.close()
            except Exception:
                pass

    def _gated_post(self, label, *args, on_enter=None):
        """POST /answer for an F8 label: d never overlaps a loader's /answer (and vice versa)."""
        is_d = label == "d"
        deadline = time.monotonic() + 60.0
        with self.gate:
            while (self.loaders_in_answer if is_d else self.d_in_answer) > 0:
                left = deadline - time.monotonic()
                if left <= 0:
                    self.gate_timeouts += 1
                    break
                self.gate.wait(min(left, 1.0))
            if is_d:
                self.d_in_answer += 1
            else:
                self.loaders_in_answer += 1
        try:
            if on_enter is not None:
                on_enter()
            return self._request(*args)
        finally:
            with self.gate:
                if is_d:
                    self.d_in_answer -= 1
                else:
                    self.loaders_in_answer -= 1
                self.gate.notify_all()

    def _request(self, url, invite, body=None, log=None, now=None):
        """Return (status, bytes); network failures count as status 599. log(entry) gets a timing dict."""
        headers = {"X-Ask-Invite": invite, "X-Requested-With": "ask-instructor"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        gate = os.environ.get("ASK_PROBE_GATE")
        if gate:
            headers["Authorization"] = "Basic " + base64.b64encode(gate.encode()).decode()
        t = now() if now else 0
        started = time.monotonic()
        tw = time.time()
        try:
            status, raw = self._open("POST" if body is not None else "GET", url, headers, data)
            if status >= 300:
                raw = b""
        except Exception:
            status, raw = 599, b""
        if log is not None:
            log({"k": _kind(url), "s": status, "bytes": len(raw),
                 "ms": int((time.monotonic() - started) * 1000), "t": t, "tw": tw})
        return status, raw

    # ---- one answer ----

    def answer(self, label, mode, rnd, voice=True, video=True, phase=None, keep=None, qindex=None):
        invite = self.invites[LABELS.index(label)]
        idx = self.take_index() if qindex is None else qindex
        question = self.questions[idx % len(self.questions)]
        t_start = time.time()
        t0 = time.monotonic()
        gate_wait_ms = 0

        def now():
            return int((time.monotonic() - t0) * 1000)

        def on_enter():
            nonlocal t0, gate_wait_ms
            t1 = time.monotonic()
            gate_wait_ms = int((t1 - t0) * 1000)
            t0 = t1

        reqs = []
        rlock = threading.Lock()

        def log(entry):
            with rlock:
                reqs.append(entry)

        max_status = 0
        post_args = (self.base + "/answer", invite,
                     {"module": self.module, "question": question, "source": "typed",
                      "voice": voice, "video": video}, log, now)
        if phase is None:
            status, raw = self._request(*post_args)
        else:
            status, raw = self._gated_post(label, *post_args, on_enter=on_enter)
        max_status = max(max_status, status)
        ms_answer = now()
        try:
            resp = json.loads(raw) if status == 200 else {}
        except ValueError:
            resp = {}
        row_id = resp.get("id")
        speech_id = resp.get("speech_id")
        video_flag = bool(resp.get("video"))
        rec = {"kind": "answer", "mode": mode, "round": rnd, "invite": label, "t_start": t_start,
               "gate_wait_ms": gate_wait_ms,
               "tag": hashlib.sha256(row_id.encode()).hexdigest()[:8] if isinstance(row_id, str) else None,
               "video_requested": bool(video), "video_flag": video_flag, "ms_answer": ms_answer,
               "ms_speech_ready": None, "ms_video_ready": None, "ms_play_start": None, "chunks": 0,
               "arrivals_ms": [], "video_final": "off" if video and not video_flag else None, "max_status": 0,
               "underrun_free": None, "reqs": reqs}
        if phase is not None:
            rec["phase"] = phase
        clip = []
        shared = threading.Lock()
        state = {"max_status": max_status}

        def note_status(s):
            with shared:
                state["max_status"] = max(state["max_status"], s)

        def poll_speech():
            try:
                while now() < STOP_S * 1000:
                    s, body = self._request(self.base + "/speech?id=" + speech_id, invite, None, log, now)
                    note_status(s)
                    try:
                        st = json.loads(body) if s == 200 else {}
                    except ValueError:
                        st = {}
                    with shared:
                        if rec["ms_speech_ready"] is None and (st.get("state") == "ready" or st.get("done")):
                            rec["ms_speech_ready"] = now()
                    if s != 200 or st.get("state") == "off" or bool(st.get("done")):
                        break
                    time.sleep(POLL_S)
            finally:
                self._close_conns()

        def poll_video():
            fetched = 0
            try:
                while now() < STOP_S * 1000:
                    s, body = self._request(self.base + "/video?id=" + speech_id, invite, None, log, now)
                    note_status(s)
                    try:
                        st = json.loads(body) if s == 200 else {}
                    except ValueError:
                        st = {}
                    if s != 200:
                        break
                    first_ready = False
                    with shared:
                        if rec["ms_video_ready"] is None and st.get("state") == "ready":
                            rec["ms_video_ready"] = now()
                            first_ready = True
                        rec["video_final"] = st.get("state")
                    count = int(st.get("chunks", 0))
                    if count > fetched:
                        s, data = self._request("%s/video?id=%s&from=%d&to=%d"
                                                % (self.base, speech_id, fetched, count), invite, None, log, now)
                        note_status(s)
                        if s == 200:
                            at = now()
                            with shared:
                                clip.append(data)
                                rec["arrivals_ms"].extend([at] * (count - max(fetched, 1)))
                            fetched = count
                    with shared:
                        if first_ready:
                            rec["ms_play_start"] = now()
                        rec["chunks"] = max(0, fetched - 1)
                    if bool(st.get("done")) and fetched >= count:
                        break
                    time.sleep(POLL_S)
            finally:
                self._close_conns()

        if speech_id and voice:
            threads = [threading.Thread(target=poll_speech)]
            if video_flag:
                threads.append(threading.Thread(target=poll_video))
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        rec["max_status"] = state["max_status"]
        rec["underrun_free"] = underrun_free(rec["ms_play_start"], rec["arrivals_ms"])
        self.write(rec)
        if keep is not None:
            keep.append(b"".join(clip))
        return rec

    # ---- modes ----

    def run_latency(self, n, gap_s, video):
        for i in range(n):
            if i:
                time.sleep(gap_s)
            self.answer("a", "latency", 0, voice=True, video=video)

    def run_save(self, n, gap_s):
        self.save_dir.mkdir(parents=True, exist_ok=True)
        for i in range(n):
            if i:
                time.sleep(gap_s)
            keep = []
            self.answer("a", "save", 0, keep=keep)
            (self.save_dir / ("%d.mp4" % i)).write_bytes(keep[0])

    def run_burst(self, n):
        labels = LABELS[:min(4, len(self.invites))]
        for r in range(n):
            started = time.monotonic()
            # indices are assigned in start order before the threads run
            threads = [threading.Thread(target=self.answer, args=(lb, "burst", r)) for lb in labels]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            if r < n - 1:
                time.sleep(max(0.0, ROUND_GAP_S - (time.monotonic() - started)))

    def run_f8(self, n, gap_s):
        for i in range(n):
            if i:
                time.sleep(gap_s)
            self.answer("d", "f8", i, voice=False, video=False, phase="A", qindex=i)
        self._f8_loaded(n, gap_s, "B", True)
        self._f8_loaded(n, gap_s, "C", False)

    def _f8_loaded(self, n, gap_s, phase, loader_video):
        stop = threading.Event()

        def loop(label):
            r = 0
            while not stop.is_set():
                self.answer(label, "f8", r, voice=True, video=loader_video, phase=phase)
                r += 1

        loaders = [threading.Thread(target=loop, args=(lb,), daemon=True) for lb in "abc"]
        for t in loaders:
            t.start()
        try:
            for i in range(n):
                if i:
                    time.sleep(gap_s)
                self.answer("d", "f8", i, voice=False, video=False, phase=phase, qindex=i)
        finally:
            stop.set()
            for t in loaders:
                t.join()


# ---- summarize ----

def _pct(values, p):
    s = sorted(values)
    return s[max(0, math.ceil(p * len(s)) - 1)]


def _num(text):
    return int(text) if re.fullmatch(r"\d+", text) else None


def _load_server(path):
    jobs = {}
    if path:
        for line in Path(path).read_text().splitlines():
            m = SERVER_LINE.search(line)
            if m:
                jobs[m.group(1)] = {"status": m.group(2), "first_ms": _num(m.group(4)),
                                    "ready_ms": _num(m.group(5)), "underrun": m.group(7)}
    return jobs


def _f1(records, server):
    lat = [r for r in records if r.get("mode") == "latency"]
    on = [r for r in lat if r["video_requested"]]
    off = [r for r in lat if not r["video_requested"]]
    ready = [r["ms_video_ready"] - r["ms_answer"] for r in on if r["ms_video_ready"] is not None]
    firsts = [server[r["tag"]]["first_ms"] for r in on
              if r["tag"] in server and server[r["tag"]]["first_ms"] is not None]
    sp_on = [r["ms_speech_ready"] - r["ms_answer"] for r in on if r["ms_speech_ready"] is not None]
    sp_off = [r["ms_speech_ready"] - r["ms_answer"] for r in off if r["ms_speech_ready"] is not None]
    if not ready or not firsts or not sp_on or not sp_off or statistics.median(sp_off) <= 0:
        return "F1 FAIL ready_after_answer p50=n/a p95=n/a first_frame p95=n/a speech_ready on/off=n/a"
    p50, p95 = statistics.median(ready), _pct(ready, 0.95)
    first95 = _pct(firsts, 0.95)
    ratio = statistics.median(sp_on) / statistics.median(sp_off)
    ok = p50 <= 4500 and p95 <= 6000 and first95 <= 4500 and ratio <= 1.10
    return "F1 %s ready_after_answer p50=%d p95=%d first_frame p95=%d speech_ready on/off=%.2f" % (
        "PASS" if ok else "FAIL", p50, p95, first95, ratio)


def _f2(records):
    ready = [r for r in records if r.get("video_requested") and r.get("underrun_free") is not None]
    if not ready:
        return "F2 FAIL share=n/a"
    share = sum(1 for r in ready if r["underrun_free"] is True) / len(ready)
    return "F2 %s share=%.2f" % ("PASS" if share >= 0.95 else "FAIL", share)


def _f4_round_ok(recs, server):
    ok_jobs = 0
    for r in recs:
        if r["max_status"] >= 500:
            return False
        if r["tag"] is None:
            return False   # the answer POST itself failed (no id returned)
        job = server.get(r["tag"])
        if job is None and not r["video_flag"]:
            job = {"status": "busy"}   # refused on the ask side before a worker job, so no server line exists
        if job is None:
            return False
        if job["status"] == "ok":
            ok_jobs += 1
            if job.get("ready_ms") is None or job["ready_ms"] > 7000 or job.get("underrun") != "1":
                return False
        elif r["video_final"] != "off" or job["status"] not in ("no_voice", "busy"):
            return False
    return ok_jobs <= 3


def _f4(records, server):
    rounds = {}
    for r in records:
        if r.get("mode") == "burst":
            rounds.setdefault(r["round"], []).append(r)
    if not rounds:
        return "F4 FAIL no burst records"
    ok = all(_f4_round_ok(recs, server) for recs in rounds.values())
    return "F4 %s" % ("PASS" if ok else "FAIL")


def _f8(records):
    a = [r["ms_answer"] for r in records if r.get("mode") == "f8" and r.get("phase") == "A" and r["invite"] == "d"]
    b = [r["ms_answer"] for r in records if r.get("mode") == "f8" and r.get("phase") == "B" and r["invite"] == "d"]
    if not a or not b:
        return "F8 FAIL p50 B/A=n/a p90 B/A=n/a"
    r50 = statistics.median(b) / statistics.median(a)
    r90 = _pct(b, 0.90) / _pct(a, 0.90)
    return "F8 %s p50 B/A=%.2f p90 B/A=%.2f" % ("PASS" if r50 <= 1.10 and r90 <= 1.10 else "FAIL", r50, r90)


def _f8_control(records):
    def ms(phase):
        return [r["ms_answer"] for r in records
                if r.get("mode") == "f8" and r.get("phase") == phase and r["invite"] == "d"]
    b, c = ms("B"), ms("C")
    if not b or not c:
        return "F8-video-effect n/a (no control phase)"
    r50 = statistics.median(b) / statistics.median(c)
    r90 = _pct(b, 0.90) / _pct(c, 0.90)
    return "F8-video-effect %s p50 B/C=%.2f p90 B/C=%.2f" % ("PASS" if r50 <= 1.10 and r90 <= 1.10 else "FAIL", r50, r90)


def summarize(files, server_log):
    records = []
    for f in files:
        for line in Path(f).read_text().splitlines():
            if line.strip():
                records.append(json.loads(line))
    server = _load_server(server_log)
    for line in (_f1(records, server), _f2(records), _f4(records, server), _f8(records),
                 _f8_control(records)):
        print(line)


# ---- CLI ----

def _parser():
    p = argparse.ArgumentParser(prog="video_probe")
    p.add_argument("--base")
    p.add_argument("--module", default="part4")
    p.add_argument("--questions")
    p.add_argument("--mode", choices=["latency", "burst", "f8", "save"])
    p.add_argument("--n", type=int, default=10)
    p.add_argument("--video", choices=["on", "off"], default="on")
    p.add_argument("--gap-s", type=float, default=20.0)
    p.add_argument("--out")
    p.add_argument("--save")
    p.add_argument("--summarize", nargs="+")
    p.add_argument("--server-log")
    return p


def main(argv=None, allow_http=False):
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    if args.summarize:
        summarize(args.summarize, args.server_log)
        return 0
    base = args.base or ""
    scheme_ok = base.startswith("https://") or (allow_http and base.startswith("http://"))
    if not scheme_ok or not base.endswith("/api/ask"):
        print("error: --base must start with https:// and end with /api/ask", file=sys.stderr)
        return 2
    if args.mode is None or not args.questions or not args.out:
        print("error: --mode, --questions and --out are required", file=sys.stderr)
        return 2
    out = Path(args.out)
    if _inside_repo(out) or (out / "records.jsonl").exists():
        print("error: --out must be outside the repository and not already hold records.jsonl", file=sys.stderr)
        return 2
    save = Path(args.save) if args.save else None
    if args.mode == "save" and (save is None or _inside_repo(save)):
        print("error: save mode needs --save outside the repository", file=sys.stderr)
        return 2
    invites = [x.strip() for x in os.environ.get("ASK_PROBE_INVITES", "").split(",") if x.strip()][:4]
    need = {"latency": 1, "save": 1, "burst": 3, "f8": 4}[args.mode]
    if len(invites) < need:
        print("error: mode %s needs at least %d invites in ASK_PROBE_INVITES" % (args.mode, need), file=sys.stderr)
        return 2
    try:
        data = json.loads(Path(args.questions).read_text())
    except (OSError, ValueError):
        print("error: cannot read --questions", file=sys.stderr)
        return 2
    items = data.get("questions", []) if isinstance(data, dict) else data
    questions = [q["q"] for q in items if q.get("cat") == "in-scope" and q.get("module") == args.module]
    if not questions:
        print("error: no in-scope questions for the module", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    probe = Probe(base, args.module, questions, invites, args.mode, out / "records.jsonl", save)
    if args.mode == "latency":
        probe.run_latency(args.n, args.gap_s, args.video == "on")
    elif args.mode == "save":
        probe.run_save(args.n, args.gap_s)
    elif args.mode == "burst":
        probe.run_burst(args.n)
    else:
        probe.run_f8(args.n, args.gap_s)
    return 0


if __name__ == "__main__":
    sys.exit(main())
