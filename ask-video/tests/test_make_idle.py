import hashlib
import json
import os
import stat
import sys
from pathlib import Path

import pytest

import make_idle
from make_idle import REPO_ROOT, main
from video_service.models import FakeModel

SRC = b"not-a-real-image"


def _sha(b):
    return hashlib.sha256(b).hexdigest()


@pytest.fixture
def ident(tmp_path, monkeypatch):
    d = tmp_path / "ids" / "reuben"
    d.mkdir(parents=True)
    (d / "source.png").write_bytes(SRC)
    (d / "SHA256SUMS").write_text(f"{_sha(SRC)}  source.png\n")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "ffmpeg.log"
    script = bindir / "ffmpeg"
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "data = sys.stdin.buffer.read()\n"
        "with open(os.environ['FAKE_LOG'], 'a') as f:\n"
        "    f.write(json.dumps({'argv': sys.argv[1:], 'stdin': len(data)}) + '\\n')\n"
        "open(sys.argv[-1], 'wb').write(b'x' * int(os.environ['FAKE_BYTES']))\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("FAKE_BYTES", "1000")
    return tmp_path / "ids", d, log


def _calls(log):
    return [json.loads(line) for line in log.read_text().splitlines()]


def _run(root, extra=()):
    return main(["--identity-dir", str(root), "--name", "reuben", *extra],
                model_factory=lambda name, env: FakeModel())


def test_make_idle_forward_reverse_and_sums(ident, capsys):
    root, d, log = ident
    assert _run(root) == 0
    calls = _calls(log)
    assert len(calls) == 1
    assert calls[0]["stdin"] == 148 * 48 * 64 * 3
    assert "-crf" in calls[0]["argv"]
    assert calls[0]["argv"][calls[0]["argv"].index("-crf") + 1] == "23"
    idle = d / "idle.mp4"
    assert idle.read_bytes() == b"x" * 1000
    sums = (d / "SHA256SUMS").read_text().splitlines()
    assert f"{_sha(SRC)}  source.png" in sums
    assert f"{_sha(idle.read_bytes())}  idle.mp4" in sums
    assert len(sums) == 2
    assert capsys.readouterr().out == "idle.mp4 1000 bytes, 148 frames\n"
    assert [p.name for p in d.iterdir() if p.name not in {"source.png", "idle.mp4", "SHA256SUMS"}] == []


def test_replaces_existing_idle_line(ident):
    root, d, log = ident
    assert _run(root) == 0
    assert _run(root) == 0
    sums = (d / "SHA256SUMS").read_text().splitlines()
    assert sum(1 for s in sums if s.endswith("  idle.mp4")) == 1


def test_crf_retry_then_fail(ident, capsys, monkeypatch):
    root, d, log = ident
    monkeypatch.setenv("FAKE_BYTES", str(2 * 1024 * 1024))
    assert _run(root) == 1
    crfs = [c["argv"][c["argv"].index("-crf") + 1] for c in _calls(log)]
    assert crfs == ["23", "27", "31", "35"]
    assert "idle loop over 1 MB" in capsys.readouterr().err
    assert not (d / "idle.mp4").exists()


def test_refuses_repo_path(ident, capsys):
    root, d, log = ident
    rc = main(["--identity-dir", str(REPO_ROOT / "nope"), "--name", "reuben"],
              model_factory=lambda name, env: FakeModel())
    assert rc == 2
    assert "refused: identity dir must be outside the repository" in capsys.readouterr().err
    assert not log.exists()


def test_modes_600(ident):
    root, d, log = ident
    assert _run(root) == 0
    for n in ("idle.mp4", "SHA256SUMS"):
        assert stat.S_IMODE(os.stat(d / n).st_mode) == 0o600


def _rec(made):
    return lambda name, env: (made.append(name), FakeModel())[1]


def test_refuses_bad_name(ident, capsys):
    root, d, log = ident
    for n in ["..", "../reuben", "a/b", "Reuben", "", "x" * 33]:
        made = []
        rc = main(["--identity-dir", str(root), "--name", n], model_factory=_rec(made))
        assert rc == 2
        assert "refused: --name must match [a-z0-9_-]{1,32}" in capsys.readouterr().err
        assert made == []
    assert not log.exists()


def test_refuses_name_symlinked_into_repo(ident, capsys):
    root, d, log = ident
    (root / "evil").symlink_to(REPO_ROOT / "ask-video")
    made = []
    rc = main(["--identity-dir", str(root), "--name", "evil"], model_factory=_rec(made))
    assert rc == 2
    assert "refused: identity dir must be outside the repository" in capsys.readouterr().err
    assert made == [] and not log.exists()


def test_refuses_non_positive_seconds(ident, capsys):
    root, d, log = ident
    made = []
    for s in ["0", "-1", "nan", "inf"]:
        rc = main(["--identity-dir", str(root), "--name", "reuben", f"--seconds={s}"], model_factory=_rec(made))
        assert rc == 2
        assert "refused: --seconds must be a positive number" in capsys.readouterr().err
        assert made == []
    assert not log.exists()


def test_refuses_seconds_too_short_for_one_frame(ident, capsys):
    root, d, log = ident
    rc = _run(root, ["--seconds=0.01"])
    assert rc == 2
    assert "refused: --seconds too short for one frame" in capsys.readouterr().err
    assert not log.exists()
    assert not (d / "idle.mp4").exists()


def test_sums_written_atomically(ident, monkeypatch):
    root, d, log = ident
    real = os.replace
    seen = []
    monkeypatch.setattr(make_idle.os, "replace",
                        lambda s, t: (seen.append((Path(s).name, Path(t).name)), real(s, t))[1])
    assert _run(root) == 0
    assert seen == [(".idle.tmp.mp4", "idle.mp4"), (".SHA256SUMS.tmp", "SHA256SUMS")]


def test_sums_write_failure_keeps_old_sums_and_cleans_tmp(ident, monkeypatch, capsys):
    root, d, log = ident
    real = os.replace

    def spy(s, t):
        if Path(t).name == "SHA256SUMS":
            raise OSError("disk")
        return real(s, t)

    monkeypatch.setattr(make_idle.os, "replace", spy)
    assert _run(root) == 1
    assert "SHA256SUMS update failed; rerun make_idle" in capsys.readouterr().err
    assert (d / "SHA256SUMS").read_text() == f"{_sha(SRC)}  source.png\n"
    assert not (d / ".SHA256SUMS.tmp").exists()
    assert (d / "idle.mp4").exists()
