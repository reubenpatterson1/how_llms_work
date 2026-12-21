import io, os, pty, re, select, subprocess, tarfile
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALL = str(ROOT / "deploy" / "install.sh")
SMOKE = str(ROOT / "deploy" / "smoke.sh")
SHA = "1234abc"
PROMPT = b"Type yes to continue: "
IP = ".".join(["10", "0", "0", "5"])
IP2 = ".".join(["10", "0", "0", "6"])
BAD256 = ".".join(["10", "0", "0", "256"])
BIND = f"{IP}:8460"
PCM = f"https://{IP2}:8443/video-pcm"
PINS = ["torch==2.7.1", "flash_attn==2.8.0.post2", "numpy==1.26.4", "mediapipe==0.10.15", "opencv-python==4.11.0.86", "xfuser==0.4.5"]
FREEZE = "torch==2.7.1+cu128\nflash_attn==2.8.0.post2\nnumpy==1.26.4\nmediapipe==0.10.15\nopencv-python==4.11.0.86\nxfuser==0.4.5\nflask==3.1.0\n"

FAKES = {
    "conda": (
        '#!/bin/sh\necho "conda $*" >> "$FAKE_LOG"\n'
        'while [ $# -gt 0 ]; do case "$1" in -p) p="$2";; esac; shift; done\n'
        'mkdir -p "$p/bin"\n'
        'printf \'#!/bin/sh\\n\' > "$p/bin/python"\n'
        'printf \'#!/bin/sh\\necho "pip $*" >> "$FAKE_LOG"\\n[ "$1" = freeze ] && printf "%%s" "$FAKE_FREEZE"\\nexit 0\\n\' > "$p/bin/pip"\n'
        'chmod +x "$p/bin/python" "$p/bin/pip"\n'
    ),
    "sudo": '#!/bin/sh\ncase "$*" in *"-m 644"*) [ -n "$FAKE_SUDO_FAIL" ] && exit 1;; esac\nexec "$@"\n',
    "systemctl": '#!/bin/sh\necho "systemctl $*" >> "$FAKE_LOG"\n[ -n "$FAKE_SYSTEMCTL_FAIL" ] && exit 1\nexit 0\n',
    "openssl": '#!/bin/sh\necho "openssl $*" >> "$FAKE_LOG"\n[ "$1" = x509 ] && { [ -n "$FAKE_SAN" ] && printf "X509v3 Subject Alternative Name: \\n    IP Address:%s\\n" "$FAKE_SAN"; exit 0; }\nwhile [ $# -gt 0 ]; do case "$1" in -keyout) echo FAKE-KEY > "$2";; -out) echo FAKE-CERT > "$2";; esac; shift; done\n',
    "sha256sum": '#!/bin/sh\nexec shasum -a 256 "$@"\n',
    "nvidia-smi": '#!/bin/sh\ncase "$*" in *compute-apps*) printf "1111, 6000 MiB\\n2222, 6000 MiB\\n3333, 6000 MiB\\n"; exit 0;; esac\n[ "${FAKE_GPU_OUT+x}" ] && { printf "%s" "$FAKE_GPU_OUT"; exit 0; }\necho "0, Fake L40S, ${FAKE_GPU_USED:-100} MiB, 46068 MiB"\n',
    "id": '#!/bin/sh\ncase "$*" in *-un*) echo "${FAKE_USER:-ubuntu}"; exit 0;; esac\n[ -n "$FAKE_UID" ] && echo "$FAKE_UID" || exec /usr/bin/id "$@"\n',
    "ffprobe": '#!/bin/sh\necho h264\n',
    "curl": (
        '#!/bin/sh\necho "curl $*" >> "$FAKE_LOG"\n'
        'out=""; url=""\n'
        'while [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift;; https://*) url="$1";; esac; shift; done\n'
        'case "$url" in */healthz) echo ok;; */v1/idle*) [ -n "$out" ] && printf "MP4DATA" > "$out";; esac\n'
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
        "ASK_VIDEO_ROOT": str(tmp_path / "root"),
        "ASK_VIDEO_UNIT_DIR": str(tmp_path / "units"),
        "FAKE_LOG": str(tmp_path / "fake.log"),
        "FAKE_FREEZE": FREEZE,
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
        "ask-video/video_service/app.py": b"# stub\n",
        "ask-video/requirements.lock.txt": lock,
        "ask-video/requirements-svc.txt": b"gunicorn\n",
        "ask-video/deploy/ask-video.service.template": (ROOT / "deploy" / "ask-video.service.template").read_bytes(),
    }
    archive = tmp_path / f"ask-video-{SHA}.tar"
    with tarfile.open(archive, "w") as t:
        for name, data in files.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            t.addfile(ti, io.BytesIO(data))
    digest = subprocess.run(["shasum", "-a", "256", archive.name], cwd=tmp_path, capture_output=True, text=True, check=True).stdout
    (tmp_path / f"{archive.name}.sha256").write_text(digest)
    vals = {"--sha": SHA, "--archive": str(archive), "--bind": BIND, "--pcm-url": PCM, "--slots": "3",
            "--conda": str(tmp_path / "fakebin" / "conda"), "--src-env": str(tmp_path / "srcenv")}
    vals.update(overrides or {})
    return [x for k, v in vals.items() for x in (k, v)]


def test_install_refuses_without_tty(tmp_path):
    r = subprocess.run(["bash", INSTALL, *ARGS(tmp_path)], stdin=subprocess.DEVNULL, capture_output=True, text=True, env=fake_env(tmp_path))
    assert r.returncode == 2 and "run this from a terminal" in r.stderr and not (tmp_path / "root" / "releases").exists()


def test_install_requires_ubuntu_not_root(tmp_path):
    env = fake_env(tmp_path); env["FAKE_UID"] = "0"
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], [], env)
    assert rc == 2 and "not root" in out and not (tmp_path / "root" / "releases").exists()
    env = fake_env(tmp_path); env["FAKE_USER"] = "alice"
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], [], env)
    assert rc == 2 and "ubuntu" in out and not (tmp_path / "root" / "releases").exists()


@pytest.mark.parametrize("flag,value", [
    ("--bind", f"{IP}:8450"), ("--bind", "example.invalid:8460"), ("--bind", f"{BAD256}:8460"),
    ("--pcm-url", f"http://{IP2}:8443/video-pcm"), ("--pcm-url", f"https://{IP2}:8444/video-pcm"),
    ("--pcm-url", f"https://{BAD256}:8443/video-pcm"),
    ("--slots", "4"), ("--sha", "XYZ")])
def test_install_validates_args(tmp_path, flag, value):
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path, overrides={flag: value})], [], fake_env(tmp_path))
    assert rc == 2 and not (tmp_path / "root" / "releases").exists()


def test_install_layout_idempotent_never_overwrites_secrets(tmp_path):
    root = tmp_path / "root"
    files = ["secrets/video.key", "tls/key.pem", "tls/cert.pem", "identities/reuben/source.png"]
    for p in files:
        (root / p).parent.mkdir(parents=True, exist_ok=True); (root / p).write_text("SENTINEL-" + p)
        os.utime(root / p, (1000000000, 1000000000))
    before = {p: ((root / p).read_bytes(), (root / p).stat().st_mtime) for p in files}
    env = fake_env(tmp_path)
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["yes", "yes"], env); assert rc == 0, out
    assert "ok: " in out and "SENTINEL" not in out
    assert os.readlink(root / "current") == f"releases/{SHA}/ask-video"
    unit = (tmp_path / "units" / "ask-video.service").read_text()
    assert f"VIDEO_BIND={BIND}" in unit and f"ASK_PCM_URL={PCM}" in unit and "VIDEO_SLOTS=3" in unit and "@" not in unit
    rc, out2 = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["yes"], env)
    assert rc == 0 and "ok:" not in out2 and out2.count("Type yes to continue:") == 1, out2
    assert "unchanged:" in out2 and "Next steps (you run these)" in out2
    assert {p: ((root / p).read_bytes(), (root / p).stat().st_mtime) for p in files} == before


def test_install_fresh_tls_has_no_loopback_san(tmp_path):
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["yes", "yes"], fake_env(tmp_path)); assert rc == 0, out
    root = tmp_path / "root"
    for d in ("identities", "identities/reuben", "secrets", "tls"):
        assert oct((root / d).stat().st_mode & 0o777) == "0o700", d
    for d in ("releases", "envs"):
        assert oct((root / d).stat().st_mode & 0o777) == "0o755", d
    assert oct((root / "tls" / "key.pem").stat().st_mode & 0o777) == "0o600" and oct((root / "tls" / "cert.pem").stat().st_mode & 0o777) == "0o644"
    log = (tmp_path / "fake.log").read_text()
    assert f"subjectAltName=IP:{IP}" in log and "IP:127" not in log and "-days 825" in log


def test_install_refuses_half_tls_pair(tmp_path):
    root = tmp_path / "root"; (root / "tls").mkdir(parents=True); (root / "tls" / "cert.pem").write_text("CERT-SENTINEL")
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], [], fake_env(tmp_path))
    assert rc == 2 and not (root / "releases").exists() and not (root / "tls" / "key.pem").exists()


def test_install_clones_env_once_and_checks_pins(tmp_path):
    env = fake_env(tmp_path)
    for _ in range(2):
        rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["yes", "yes"], env); assert rc == 0, out
    log = (tmp_path / "fake.log").read_text()
    assert len(re.findall(r"^conda create -y -p \S+/envs/ask-video --clone \S+$", log, re.M)) == 1
    assert log.count("pip install -r") == 1
    env["FAKE_FREEZE"] = FREEZE.replace("xfuser==0.4.5\n", "")
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["yes"], env)
    assert rc == 3 and "missing pin xfuser==0.4.5" in out


def test_install_refuses_placeholder_lock(tmp_path):
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path, placeholder=True)], ["yes"], fake_env(tmp_path)); assert rc == 3


def test_install_gpu_guard(tmp_path):
    env = fake_env(tmp_path); env["FAKE_GPU_OUT"] = "0, Fake, 100 MiB, 46068 MiB\n1, Fake, 100 MiB, 46068 MiB\n"
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], [], env)
    assert rc == 2 and not (tmp_path / "root" / "releases").exists()
    env = fake_env(tmp_path); env["FAKE_GPU_USED"] = "30000"
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], [], env)
    assert rc == 2 and "in use" in out and not (tmp_path / "root" / "releases").exists()
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path), "--force-busy-gpu"], ["yes", "yes"], env)
    assert rc == 0, out


def test_install_never_starts_unit(tmp_path):
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["yes", "yes"], fake_env(tmp_path)); assert rc == 0, out
    assert [l for l in (tmp_path / "fake.log").read_text().splitlines() if l.startswith("systemctl")] == ["systemctl daemon-reload"]


def test_install_decline_unit_leaves_no_unit(tmp_path):
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["yes", "no"], fake_env(tmp_path))
    assert rc == 1 and not (tmp_path / "units" / "ask-video.service").exists()


EXPECTED_TEMPLATE = """[Unit]
Description=ask-video talking-head worker (Ask the instructor, Phase 3)
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=300
StartLimitBurst=5

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/mnt/video/current
Environment=CUDA_VISIBLE_DEVICES=0 HF_HUB_OFFLINE=1 VIDEO_MODEL=flashhead-lite VIDEO_SLOTS=@SLOTS@ VIDEO_BIND=@BIND@ ASK_PCM_URL=@PCM_URL@ PYTHONUNBUFFERED=1
Environment=VIDEO_KEY_FILE=/mnt/video/secrets/video.key ASK_PCM_FINGERPRINT_FILE=/mnt/video/secrets/ask-cert.sha256 IDENTITY_DIR=/mnt/video/identities FLASHHEAD_REPO=/mnt/video/models/SoulX-FlashHead
ExecStart=/mnt/video/envs/ask-video/bin/gunicorn --workers 1 --threads 12 --timeout 120 --certfile /mnt/video/tls/cert.pem --keyfile /mnt/video/tls/key.pem --bind ${VIDEO_BIND} video_service.wsgi:app
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
"""


def test_unit_template_exact_values():
    assert (ROOT / "deploy" / "ask-video.service.template").read_text() == EXPECTED_TEMPLATE


def test_unit_threads_cover_slot_holders_waiters_and_probes():
    t = (ROOT / "deploy" / "ask-video.service.template").read_text()
    threads = int(re.search(r"--threads (\d+)", t).group(1))
    max_slots = 3  # app.build accepts VIDEO_SLOTS 1..3
    # a stream thread keeps its slot through cleanup (drain 10 s + feeder join 6 s, then up to 4 s reap);
    # up to max_slots more wait in acquire; plus one health probe, one idle fetch and 4 spare
    assert threads >= 2 * max_slots + 2 + 4


def test_install_unit_install_failure_is_fatal(tmp_path):
    env = fake_env(tmp_path); env["FAKE_SUDO_FAIL"] = "1"
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["yes", "yes"], env)
    assert rc == 1 and "ok: unit installed" not in out and not (tmp_path / "units" / "ask-video.service").exists()


def test_install_daemon_reload_failure_is_fatal(tmp_path):
    env = fake_env(tmp_path); env["FAKE_SYSTEMCTL_FAIL"] = "1"
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["yes", "yes"], env)
    assert rc == 1 and "ok: unit installed" not in out


@pytest.mark.parametrize("bad", ["torch==2.7.10", "numpy==1.26.40", "flash_attn==2.8.0.post20"])
def test_install_pin_match_is_anchored(tmp_path, bad):
    name, ver = bad.split("==")
    good = {"torch": "2.7.1+cu128", "numpy": "1.26.4", "flash_attn": "2.8.0.post2"}[name]
    env = fake_env(tmp_path); env["FAKE_FREEZE"] = FREEZE.replace(f"{name}=={good}", bad)
    assert bad in env["FAKE_FREEZE"]
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["yes"], env)
    assert rc == 3 and "missing pin" in out


def test_install_refuses_current_not_a_symlink(tmp_path):
    (tmp_path / "root" / "current").mkdir(parents=True)
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["yes"], fake_env(tmp_path))
    assert rc == 2 and "current" in out and "not a symlink" in out and not (tmp_path / "units" / "ask-video.service").exists()


def test_install_archive_checksum_checks(tmp_path):
    args = ARGS(tmp_path)
    sumfile = tmp_path / f"ask-video-{SHA}.tar.sha256"
    good = sumfile.read_text()
    other = tmp_path / "other.tar"; other.write_bytes(b"other")
    other_sum = subprocess.run(["shasum", "-a", "256", "other.tar"], cwd=tmp_path, capture_output=True, text=True, check=True).stdout
    sumfile.write_text(other_sum)
    rc, out = run_tty(["bash", INSTALL, *args], [], fake_env(tmp_path)); assert rc == 2 and "checksum" in out
    sumfile.write_text("0" * 64 + f"  ask-video-{SHA}.tar\n")
    rc, out = run_tty(["bash", INSTALL, *args], [], fake_env(tmp_path)); assert rc == 2 and "checksum" in out
    sumfile.write_text(good)
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path, overrides={"--sha": "1234abd"})], [], fake_env(tmp_path))
    assert rc == 2 and "archive name" in out
    sumfile.write_text(good)
    rc, out = run_tty(["bash", INSTALL, *args], ["yes", "yes"], fake_env(tmp_path)); assert rc == 0, out


def test_install_warns_when_existing_cert_lacks_bind_ip(tmp_path):
    root = tmp_path / "root"; (root / "tls").mkdir(parents=True)
    (root / "tls" / "cert.pem").write_text("CERT-SENTINEL"); (root / "tls" / "key.pem").write_text("KEY-SENTINEL")
    env = fake_env(tmp_path); env["FAKE_SAN"] = IP2
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["yes", "yes"], env); assert rc == 0, out
    assert f"warning: existing certificate does not list {IP} (delete the pair by hand to regenerate)" in out
    assert (root / "tls" / "cert.pem").read_text() == "CERT-SENTINEL" and (root / "tls" / "key.pem").read_text() == "KEY-SENTINEL"
    env["FAKE_SAN"] = IP
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["yes"], env); assert rc == 0, out
    assert "warning: existing certificate" not in out
    env.pop("FAKE_SAN")
    rc, out = run_tty(["bash", INSTALL, *ARGS(tmp_path)], ["yes"], env); assert rc == 0 and "warning: existing certificate" not in out


def test_smoke_keeps_key_out_of_argv(tmp_path):
    env = fake_env(tmp_path); (tmp_path / "root" / "secrets").mkdir(parents=True); (tmp_path / "root" / "secrets" / "video.key").write_text("VIDEOKEY-SENTINEL")
    rc, out = run_tty(["bash", SMOKE, "--bind", BIND], ["yes"], env)
    assert rc == 0, out
    log = (tmp_path / "fake.log").read_text()
    assert "VIDEOKEY-SENTINEL" not in log + out
    assert "healthz: ok" in out and "idle: h264 7 bytes" in out and "gpu processes: 3" in out
    assert re.search(r"-H @\S+", log) and "identity=reuben" in log
    assert not list(tmp_path.glob("ask-video-*"))
    assert subprocess.run(["bash", SMOKE, "--bind", BIND], stdin=subprocess.DEVNULL, env=env).returncode == 2


def test_lock_only_pinned_lines_and_required_pins():
    lines = (ROOT / "requirements.lock.txt").read_text().splitlines()
    assert lines[0] == "# frozen from the B0 FlashHead environment (host_facts.sh, 2026-12-20)"
    body = lines[1:]
    assert body and all(re.match(r"^[A-Za-z0-9_.-]+==\S+$", l) for l in body)
    for pin in PINS:
        assert any(l == pin or l.startswith(pin + "+") for l in body), pin
    for name in ("soxr==", "librosa=="):
        assert any(l.startswith(name) for l in body), name
    assert (ROOT / "requirements-svc.txt").read_text().splitlines() == ["flask>=3.0,<4", "gunicorn>=22,<24", "requests>=2.31", "soxr>=0.3"]


def test_host_md_required_facts():
    t = (ROOT / "HOST.md").read_text()
    for s in ["FlashHead Lite", "VIDEO_SLOTS=3", "tgt_fps", "## Host", "## Model", "## B0 numbers", "## Environment", "## Layout", "## Cold start", "Not pinned by pip:"]:
        assert s in t, s
    assert "cold-start: pending" in t or re.search(COLD_START_RE, t, re.M)
    assert not re.search(r"(?<!==)\b\d{1,3}(\.\d{1,3}){3}\b", t)


COLD_START_RE = r"^cold-start: boot_to_ready_s=\d+(\.\d+)? load_warm_s=\d+(\.\d+)? console_to_running_s=\d+(\.\d+)? decision=(always-on|on-demand) \(owner, \d{4}-\d{2}-\d{2}\)$"


def test_host_md_cold_start_recorded():
    t = (ROOT / "HOST.md").read_text()
    assert "cold-start: pending" not in t
    assert re.search(COLD_START_RE, t, re.M)


def test_cold_start_regex_rejects_malformed():
    bad = "cold-start: boot_to_ready_s=535 load_warm_s=365.6 console_to_running_s=10 decision=maybe (owner, 2026-12-21)"
    assert not re.search(COLD_START_RE, bad, re.M)


def test_readme_warnings():
    t = (ROOT / "README.md").read_text()
    assert "Claude never runs install.sh" in t and "never put the photo, the idle loop or the key in git" in t
