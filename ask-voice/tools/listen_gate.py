"""Listening-gate renderer. Run by hand in the spike venv on the test node; imports no Flask."""
import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np

from ask_service.spoken import MAX_RENDER_CHARS, chunk, prepare, rewrite
from voice_service.engine import QwenEngine
from voice_service.pronounce import PRONUNCIATIONS
from voice_service.registry import Voice
from voice_service.synth import check_gpu, render_samples
from voice_service.wav import encode_wav, wav_seconds

MODES = ("groups", "two", "one")
STYLE = "teacher_warm"
CARRIER = "Next, we look at {term} in a little more detail."


def _torch_device_count() -> int:
    import torch

    return torch.cuda.device_count()


def _urllib_chat(model_url: str):
    def chat(body: dict, timeout: float) -> str:
        req = urllib.request.Request(
            model_url.rstrip("/") + "/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())["choices"][0]["message"]["content"]

    return chat


def _load_items(path: str) -> list[dict]:
    text = Path(path).read_text(encoding="utf-8")
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return data
    except ValueError:
        pass
    rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    return [r for r in rows if r.get("event") == "result" and r.get("pass") == 1
            and r.get("basis") in ("slides", "general") and not r.get("leaked")]


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="listen_gate")
    p.add_argument("--items")
    p.add_argument("--ids", required=True)
    p.add_argument("--umm", default="")
    p.add_argument("--modes", default=",".join(MODES))
    p.add_argument("--ref-wav", required=True)
    p.add_argument("--ref-txt", required=True)
    p.add_argument("--revision")
    p.add_argument("--model-url")
    p.add_argument("--model")
    p.add_argument("--out", required=True)
    p.add_argument("--carrier", action="store_true")
    return p


def _out_ok(out: Path) -> bool:
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        return False
    anc = out.resolve().parent
    while not anc.exists():
        anc = anc.parent
    r = subprocess.run(["git", "-C", str(anc), "rev-parse", "--is-inside-work-tree"],
                       capture_output=True, text=True)
    return r.returncode != 0


def main(argv, chat=None, engine=None, device_count=None) -> int:
    p = _parser()
    a = p.parse_args(argv)
    ids = [i for i in a.ids.split(",") if i]
    if not 1 <= len(ids) <= 40:
        p.error("--ids needs 1 to 40 ids")
    modes = [m for m in a.modes.split(",") if m]
    if not modes or any(m not in MODES for m in modes):
        p.error("--modes must be from groups,two,one")
    if not a.carrier and not (a.items and a.model_url and a.model):
        p.error("--items, --model-url and --model are required unless --carrier")
    out = Path(a.out)
    if not _out_ok(out):
        print("refusing: --out must be empty and outside any git repo", file=sys.stderr)
        return 2
    if not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", i) for i in ids):
        print("invalid id (letters, digits, _ and - only)", file=sys.stderr)
        return 2
    by_id = {}
    if not a.carrier:
        by_id = {str(i["id"]): i for i in _load_items(a.items)}
        missing = [i for i in ids if i not in by_id]
        if missing:
            print("unknown ids: " + ",".join(missing), file=sys.stderr)
            return 2
    check_gpu(os.environ, device_count or _torch_device_count)
    if engine is None:
        engine = QwenEngine(a.revision, os.environ)
        engine.load()
    voice = Voice("gate", Path(a.ref_wav), Path(a.ref_txt).read_text(encoding="utf-8").strip())
    out.mkdir(mode=0o700, parents=True, exist_ok=True)

    if a.carrier:
        entries = []
        for n, (term, spoken) in enumerate(PRONUNCIATIONS.items(), 1):
            samples, rate = render_samples(engine, voice, CARRIER.format(term=term), STYLE)
            name = f"pron-{n:02d}.wav"
            (out / name).write_bytes(encode_wav(samples, rate))
            entries.append({"file": name, "term": term, "spoken": spoken})
            print(f"{name} {term} {wav_seconds(len(samples), rate):.2f}")
        (out / "report.json").write_text(json.dumps(entries, indent=2), encoding="utf-8")
        return 0

    umm = set(x for x in a.umm.split(",") if x)
    chat = chat or _urllib_chat(a.model_url)
    report = []
    for iid in ids:
        item = by_id[iid]
        sid = ("00000000" if iid in umm else "00000001") + secrets.token_hex(12)
        rw = rewrite(chat, a.model, item["answer"], item["basis"])
        row = {"id": iid, "basis": item["basis"], "status": rw.status, "retried": rw.retried,
               "shortened": False, "rewrite_ms": rw.ms, "spoken": None, "words": None, "modes": {}}
        report.append(row)
        if rw.status is not None:
            continue
        prep = prepare(rw.body, item["answer"], item["answer"], item["basis"], sid, canaries=())
        row.update(status=prep.status, shortened=prep.shortened, spoken=prep.spoken, words=prep.body_words)
        if prep.status is not None:
            continue
        for mode in modes:
            texts = chunk(prep.spoken, mode)
            parts, audio_s, render_ms = [], [], []
            for t in texts:
                t0 = time.monotonic()
                samples, rate = render_samples(engine, voice, t, STYLE)
                render_ms.append(int((time.monotonic() - t0) * 1000))
                audio_s.append(wav_seconds(len(samples), rate))
                parts.append(samples)
            (out / f"{iid}.{mode}.wav").write_bytes(encode_wav(np.concatenate(parts), rate))
            chars = [len(t) for t in texts]
            row["modes"][mode] = {"chunks": texts, "chars": chars, "audio_s": audio_s,
                                  "render_ms": render_ms, "over_limit": any(c > MAX_RENDER_CHARS for c in chars)}
            print(f"{iid} {mode} {len(texts)} {sum(audio_s):.2f}")
    (out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
