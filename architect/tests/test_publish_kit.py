"""Publish kit: apps/<app>/ publish zip, input normalizers, app.yaml rendering."""
import inspect
import io
import os
import zipfile

import pytest
import yaml

from architect import deploy_kit, publish_kit
from architect.tests.ops_training_helpers import TEMPLATE, git, init_repo, run_tool
from architect.deployer import render_yaml

# ---- publish_kit ----

RUN = "abc123def456"
APP = "app-abc123"
P = "apps/app-abc123/"
LOGIN_MSG = "Enter your GitHub username (letters, numbers and single hyphens, up to 39 characters)"
EMAIL_MSG = "Enter your fubo email address (ending in @fubo.tv or @fubotv.net)"


@pytest.fixture
def pub_dir(tmp_path):
    d = tmp_path / "ws"
    (d / "src" / "__pycache__").mkdir(parents=True)
    (d / "Dockerfile").write_text("FROM node:20-alpine\n")
    (d / "package.json").write_text("{}\n")
    (d / ".env.example").write_text("OPENWEATHER_API_KEY=\n")
    (d / "src" / "app-server.js").write_text("app.get('/healthz', h);\napp.listen(3000);\n")
    (d / "start.sh").write_text("#!/bin/sh\n")
    os.chmod(d / "start.sh", 0o755)
    (d / ".env").write_text("OPENWEATHER_API_KEY=SENTINEL_NOT_A_REAL_KEY_000\n")
    (d / "_status.json").write_text("{}\n")
    (d / "_package.yaml").write_text("x: 1\n")
    (d / "src" / "__pycache__" / "x.pyc").write_bytes(b"\0")
    return d


def _zip(pub_dir, login="octo-cat", port=3000, hp="/healthz", secret=()):
    return publish_kit.build_publish_zip(RUN, str(pub_dir), login, port, hp, list(secret))


def test_app_name_for_run():
    assert publish_kit.app_name_for_run(RUN) == APP


@pytest.mark.parametrize("raw,out", [("octo-cat", "octo-cat"), ("Octo-Cat", "octo-cat"),
                                     ("  a1 ", "a1"), ("x" * 39, "x" * 39)])
def test_normalize_login_valid(raw, out):
    assert publish_kit.normalize_login(raw) == out


@pytest.mark.parametrize("raw", [None, 5, "", "-a", "a-", "a--b", "x" * 40, "a_b", "a.b", "é",
                                 "x" * 101, "<b>x</b>"])
def test_normalize_login_invalid(raw):
    with pytest.raises(publish_kit.InvalidLogin) as e:
        publish_kit.normalize_login(raw)
    assert str(e.value) == LOGIN_MSG


@pytest.mark.parametrize("raw,out", [("Alice@Fubo.TV", "alice@fubo.tv"),
                                     ("bob.smith+x@fubotv.net", "bob.smith+x@fubotv.net"),
                                     ("a" * 64 + "@fubo.tv", "a" * 64 + "@fubo.tv")])
def test_normalize_email_valid(raw, out):
    assert publish_kit.normalize_email(raw) == out


@pytest.mark.parametrize("raw", [None, "", "a@gmail.com", "a@fubo.tv.evil.com", "a@sub.fubo.tv",
                                 ".a@fubo.tv", "a.@fubo.tv", "a" * 65 + "@fubo.tv",
                                 "x" * 93 + "@fubo.tv", "a b@fubo.tv"])
def test_normalize_email_invalid(raw):
    with pytest.raises(publish_kit.InvalidEmail) as e:
        publish_kit.normalize_email(raw)
    assert str(e.value) == EMAIL_MSG


def test_render_app_yaml_matches_deploy_template():
    assert publish_kit.render_app_yaml(APP, 3000, "/healthz", ["OPENWEATHER_API_KEY"]) == render_yaml(
        TEMPLATE, name=APP, namespace="training", image="IMAGE_SET_BY_WORKFLOW", port=3000,
        host=f"{APP}-training.tools.fubotv.net", healthcheck_path="/healthz",
        secret_env=["OPENWEATHER_API_KEY"])


def test_render_app_yaml_dedupes_secret():
    doc = yaml.safe_load(publish_kit.render_app_yaml(APP, 3000, "/", ["OPENWEATHER_API_KEY"] * 2))
    assert len(doc["spec"]["env"]) == 1


@pytest.mark.parametrize("port", [0, 80, 1023, 65536])
def test_render_rejects_port(port):
    with pytest.raises(publish_kit.PublishError) as e:
        publish_kit.render_app_yaml(APP, port, "/", [])
    assert str(e.value) == f"Cannot publish: the app's port {port} is outside 1024-65535."


@pytest.mark.parametrize("hp", ["PORT", "", "/a b", "/" + "a" * 256, "/x?y"])
def test_render_rejects_health(hp):
    with pytest.raises(publish_kit.PublishError) as e:
        publish_kit.render_app_yaml(APP, 3000, hp, [])
    assert str(e.value) == "Cannot publish: could not find a usable health check route."


def test_render_rejects_secret():
    with pytest.raises(publish_kit.PublishError) as e:
        publish_kit.render_app_yaml(APP, 3000, "/", ["MY_SERVICE_KEY"])
    assert str(e.value) == ("This app needs the secret MY_SERVICE_KEY, but the training repo only "
                            "provides OPENWEATHER_API_KEY. Ask an instructor.")


def test_zip_layout_and_exclusions(pub_dir):
    names = zipfile.ZipFile(io.BytesIO(_zip(pub_dir))).namelist()
    assert sorted(names) == sorted(P + n for n in [".env.example", "Dockerfile", "package.json",
                                                   "src/app-server.js", "start.sh", "app.yaml",
                                                   "OWNER"])
    assert names[-2:] == [P + "app.yaml", P + "OWNER"]


def test_zip_modes(pub_dir):
    z = zipfile.ZipFile(io.BytesIO(_zip(pub_dir)))
    for i in z.infolist():
        expected = 0o755 if i.filename == P + "start.sh" else 0o644
        assert (i.external_attr >> 16) & 0o777 == expected, i.filename


def test_zip_owner_is_lowercased_login(pub_dir):
    z = zipfile.ZipFile(io.BytesIO(_zip(pub_dir, login="Octo-Cat")))
    assert z.read(P + "OWNER") == b"octo-cat\n"


def test_zip_has_no_email_parameter():
    assert not any("mail" in p for p in inspect.signature(publish_kit.build_publish_zip).parameters)


@pytest.mark.parametrize("name", ["OWNER", "app.yaml"])
def test_zip_rejects_top_level_owner_or_app_yaml(pub_dir, name):
    (pub_dir / name).write_text("x\n")
    with pytest.raises(publish_kit.PublishError) as e:
        _zip(pub_dir)
    assert name in str(e.value)
    (pub_dir / name).unlink()
    (pub_dir / "src" / name).write_text("x\n")
    assert P + "src/" + name in zipfile.ZipFile(io.BytesIO(_zip(pub_dir))).namelist()


def test_zip_size_counts_generated_files(pub_dir):
    used = sum(os.path.getsize(f) for f, _ in deploy_kit.workspace_entries(str(pub_dir)))
    (pub_dir / "pad.txt").write_text("z" * (deploy_kit.MAX_WORKSPACE_BYTES - 10 - used))
    assert sum(os.path.getsize(f) for f, _ in deploy_kit.workspace_entries(str(pub_dir))) \
        == deploy_kit.MAX_WORKSPACE_BYTES - 10
    with pytest.raises(publish_kit.PublishTooLarge):
        _zip(pub_dir)


def test_zip_credential_scan_does_not_echo(pub_dir):
    (pub_dir / "src" / "config.js").write_text("k = '" + "ab12" * 8 + "'\n")
    with pytest.raises(publish_kit.PublishError) as e:
        _zip(pub_dir)
    assert "src/config.js" in str(e.value)
    assert "ab12" * 8 not in str(e.value)


def test_zip_skips_workspace_symlinks(pub_dir):
    os.symlink("/etc/passwd", pub_dir / "src" / "evil")
    names = zipfile.ZipFile(io.BytesIO(_zip(pub_dir))).namelist()
    assert P + "src/evil" not in names


@pytest.mark.parametrize("secret", [[], ["OPENWEATHER_API_KEY"]], ids=["no-secret", "secret"])
def test_publish_zip_passes_validator(tmp_path, pub_dir, secret):
    (tmp_path / "repo").mkdir()
    repo = init_repo(tmp_path / "repo")
    base = git(repo, "rev-parse", "HEAD").strip()
    zipfile.ZipFile(io.BytesIO(_zip(pub_dir, secret=secret))).extractall(repo)
    r = run_tool("validate", "apps/app-abc123", "--base-ref", base, "--pr-author", "octo-cat",
                 cwd=repo)
    assert (r.returncode, r.stdout) == (0, "OK apps/app-abc123 owner=octo-cat\n")
    assert run_tool("field", "apps/app-abc123", "needs_secret", cwd=repo).stdout == (
        "yes\n" if secret else "no\n")


@pytest.mark.parametrize("run_id", ["../../etc/xx", "ABC123DEF456", "abc123def456\n", 123,
                                    "abc123def4567", "", None])
def test_zip_rejects_bad_run_id(pub_dir, run_id):
    with pytest.raises(publish_kit.PublishError) as e:
        publish_kit.build_publish_zip(run_id, str(pub_dir), "octo-cat", 3000, "/healthz", [])
    assert str(e.value) == "Cannot publish: invalid run id."
