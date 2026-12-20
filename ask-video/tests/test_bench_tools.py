import json
import os
import subprocess
import sys
from pathlib import Path

import common

BENCH = Path(__file__).resolve().parents[1] / "tools" / "bench"

ENCODER_KEYS = {
    "kind", "concurrency", "seconds", "fps", "status", "exit_codes",
    "wall_s_max", "cpu_s_total", "cpu_pct_per_stream", "realtime",
    "schema", "ts",
}


def fake_bin(tmp_path):
    b = tmp_path / "fakebin"
    b.mkdir(exist_ok=True)
    ff = b / "ffmpeg"
    ff.write_text(
        "#!/bin/sh\n"
        'printf \'%s\\n\' "$@" >> "$FAKE_LOG"\n'
        'echo "---" >> "$FAKE_LOG"\n'
        "sleep 0.05\n"
        'for last; do :; done\n'
        'printf x > "$last"\n'
        '[ -n "$FAKE_FAIL" ] && exit 1\n'
        "exit 0\n"
    )
    ff.chmod(0o755)
    fp = b / "ffprobe"
    fp.write_text("#!/bin/sh\necho 12.5\n")
    fp.chmod(0o755)
    return b


def run_tool(tmp_path, script, args, extra_env=None):
    env = {
        **os.environ,
        **(extra_env or {}),
        "FAKE_LOG": str(tmp_path / "ffmpeg.log"),
        "PATH": f"{fake_bin(tmp_path)}:{os.environ['PATH']}",
    }
    return subprocess.run(
        [sys.executable, str(BENCH / script), *args],
        env=env, capture_output=True, text=True, timeout=60,
    )


def ffmpeg_lines(tmp_path):
    p = tmp_path / "ffmpeg.log"
    if not p.exists():
        return []
    calls, cur = [], []
    for line in p.read_text().splitlines():
        if line == "---":
            calls.append(cur)
            cur = []
        else:
            cur.append(line)
    return calls


def opt(argv, flag):
    return argv[argv.index(flag) + 1]


def test_encode_probe_argv_and_record(tmp_path):
    out = tmp_path / "out"
    r = run_tool(tmp_path, "encode_probe.py",
                 ["--concurrency", "3", "--seconds", "1", "--fps", "25",
                  "--out", str(out)])
    assert r.returncode == 0, r.stderr
    lines = ffmpeg_lines(tmp_path)
    assert len(lines) == 3
    for argv in lines:
        assert argv.count("-re") == 2
        assert opt(argv, "-t") == "1"
        assert opt(argv, "-f") == "lavfi" and argv[-3:-1] == ["-f", "mp4"]
        assert opt(argv, "-profile:v") == "main"
        assert opt(argv, "-level:v") == "3.1"
        assert opt(argv, "-g") == "25"
        assert opt(argv, "-keyint_min") == "25"
        assert opt(argv, "-b:v") == "700k"
        assert opt(argv, "-maxrate") == "700k"
        assert opt(argv, "-bufsize") == "700k"
        assert opt(argv, "-force_key_frames") == "expr:gte(t,n_forced*1)"
        assert opt(argv, "-movflags") == (
            "empty_moov+default_base_moof+frag_keyframe")
        assert opt(argv, "-ar") == "48000"
        assert opt(argv, "-frag_duration") == "1000000"
    recs = common.read_jsonl([out / "results.jsonl"])
    assert len(recs) == 1
    rec = recs[0]
    assert set(rec) == ENCODER_KEYS
    assert rec["kind"] == "encoder"
    assert rec["status"] == "ok"
    assert rec["realtime"] is True
    assert rec["exit_codes"] == [0, 0, 0]
    assert not list(out.glob("enc_*.mp4"))


def test_encode_probe_failure_status(tmp_path):
    out = tmp_path / "out"
    r = run_tool(tmp_path, "encode_probe.py",
                 ["--concurrency", "1", "--seconds", "1", "--out", str(out)],
                 {"FAKE_FAIL": "1"})
    assert r.returncode == 1
    rec = common.read_jsonl([out / "results.jsonl"])[-1]
    assert rec["status"] == "error"
    assert rec["exit_codes"] == [1]


def test_timed_cmd_record_and_exit_code(tmp_path):
    out = tmp_path / "out"
    media = tmp_path / "m.mp4"
    media.write_bytes(b"x")
    r = run_tool(tmp_path, "timed_cmd.py",
                 ["--name", "t", "--media", str(media), "--out", str(out),
                  "--", "sh", "-c", "exit 0"])
    assert r.returncode == 0, r.stderr
    rec = common.read_jsonl([out / "results.jsonl"])[-1]
    assert rec["kind"] == "external"
    assert rec["status"] == "ok"
    assert rec["media_s"] == 12.5
    assert rec["speed"] > 0
    assert not any("cmd" in k for k in rec)
    r = run_tool(tmp_path, "timed_cmd.py",
                 ["--name", "t", "--media", str(media), "--out", str(out),
                  "--", "sh", "-c", "exit 3"])
    assert r.returncode == 3
    rec = common.read_jsonl([out / "results.jsonl"])[-1]
    assert rec["status"] == "error"
    assert rec["exit_code"] == 3
    assert rec["media_s"] is None
    r = run_tool(tmp_path, "timed_cmd.py",
                 ["--name", "t", "--media", str(media), "--out", str(out)])
    assert r.returncode == 2


def blind_args(tmp_path, seed="7"):
    for n in ("ref", "a", "b", "c"):
        (tmp_path / f"{n}.mp4").write_bytes(b"x")
    args = ["--reference", str(tmp_path / "ref.mp4"),
            "--candidate", f"alpha={tmp_path / 'a.mp4'}",
            "--candidate", f"beta={tmp_path / 'b.mp4'}",
            "--candidate", f"gamma={tmp_path / 'c.mp4'}",
            "--out", str(tmp_path / "blind"),
            "--key", str(tmp_path / "key.json")]
    if seed is not None:
        args += ["--seed", seed]
    return args


def test_blind_prep_pairs_key_and_ratings(tmp_path):
    r = run_tool(tmp_path, "blind_prep.py", blind_args(tmp_path))
    assert r.returncode == 0, r.stderr
    assert "wrote 3 pairs; open the key only after rating" in r.stdout
    out = tmp_path / "blind"
    for i in (1, 2, 3):
        assert (out / f"pair_{i:02d}.mp4").exists()
    key = json.loads((tmp_path / "key.json").read_text())
    assert sorted(key) == ["pair_01", "pair_02", "pair_03"]
    for v in key.values():
        assert sorted(v) == ["left", "right"]
        assert [v["left"], v["right"]].count("reference") == 1
    rows = (out / "ratings.csv").read_text().splitlines()
    assert len(rows) == 4
    assert rows[0] == ("pair,better(left/right/same),teeth_left(1-5),"
                       "teeth_right(1-5),expression_left(1-5),"
                       "expression_right(1-5),head_motion_left(1-5),"
                       "head_motion_right(1-5),notes")
    assert rows[1] == "pair_01"
    calls = ffmpeg_lines(tmp_path)
    assert len(calls) == 3
    chain = "crop='min(iw,ih)':'min(iw,ih)',scale=512:512,setsar=1,fps=25"
    for argv in calls:
        assert "hstack=inputs=2" in opt(argv, "-filter_complex")
        fc = opt(argv, "-filter_complex")
        assert f"[0:v]{chain}[l]" in fc and f"[1:v]{chain}[r]" in fc
        inputs = [argv[k + 1] for k, t in enumerate(argv) if t == "-i"]
        ref_i = [k for k, pth in enumerate(inputs)
                 if pth.endswith("ref.mp4")][0]
        assert f"{ref_i}:a?" in argv
        assert opt(argv, "-map_metadata") == "-1"
        assert opt(argv, "-map_metadata:s:v") == "-1"
        assert opt(argv, "-map_metadata:s:a") == "-1"
        assert opt(argv, "-fflags") == "+bitexact"
        assert opt(argv, "-flags:v") == "+bitexact"
        assert opt(argv, "-flags:a") == "+bitexact"
        assert "-shortest" in argv
    assert "truncated" in r.stderr
    first_key = key
    r = run_tool(tmp_path, "blind_prep.py", blind_args(tmp_path))
    assert r.returncode == 0, r.stderr
    assert json.loads((tmp_path / "key.json").read_text()) == first_key


def test_blind_key_inside_out_is_refused(tmp_path):
    args = blind_args(tmp_path)
    args[args.index("--key") + 1] = str(tmp_path / "blind" / "key.json")
    r = run_tool(tmp_path, "blind_prep.py", args)
    assert r.returncode == 2
    args = blind_args(tmp_path)
    args[args.index("--out") + 1] = str(common.REPO_ROOT / "ask-video" / "x")
    r = run_tool(tmp_path, "blind_prep.py", args)
    assert r.returncode == 2


def test_blind_malformed_candidate_refused(tmp_path):
    args = blind_args(tmp_path)
    args[args.index("--candidate") + 1] = "nolabelpath"
    r = run_tool(tmp_path, "blind_prep.py", args)
    assert r.returncode == 2
    assert not (tmp_path / "blind").exists()


def test_blind_duplicate_or_reference_label_refused(tmp_path):
    args = blind_args(tmp_path)
    args[args.index("--candidate") + 1] = f"beta={tmp_path / 'a.mp4'}"
    r = run_tool(tmp_path, "blind_prep.py", args)
    assert r.returncode == 2
    args = blind_args(tmp_path)
    args[args.index("--candidate") + 1] = f"reference={tmp_path / 'a.mp4'}"
    r = run_tool(tmp_path, "blind_prep.py", args)
    assert r.returncode == 2
    assert not list((tmp_path / "blind").glob("*")) if (
        tmp_path / "blind").exists() else True
    assert not (tmp_path / "ffmpeg.log").exists()


def test_blind_missing_input_refused_before_output(tmp_path):
    args = blind_args(tmp_path)
    (tmp_path / "b.mp4").unlink()
    r = run_tool(tmp_path, "blind_prep.py", args)
    assert r.returncode == 2
    assert not (tmp_path / "blind").exists()
    assert not (tmp_path / "key.json").exists()
    assert not (tmp_path / "ffmpeg.log").exists()
