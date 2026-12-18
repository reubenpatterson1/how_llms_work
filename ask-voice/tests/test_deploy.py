import io, os, pty, re, select, stat, subprocess, tarfile
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALL = str(ROOT / "deploy" / "install.sh")
SMOKE = str(ROOT / "deploy" / "smoke.sh")
SHA = "1234abc"
PROMPT = b"Type yes to continue: "

FAKES = {
    "python3.12": '#!/bin/sh\nmkdir -p "$3/bin"\nprintf \'#!/bin/sh\\necho "pip $*" >> "$FAKE_LOG"\\n\' > "$3/bin/pip"\nchmod +x "$3/bin/pip"\n',
    "sudo": '#!/bin/sh\nexec "$@"\n',
    "systemctl": '#!/bin/sh\necho "systemctl $*" >> "$FAKE_LOG"\n',
    "openssl": '#!/bin/sh\nwhile [ $# -gt 0 ]; do case "$1" in -keyout) echo FAKE-KEY > "$2";; -out) echo FAKE-CERT > "$2";; esac; shift; done\n',
    "sha256sum": '#!/bin/sh\nexec shasum -a 256 "$@"\n',
    "nvidia-smi": '#!/bin/sh\ncase "$*" in *compute-apps*) echo "1234, python, 100 MiB"; exit 0;; esac\n[ "${FAKE_GPU_OUT+x}" ] && { printf "%s" "$FAKE_GPU_OUT"; exit "${FAKE_GPU_RC:-0}"; }\n[ -n "$FAKE_GPU_RC" ] && exit "$FAKE_GPU_RC"\necho "2, Fake GPU, ${FAKE_GPU_USED:-100} MiB, 15360 MiB"\n',
    "id": '#!/bin/sh\ncase "$*" in *-un*) echo "${FAKE_USER:-ec2-user}"; exit 0;; esac\n[ -n "$FAKE_UID" ] && echo "$FAKE_UID" || exec /usr/bin/id "$@"\n',
    "curl": (
        '#!/bin/sh\necho "curl $*" >> "$FAKE_LOG"\n'
        'out=""; hdr=""; url=""\n'
        'while [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift;; -D) hdr="$2"; shift;; https://*) url="$1";; esac; shift; done\n'
        'case "$url" in */healthz) echo ok;; */v1/stream) [ -n "$FAKE_STREAM_FAIL" ] && exit 22; [ -n "$out" ] && echo PCM > "$out"; [ -n "$hdr" ] && printf "HTTP/1.1 200 OK\\r\\nX-Sample-Rate: 24000\\r\\n" > "$hdr";; *) [ -n "$out" ] && echo RIFF > "$out"; [ -n "$hdr" ] && printf "HTTP/1.1 200 OK\\r\\nX-Audio-Seconds: 2.000\\r\\n" > "$hdr";; esac\n'
    ),
}


def fake_env(tmp_path):
    fb = tmp_path / "fakebin"
    fb.mkdir(exist_ok=True)
    for name, body in FAKES.items():
        p = fb / name
        p.write_text(body)
        p.chmod(0o755)
    (tmp_path / "fake.log").touch()
    return {
        "ASK_VOICE_ROOT": str(tmp_path / "root"),
        "ASK_VOICE_UNIT_DIR": str(tmp_path / "units"),
        "FAKE_LOG": str(tmp_path / "fake.log"),
        "TMPDIR": str(tmp_path),
        "HOME": str(tmp_path),
        "PATH": f"{fb}:/usr/bin:/bin",
    }


def run_tty(argv, answers, env):
    pid, fd = pty.fork()
    if pid == 0:
        try:
            os.execvpe(argv[0], argv, env)
        finally:
            os._exit(127)
    buf = b""

    def read_some():
        r, _, _ = select.select([fd], [], [], 30)
        if not r:
            os.kill(pid, 9)
            os.close(fd)
            os.waitpid(pid, 0)
            pytest.fail("run_tty: timed out waiting for output; child killed")
        try:
            return os.read(fd, 4096)
        except OSError:
            return b""

    for a in answers:
        while PROMPT not in buf:
            d = read_some()
            if not d:
                break
            buf += d
        if PROMPT not in buf:
            break
        buf = buf.replace(PROMPT, b"PROMPT_SEEN: ", 1)
        os.write(fd, a.encode() + b"\n")
    while True:
        d = read_some()
        if not d:
            break
        buf += d
    _, status = os.waitpid(pid, 0)
    os.close(fd)
    out = buf.decode(errors="replace").replace("PROMPT_SEEN: ", "Type yes to continue: ")
    return os.waitstatus_to_exitcode(status), out


def ARGS(tmp_path, overrides=None, placeholder=False):
    lock = b"# PLACEHOLDER: not yet frozen\n" if placeholder else b"flask==3.1.0\n"
    files = {
        "ask-voice/voice_service/app.py": b"# stub\n",
        "ask-voice/requirements.lock.txt": lock,
        "ask-voice/requirements-svc.txt": b"gunicorn\n",
        "ask-voice/deploy/ask-voice.service.template": (ROOT / "deploy" / "ask-voice.service.template").read_bytes(),
    }
    archive = tmp_path / f"ask-voice-{SHA}.tar"
    with tarfile.open(archive, "w") as t:
        for name, data in files.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            t.addfile(ti, io.BytesIO(data))
    digest = subprocess.run(["shasum", "-a", "256", archive.name], cwd=tmp_path, capture_output=True, text=True, check=True).stdout
    (tmp_path / f"{archive.name}.sha256").write_text(digest)
    vals = {"--sha": SHA, "--archive": str(archive), "--gpu": "2", "--bind": "10.0.0.5:8450", "--revision": "a" * 40}
    vals.update(overrides or {})
    return [x for k, v in vals.items() for x in (k, v)]


def test_install_refuses_without_tty(tmp_path):
    r = subprocess.run(["bash", INSTALL, *ARGS(tmp_path)], stdin=subprocess.DEVNULL, capture_output=True, text=True, env=fake_env(tmp_path))
    assert r.returncode == 2 and "run this from a terminal" in r.stderr and not (tmp_path / "root" / "releases").exists()


def test_install_aborts_unless_yes(tmp_path):
    rc, _ = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["no"], fake_env(tmp_path)); assert rc == 1 and not (tmp_path / "root" / "releases").exists()


@pytest.mark.parametrize("flag,value", [("--bind", "0.0.0.0:8450"), ("--bind", "10.0.0.5:8443"), ("--gpu", "2,3"), ("--revision", "abc"), ("--sha", "HEAD"), ("--bind", "0.00.0.0:8450"), ("--bind", "000.0.0.0:8450"), ("--bind", "0.1.2.3:8450"), ("--bind", "999.1.1.1:8450"), ("--bind", "10.0.0.256:8450")])
def test_install_validates_args(tmp_path, flag, value):
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path, overrides={flag: value})], [], fake_env(tmp_path))
    assert rc == 2 and not (tmp_path / "root" / "releases").exists()


def test_install_creates_layout_and_is_idempotent(tmp_path):
    env = fake_env(tmp_path); rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["yes", "yes"], env); assert rc == 0, out
    root = tmp_path / "root"
    assert oct((root / "secrets").stat().st_mode & 0o777) == "0o700" and oct((root / "tls" / "key.pem").stat().st_mode & 0o777) == "0o600"
    assert os.readlink(root / "current") == f"releases/{SHA}/ask-voice"
    unit = (tmp_path / "units" / "ask-voice.service").read_text()
    assert "CUDA_VISIBLE_DEVICES=2 " in unit and "VOICE_BIND=10.0.0.5:8450" in unit and f"VOICE_MODEL_REVISION={'a' * 40}" in unit
    assert "Environment=CUDA_DEVICE_ORDER=PCI_BUS_ID" in unit.splitlines()
    log1 = (tmp_path / "fake.log").read_text()
    assert "daemon-reload" in log1 and not re.search(r"\b(enable|start|stop|restart)\b", log1)
    rc, out2 = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["yes"], env)
    assert rc == 0 and "ok:" not in out2 and out2.count("Type yes to continue:") == 1 and (tmp_path / "fake.log").read_text() == log1


def test_install_prints_gpu_state_and_refuses_busy_gpu(tmp_path):
    env = fake_env(tmp_path)
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["no"], env)
    assert "Fake GPU" in out and "gpu state" in out
    env["FAKE_GPU_USED"] = "5000"
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], [], env)
    assert rc == 2 and "in use" in out and not (tmp_path / "root" / "releases").exists()
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path), "--force-busy-gpu"], ["yes", "yes"], env)
    assert rc == 0, out


@pytest.mark.parametrize("out,rc", [("", "0"), ("", "1"), ("2, Fake GPU, [N/A], 15360 MiB", "0"), ("2, Fake GPU, 100 MiB, 15360 MiB\n3, Other, 9000 MiB, 15360 MiB", "0"),
    ("WARN 0000:00:1E.0 99999999999999999999\nWARN 0000:00:1F.0 88888888888888888888\nWARN 0000:00:20.0 77777777777777777777\n2, Fake GPU, 100 MiB, 15360 MiB", "0"),
    ("2, Fake GPU, 99999999999999999999 MiB, 15360 MiB", "0")])
def test_install_gpu_guard_fails_closed(tmp_path, out, rc):
    env = fake_env(tmp_path); env["FAKE_GPU_OUT"] = out; env["FAKE_GPU_RC"] = rc
    r, o = run_tty(["bash", INSTALL, *ARGS(tmp_path)], [], env)
    assert r == 2 and not (tmp_path / "root" / "releases").exists()
    assert ("cannot query GPU" if rc == "1" else "unexpected nvidia-smi output") in o


def test_install_gpu_guard_refuses_missing_nvidia_smi(tmp_path):
    env = fake_env(tmp_path); (tmp_path / "fakebin" / "nvidia-smi").unlink()
    r, o = run_tty(["bash", INSTALL, *ARGS(tmp_path)], [], env)
    assert r == 2 and not (tmp_path / "root" / "releases").exists() and "cannot query GPU" in o


def test_install_accepts_private_bind(tmp_path):
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path, overrides={"--bind": "172.31.5.10:8450"})], ["yes", "yes"], fake_env(tmp_path))
    assert rc == 0 and "gpu processes" in out, out


def test_install_refuses_half_tls_pair(tmp_path):
    root = tmp_path / "root"; (root / "tls").mkdir(parents=True); (root / "tls" / "cert.pem").write_text("CERT-SENTINEL")
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], [], fake_env(tmp_path))
    assert rc == 2 and not (root / "releases").exists() and not (root / "tls" / "key.pem").exists() and (root / "tls" / "cert.pem").read_text() == "CERT-SENTINEL"


def test_install_decline_unit_leaves_no_unit(tmp_path):
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["yes", "no"], fake_env(tmp_path))
    assert rc == 1 and "unit not installed; current now points to releases/" in out
    assert not (tmp_path / "units" / "ask-voice.service").exists() and "systemctl" not in (tmp_path / "fake.log").read_text()


def test_install_refuses_root(tmp_path):
    env = fake_env(tmp_path); env["FAKE_UID"] = "0"
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], [], env)
    assert rc == 2 and "not root" in out and not (tmp_path / "root" / "releases").exists()


def test_install_refuses_non_ec2_user(tmp_path):
    env = fake_env(tmp_path); env["FAKE_USER"] = "alice"
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], [], env)
    assert rc == 2 and "ec2-user" in out and not (tmp_path / "root" / "releases").exists()


def test_install_never_overwrites_secrets(tmp_path):
    root = tmp_path / "root"
    for p, v in [("tls/key.pem", "KEY-SENTINEL"), ("tls/cert.pem", "CERT-SENTINEL"), ("secrets/voice.key", "VOICEKEY-SENTINEL"), ("voices/reuben/ref.wav", "REF-SENTINEL")]:
        (root / p).parent.mkdir(parents=True, exist_ok=True); (root / p).write_text(v)
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["yes", "yes"], fake_env(tmp_path)); assert rc == 0
    assert [(root / p).read_text() for p in ("tls/key.pem", "tls/cert.pem", "secrets/voice.key", "voices/reuben/ref.wav")] == ["KEY-SENTINEL", "CERT-SENTINEL", "VOICEKEY-SENTINEL", "REF-SENTINEL"]
    assert "SENTINEL" not in out


def test_install_refuses_placeholder_lock(tmp_path):
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path, placeholder=True)], ["yes"], fake_env(tmp_path)); assert rc == 3


def test_unit_template_exact_values():
    t = (ROOT / "deploy" / "ask-voice.service.template").read_text()
    for line in ["User=ec2-user", "Restart=on-failure", "RestartSec=5", "WorkingDirectory=/mnt/qwen/tts/current"]: assert line in t.splitlines()
    assert "--workers 1 --threads 2 --timeout 60" in t and "HF_HUB_OFFLINE=1" in t and "CUDA_VISIBLE_DEVICES=@GPU@" in t
    assert "Environment=CUDA_DEVICE_ORDER=PCI_BUS_ID" in t.splitlines()


def test_readme_states_required_warnings():
    t = (ROOT / "README.md").read_text()
    assert "sudo systemctl restart ask-voice" in t and "503" in t and "Jira" in t and "git" in t
    assert "Nothing here may hold the voice reference, its transcript, keys or certificates; `.gitignore` and `tests/test_hygiene.py` enforce this." in t


def test_smoke_keeps_key_out_of_argv(tmp_path):
    env = fake_env(tmp_path); (tmp_path / "root" / "secrets").mkdir(parents=True); (tmp_path / "root" / "secrets" / "voice.key").write_text("VOICEKEY-SENTINEL")
    rc, out = run_tty(["bash", SMOKE, "--bind", "10.0.0.5:8450"], ["yes"], env)
    assert rc == 0, out
    wavs = list(tmp_path.glob("ask-voice-smoke-*.wav"))
    assert len(wavs) == 1 and oct(wavs[0].stat().st_mode & 0o777) == "0o600"
    assert "VOICEKEY-SENTINEL" not in (tmp_path / "fake.log").read_text() + out and not list((tmp_path).glob("**/ask-voice-hdr*"))
    log = (tmp_path / "fake.log").read_text()
    assert "/v1/stream" in log and "-N" in log.split() and not list(tmp_path.glob("ask-voice-smoke-*.pcmf")) and "X-Sample-Rate: 24000" in out
    assert "stream: first byte %{time_starttransfer}" in Path(SMOKE).read_text() and "Check: first byte should be at least 2 s before total" in out
    assert subprocess.run(["bash", SMOKE, "--bind", "10.0.0.5:8450"], stdin=subprocess.DEVNULL, env=env).returncode == 2


def test_smoke_stream_failure_still_prints_wav_cleanup(tmp_path):
    env = fake_env(tmp_path); env["FAKE_STREAM_FAIL"] = "1"
    (tmp_path / "root" / "secrets").mkdir(parents=True); (tmp_path / "root" / "secrets" / "voice.key").write_text("VOICEKEY-SENTINEL")
    rc, out = run_tty(["bash", SMOKE, "--bind", "10.0.0.5:8450"], ["yes"], env)
    assert rc != 0 and "stream: FAILED" in out and "Listen, then delete it: rm " in out and not list(tmp_path.glob("ask-voice-smoke-*.pcmf"))
