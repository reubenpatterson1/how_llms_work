import argparse
import hashlib
import json
import sys
import wave

from common import out_dir, wav_info

GAP_S = 0.3
TARGETS = (("in_15", 15), ("in_30", 30), ("in_45", 45))


def fail(msg):
    print(msg, file=sys.stderr)
    raise SystemExit(2)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--wav", action="append", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    out = out_dir(a.out)
    rates, total_s, pcm = set(), 0.0, []
    for p in a.wav:
        try:
            rate, _, secs = wav_info(p)
            with wave.open(p, "rb") as w:
                pcm.append(w.readframes(w.getnframes()))
        except (ValueError, OSError, EOFError, wave.Error) as e:
            fail(f"bad input {p}: {e}")
        rates.add(rate)
        total_s += secs
    if len(rates) != 1:
        fail("inputs must share one sample rate")
    rate = rates.pop()
    if total_s < 1.0:
        fail("total input under 1 s")
    gap = b"\x00\x00" * round(GAP_S * rate)
    need = 45 * rate
    buf = bytearray()
    while len(buf) // 2 < need:
        for d in pcm:
            buf += d
            buf += gap
    meta = {}
    for name, secs in TARGETS:
        path = out / f"{name}.wav"
        data = bytes(buf[: secs * rate * 2])
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(data)
        meta[name] = {"seconds": float(secs), "rate": rate,
                      "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        print(f"{name} {secs}")
    (out / "inputs.json").write_text(json.dumps(meta, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
