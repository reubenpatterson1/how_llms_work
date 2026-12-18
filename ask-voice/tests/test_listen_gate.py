import json, os, subprocess, sys, wave
from pathlib import Path
import pytest
import listen_gate
from voice_service.engine import StubEngine
from voice_service.pronounce import respell

R = Path(__file__).resolve().parents[2]
ITEMS = [{"id": "r3-a", "basis": "slides", "answer": "The KV cache keeps tokens warm. It speeds up prefill."},
         {"id": "r3-b", "basis": "general", "answer": "The slides don't cover that, but in general: Caches keep keys."}]

def chat_for(spoken):
    return lambda body, timeout: json.dumps({"spoken": spoken[body["messages"][1]["content"]]})

def run(tmp_path, *extra, spoken=None, engine=None):
    (tmp_path / "items.json").write_text(json.dumps(ITEMS)); (tmp_path / "ref.txt").write_text("REFERENCE-TRANSCRIPT-SENTINEL")
    spoken = spoken or {"WRITTEN ANSWER:\n" + ITEMS[0]["answer"]: "The KV cache keeps tokens warm. It speeds up prefill a lot.",
                        "WRITTEN ANSWER:\nCaches keep keys.": "Caches keep keys close at hand for later use."}
    argv = ["--items", str(tmp_path / "items.json"), "--ids", "r3-a,r3-b", "--umm", "r3-a", "--ref-wav", str(tmp_path / "ref.wav"),
            "--ref-txt", str(tmp_path / "ref.txt"), "--revision", "a" * 40, "--model-url", "http://127.0.0.1:1/v1", "--model", "m",
            "--out", str(tmp_path / "out"), *extra]
    return listen_gate.main(argv, chat=chat_for(spoken), engine=engine or StubEngine(), device_count=lambda: 1)

def test_writes_three_modes_and_report(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "2")
    assert run(tmp_path) == 0
    rep = {r["id"]: r for r in json.loads((tmp_path / "out" / "report.json").read_text())}
    assert "Umm, It speeds" in rep["r3-a"]["spoken"] and rep["r3-b"]["spoken"].startswith("That's not something the slides cover")
    for i in ("r3-a", "r3-b"):
        for m in ("groups", "two", "one"):
            w = wave.open(str(tmp_path / "out" / f"{i}.{m}.wav"))
            assert w.getnframes() == sum(len(respell(t)) * 240 for t in rep[i]["modes"][m]["chunks"])
    assert "REFERENCE-TRANSCRIPT-SENTINEL" not in capsys.readouterr().out + (tmp_path / "out" / "report.json").read_text()

def test_check_failure_reported_without_wav(tmp_path, monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "2")
    sp = {"WRITTEN ANSWER:\n" + ITEMS[0]["answer"]: "Wait, the slides cover this after all, you see.", "WRITTEN ANSWER:\nCaches keep keys.": "Caches keep keys close at hand for later use."}
    assert run(tmp_path, spoken=sp) == 0
    rep = {r["id"]: r for r in json.loads((tmp_path / "out" / "report.json").read_text())}
    assert rep["r3-a"]["status"] == "check_source_talk" and not list((tmp_path / "out").glob("r3-a.*.wav"))

def test_report_flags_over_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "2")
    long = " ".join(["tokenization"] * 59) + "."   # one 59-word sentence, 767 characters (over MAX_RENDER_CHARS = 600)
    ITEMS[0]["answer"] = long
    try:
        assert run(tmp_path, spoken={"WRITTEN ANSWER:\n" + long: long, "WRITTEN ANSWER:\nCaches keep keys.": "Caches keep keys close at hand for later use."}) == 0
    finally:
        ITEMS[0]["answer"] = "The KV cache keeps tokens warm. It speeds up prefill."
    rep = {r["id"]: r for r in json.loads((tmp_path / "out" / "report.json").read_text())}
    assert rep["r3-a"]["modes"]["one"]["over_limit"] is True and rep["r3-b"]["modes"]["one"]["over_limit"] is False

def test_refuses_out_inside_git_or_non_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "2")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert run(tmp_path) == 2
    other = tmp_path.parent / (tmp_path.name + "-o"); other.mkdir(); (other / "out").mkdir(); (other / "out" / "x").write_text("x")
    assert run(other) == 2

def test_refuses_without_single_gpu(tmp_path, monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0,1")
    with pytest.raises(RuntimeError): run(tmp_path)

def test_carrier_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "2"); eng = StubEngine()
    assert run(tmp_path, "--carrier", engine=eng) == 0
    assert len(list((tmp_path / "out").glob("pron-*.wav"))) == 13
    assert eng.calls[0][0] == "Next, we look at cue Laura in a little more detail."
    assert json.loads((tmp_path / "out" / "report.json").read_text())[0] == {"file": "pron-01.wav", "term": "QLoRA", "spoken": "cue Laura"}

def test_gate_imports_without_flask_or_heavy_libs():
    code = "import sys\nfor m in ('flask','werkzeug','requests','torch','faster_qwen3_tts','transformers'): sys.modules[m] = None\nimport listen_gate"
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(str(R / p) for p in ("ask-voice/tools", "ask-voice", "ask-instructor"))}
    r = subprocess.run([sys.executable, "-c", code], cwd=R, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr

def test_pack(tmp_path):
    env = {"ASK_VOICE_WORK": str(tmp_path), "PATH": "/usr/bin:/bin"}
    sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=R, capture_output=True, text=True, check=True).stdout.strip()
    assert subprocess.run(["bash", "ask-voice/deploy/pack.sh", sha], cwd=R, env=env).returncode == 0
    names = subprocess.run(["tar", "-tf", str(tmp_path / f"ask-voice-{sha}.tar")], capture_output=True, text=True, check=True).stdout.split()
    assert "ask-voice/voice_service/app.py" in names and "ask-instructor/ask_service/spoken.py" in names
    assert not [n for n in names if n.startswith("ask-instructor/tests") or n.endswith(".wav")]
    assert subprocess.run(["shasum", "-a", "256", "-c", f"ask-voice-{sha}.tar.sha256"], cwd=tmp_path).returncode == 0
    assert subprocess.run(["bash", "ask-voice/deploy/pack.sh", "not-a-sha"], cwd=R, env=env).returncode != 0

def test_refuses_missing_parent_inside_git(tmp_path, monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "2")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert run(tmp_path, "--out", str(tmp_path / "a" / "b" / "out")) == 2
    assert not (tmp_path / "a").exists()

def test_bad_input_exits_2_before_gpu_check(tmp_path, monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0,1")
    assert run(tmp_path, "--ids", "r3-zzz") == 2
    assert run(tmp_path, "--ids", "../evil") == 2

def test_out_dir_mode_700(tmp_path, monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "2")
    assert run(tmp_path) == 0
    assert (tmp_path / "out").stat().st_mode & 0o777 == 0o700
