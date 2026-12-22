import os
import re
import stat
import subprocess
import sys
from pathlib import Path

from test_bench_run import fake_bin, make_clips
import common

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "tools" / "bench"
SCRIPTS = ("run_matrix.sh", "trt_rebuild.sh", "host_facts.sh")


def sh(script, tmp_path, args=(), env=None, timeout=120):
    e = {**os.environ, **(env or {})}
    return subprocess.run(["bash", str(BENCH / script), *args], env=e,
                          capture_output=True, text=True, timeout=timeout,
                          cwd=str(tmp_path))


def write_exe(path, body):
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


def tool_bin(tmp_path):
    b = tmp_path / "tbin"
    b.mkdir(exist_ok=True)
    if not (b / "sha256sum").exists():
        write_exe(b / "sha256sum", 'exec shasum -a 256 "$@"\n')
    return b


def test_scripts_parse_and_are_executable():
    for s in SCRIPTS:
        p = BENCH / s
        assert subprocess.run(["bash", "-n", str(p)]).returncode == 0
        assert p.stat().st_mode & 0o111


def test_run_matrix_fake_end_to_end(tmp_path):
    clips = tmp_path / "clips"
    make_clips(clips)
    src = tmp_path / "src.png"
    src.write_bytes(b"x")
    out = tmp_path / "out"
    env = {
        "PATH": f"{fake_bin(tmp_path)}:{os.environ['PATH']}",
        "BENCH_OUT": str(out), "BENCH_SOURCE": str(src),
        "BENCH_CLIPS": str(clips), "BENCH_MODELS": "fake/fake",
        "BENCH_ENCODER": "0", "BENCH_FAKE_SPEED": "50",
        "BENCH_CONCURRENCY": "1 3", "BENCH_MODES": "online",
        "BENCH_PYTHON": sys.executable,
    }
    r = sh("run_matrix.sh", tmp_path, env=env)
    assert r.returncode == 0, r.stderr
    recs = common.read_jsonl([out / "results.jsonl"])
    assert sum(1 for x in recs if x["kind"] == "host") == 2
    assert sum(1 for x in recs if x["kind"] == "stream") == 12
    assert "== fake/fake ==" in r.stdout
    assert "c3 speed>=1.0 PASS" in r.stdout
    assert "c2 speed>=1.0 FAIL missing" in r.stdout
    env.pop("BENCH_OUT")
    env["BENCH_OUT"] = ""
    r = sh("run_matrix.sh", tmp_path, env=env)
    assert r.returncode == 2
    assert "BENCH_OUT" in r.stderr


def test_run_matrix_exits_3_when_gpu_stays_busy(tmp_path):
    clips = tmp_path / "clips"
    make_clips(clips)
    src = tmp_path / "src.png"
    src.write_bytes(b"x")
    fb = tmp_path / "fakebin"
    fb.mkdir()
    write_exe(fb / "nvidia-smi", 'echo "123, python"\n')
    write_exe(fb / "sleep", "exit 0\n")
    env = {
        "PATH": f"{fb}:{os.environ['PATH']}",
        "BENCH_OUT": str(tmp_path / "out"), "BENCH_SOURCE": str(src),
        "BENCH_CLIPS": str(clips), "BENCH_MODELS": "fake/fake",
        "BENCH_ENCODER": "0", "BENCH_CONCURRENCY": "1",
        "BENCH_MODES": "online", "BENCH_PYTHON": sys.executable,
    }
    r = sh("run_matrix.sh", tmp_path, env=env)
    assert r.returncode == 3
    assert "GPU still in use after 30 s" in r.stderr


def test_run_matrix_encoder_probe_gets_out(tmp_path):
    clips = tmp_path / "clips"
    make_clips(clips)
    src = tmp_path / "src.png"
    src.write_bytes(b"x")
    out = tmp_path / "out"
    fb = fake_bin(tmp_path)
    write_exe(fb / "ffmpeg", "exit 0\n")
    env = {
        "PATH": f"{fb}:{os.environ['PATH']}",
        "BENCH_OUT": str(out), "BENCH_SOURCE": str(src),
        "BENCH_CLIPS": str(clips), "BENCH_MODELS": "fake/fake",
        "BENCH_ENCODER": "1", "BENCH_FAKE_SPEED": "50",
        "BENCH_CONCURRENCY": "1 3", "BENCH_MODES": "online",
        "BENCH_PYTHON": sys.executable,
    }
    r = sh("run_matrix.sh", tmp_path, env=env)
    assert r.returncode == 0, r.stderr
    recs = common.read_jsonl([out / "results.jsonl"])
    enc = [x for x in recs if x["kind"] == "encoder"]
    assert sorted(x["concurrency"] for x in enc) == [1, 3]
    assert all(x["seconds"] == 45 and x["fps"] == 25 for x in enc)


def test_trt_rebuild_guards(tmp_path):
    tb = tool_bin(tmp_path)
    smi = tmp_path / "smi"
    smi.mkdir()
    write_exe(smi / "nvidia-smi", "echo 8.0\n")
    repo = tmp_path / "repo"
    repo.mkdir()
    target = tmp_path / "trt"
    py = tmp_path / "fakepy"
    write_exe(py, 'while [ $# -gt 0 ]; do [ "$1" = --trt_dir ] && d="$2"; '
                  'shift; done; mkdir -p "$d"; echo e > "$d/a.engine"\n')
    env = {"PATH": f"{smi}:{tb}:{os.environ['PATH']}",
           "DITTO_REPO": str(repo), "DITTO_DATA_ROOT_TRT": str(target),
           "DITTO_PYTHON": str(py), "DITTO_TRT_ENGINE_COUNT": "1"}
    r = sh("trt_rebuild.sh", tmp_path, env=env)
    assert r.returncode == 3
    assert "expected an sm_89 GPU" in r.stderr
    write_exe(smi / "nvidia-smi", "echo 8.9\n")
    target.mkdir()
    (target / "old.engine").write_text("x")
    r = sh("trt_rebuild.sh", tmp_path, env=env)
    assert r.returncode == 4
    (target / "old.engine").unlink()
    r = sh("trt_rebuild.sh", tmp_path, env=env)
    assert r.returncode == 0, r.stderr
    assert "a.engine" in (target / "SHA256SUMS").read_text()
    assert "rebuilt in" in r.stdout
    r = sh("trt_rebuild.sh", tmp_path, env={**env, "DITTO_REPO": ""})
    assert r.returncode == 2


def test_trt_rebuild_engine_count(tmp_path):
    tb = tool_bin(tmp_path)
    smi = tmp_path / "smi"
    smi.mkdir()
    write_exe(smi / "nvidia-smi", "echo 8.9\n")
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "cvt_onnx_to_trt.py").write_text("")
    py = tmp_path / "fakepy"

    def run(n, extra=None):
        target = tmp_path / f"trt{n}{len(extra or {})}"
        write_exe(py, 'while [ $# -gt 0 ]; do [ "$1" = --trt_dir ] && d="$2"; '
                      'shift; done; mkdir -p "$d"; i=1; '
                      f'while [ $i -le {n} ]; do : > "$d/e$i.engine"; '
                      'i=$((i+1)); done\n')
        env = {"PATH": f"{smi}:{tb}:{os.environ['PATH']}",
               "DITTO_REPO": str(repo), "DITTO_DATA_ROOT_TRT": str(target),
               "DITTO_PYTHON": str(py), **(extra or {})}
        return sh("trt_rebuild.sh", tmp_path, env=env), target

    r, target = run(12)
    assert r.returncode == 0, r.stderr
    assert (target / "SHA256SUMS").exists()
    r, target = run(11)
    assert r.returncode == 5
    assert "expected 12" in r.stderr and "found 11" in r.stderr
    assert not (target / "SHA256SUMS").exists()
    r, target = run(3, {"DITTO_TRT_ENGINE_COUNT": "3"})
    assert r.returncode == 0, r.stderr


def test_host_facts_never_reads_host_identity(tmp_path):
    src = (BENCH / "host_facts.sh").read_text()
    for pat in (r"\bhostname\b", r"\bip (a|addr|route)\b", r"ifconfig",
                r"\bcurl\b", r"\bwget\b", r"\baws\b", r"169\.254",
                r"/etc/hosts"):
        assert not re.search(pat, src), pat
    tb = tool_bin(tmp_path)
    write_exe(tb / "nvidia-smi",
              'case "$*" in *driver_version*) echo "550.1, NVIDIA L40S, 8.9";;'
              ' *) echo "CUDA Version: 12.4";; esac\n')
    for n in ("pyd", "pyf"):
        write_exe(tmp_path / n,
                  'case "$1" in -V) echo "Python 3.10.0";;'
                  ' -c) echo 8.6.1;; -m) echo "pkg==1.0";; esac\n')
    out = tmp_path / "facts"
    env = {"PATH": f"{tb}:{os.environ['PATH']}",
           "DITTO_PYTHON": str(tmp_path / "pyd"),
           "FLASHHEAD_PYTHON": str(tmp_path / "pyf"),
           "DITTO_REPO": str(tmp_path / "nodir"),
           "FLASHHEAD_REPO": str(tmp_path / "nodir"),
           "DITTO_DATA_ROOT_TRT": str(tmp_path / "nodir")}
    r = sh("host_facts.sh", tmp_path, args=[str(out)], env=env)
    assert r.returncode == 0, r.stderr
    text = (out / "host-facts.txt").read_text()
    for label in ("python-ditto", "python-flashhead", "driver", "gpu", "cuda",
                  "tensorrt", "ditto-commit", "flashhead-commit",
                  "engines-sha256", "recorded", "flashhead-lossy-accel",
                  "bench-commit"):
        assert re.search(rf"^{label}\b", text, re.M), label
    assert "pkg==1.0" in (out / "requirements-ditto.lock.txt").read_text()
    assert (out / "requirements-flashhead.lock.txt").exists()


def test_host_facts_bench_commit_from_script_location(tmp_path):
    import shutil
    tb = tool_bin(tmp_path)
    write_exe(tb / "nvidia-smi", "exit 1\n")
    write_exe(tmp_path / "py", "exit 1\n")
    for name, want in (("abc1234def", "abc1234def"), ("not-a-sha", "unknown")):
        d = tmp_path / name / "ask-video" / "tools" / "bench"
        d.mkdir(parents=True)
        shutil.copy(BENCH / "host_facts.sh", d / "host_facts.sh")
        out = tmp_path / ("out-" + name)
        env = {**os.environ, "PATH": f"{tb}:{os.environ['PATH']}",
               "DITTO_PYTHON": str(tmp_path / "py"),
               "FLASHHEAD_PYTHON": str(tmp_path / "py")}
        r = subprocess.run(["bash", str(d / "host_facts.sh"), str(out)],
                           env=env, capture_output=True, text=True,
                           cwd=str(tmp_path))
        assert r.returncode == 0, r.stderr
        assert f"bench-commit {want}\n" in (out / "host-facts.txt").read_text()


def test_bench_has_no_ip_literals_or_secrets():
    header = re.compile("BEGIN [A-Z ]*PRIVATE" + " KEY")
    pats = (re.compile(r"(?<!==)\b\d{1,3}(\.\d{1,3}){3}\b"),
            re.compile(r"hf_[A-Za-z0-9]{20,}"),
            re.compile(r"AKIA[0-9A-Z]{16}"), header)
    for p in ROOT.rglob("*"):
        if (not p.is_file() or ".pytest_cache" in p.parts
                or "__pycache__" in p.parts or p == Path(__file__).resolve()):
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for pat in pats:
            assert not pat.search(text), (p, pat.pattern)


def test_runbook_covers_steps():
    text = (BENCH / "RUNBOOK.md").read_text()
    for needle in ("trt_rebuild.sh", "run_matrix.sh", "--cold-start",
                   "blind_prep.py", "evaluate.py", "host_facts.sh",
                   "prep_inputs.py", "timed_cmd.py", "HF_HUB_OFFLINE=1",
                   "shred -u", "--look-ok", "Claude never runs",
                   "never media or keys"):
        assert needle in text, needle
