"""Tests for ops-training-repo/.github/scripts/training/training_apps.py."""

import json
import os
import shutil
import subprocess

import pytest
import yaml

from architect.tests.ops_training_helpers import (
    APP, DIGEST, IMAGE, SHA40, app_yaml_text, commit_all, expected_application,
    git, init_repo, make_app, run_tool,
)

BAD_PATH = "changed path is not inside a valid apps/app-xxxxxx/ folder"
OWNER_INVALID = ("OWNER file is missing or invalid: it must hold the owner's "
                 "GitHub username on one line")


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _validate(tmp_path, name=APP, *extra):
    return run_tool("validate", f"apps/{name}", *extra, cwd=tmp_path)


# ---- changed ----
def test_changed_lists_sorted_unique(tmp_path):
    repo = init_repo(tmp_path)
    base = git(repo, "rev-parse", "HEAD").strip()
    _write(repo / "apps/app-bbbbbb/x", "x\n")
    _write(repo / "apps/app-aaaaaa/y", "y\n")
    _write(repo / "apps/app-aaaaaa/z", "z\n")
    head = commit_all(repo, "change")
    r = run_tool("changed", "--range", f"{base}..{head}", cwd=repo)
    assert r.returncode == 0 and r.stdout == '["app-aaaaaa","app-bbbbbb"]\n'


def test_changed_rejects_root_and_bad_names(tmp_path):
    repo = init_repo(tmp_path)
    base = git(repo, "rev-parse", "HEAD").strip()
    _write(repo / "apps/README.md", "r\n")
    _write(repo / "apps/My-App/x", "x\n")
    head = commit_all(repo, "change")
    r = run_tool("changed", "--range", f"{base}..{head}", cwd=repo)
    assert r.returncode == 1 and r.stdout == ""
    assert f"ERROR: apps/README.md: {BAD_PATH}" in r.stderr
    assert f"ERROR: apps/My-App/x: {BAD_PATH}" in r.stderr


def test_changed_deleted_folder_notice(tmp_path):
    repo = init_repo(tmp_path)
    _write(repo / "apps/app-cccccc/x", "x\n")
    _write(repo / "apps/app-aaaaaa/y", "y\n")
    base = commit_all(repo, "add")
    shutil.rmtree(repo / "apps/app-cccccc")
    _write(repo / "apps/app-aaaaaa/y", "y2\n")
    head = commit_all(repo, "change")
    r = run_tool("changed", "--range", f"{base}..{head}", cwd=repo)
    assert r.returncode == 0 and r.stdout == '["app-aaaaaa"]\n'
    assert "NOTICE: apps/app-cccccc was deleted; its Application is not removed automatically." in r.stderr


def test_changed_rename_across_folders_yields_both(tmp_path):
    repo = init_repo(tmp_path)
    _write(repo / "apps/app-aaaaaa/src/a.js", "a\n")
    _write(repo / "apps/app-aaaaaa/src/keep.js", "k\n")
    _write(repo / "apps/app-bbbbbb/src/keep.js", "k\n")
    base = commit_all(repo, "add")
    git(repo, "mv", "apps/app-aaaaaa/src/a.js", "apps/app-bbbbbb/src/a.js")
    head = commit_all(repo, "rename")
    r = run_tool("changed", "--range", f"{base}..{head}", cwd=repo)
    assert r.stdout == '["app-aaaaaa","app-bbbbbb"]\n'


def test_changed_ignores_paths_outside_apps(tmp_path):
    repo = init_repo(tmp_path)
    base = git(repo, "rev-parse", "HEAD").strip()
    _write(repo / "README.md", "changed\n")
    head = commit_all(repo, "change")
    r = run_tool("changed", "--range", f"{base}..{head}", cwd=repo)
    assert r.returncode == 0 and r.stdout == "[]\n"


def test_changed_range_must_be_two_shas(tmp_path):
    repo = init_repo(tmp_path)
    _write(repo / "README.md", "changed\n")
    commit_all(repo, "change")
    r = run_tool("changed", "--range", "HEAD~1..HEAD", cwd=repo)
    assert r.returncode == 1 and "ERROR: --range must be two 40-character commit SHAs joined by .." in r.stderr


# ---- validate ----
def test_validate_ok_prints_owner(tmp_path):
    make_app(tmp_path / "apps")
    r = _validate(tmp_path)
    assert (r.returncode, r.stdout, r.stderr) == (0, "OK apps/app-3f9a1c owner=octo-cat\n", "")


def test_validate_ok_without_secret(tmp_path):
    make_app(tmp_path / "apps", secret=False)
    r = _validate(tmp_path)
    assert r.returncode == 0


@pytest.mark.parametrize("name", ["app-3F9A1C", "app-3f9a1", "myapp-3f9a1c", "app-3f9a1c0"])
def test_validate_bad_folder_name(tmp_path, name):
    make_app(tmp_path / "apps", name=name, yaml_text=app_yaml_text(name=name))
    r = _validate(tmp_path, name)
    assert r.returncode == 1
    assert f"ERROR: apps/{name}: folder name must look like app-xxxxxx (6 lowercase hex digits)" in r.stderr


def test_validate_reports_every_failure(tmp_path):
    folder = make_app(tmp_path / "apps")
    (folder / ".env").write_text("A=b\n")
    (folder / "Dockerfile").unlink()
    (folder / "OWNER").write_text("a--b\n")
    r = _validate(tmp_path)
    lines = r.stderr.splitlines()
    assert len(lines) == 3 and all(l.startswith("ERROR: apps/app-3f9a1c: ") for l in lines)


def test_validate_symlinks_rejected_and_not_followed(tmp_path):
    (tmp_path / "outside.txt").write_text("octo-cat\n")
    folder = make_app(tmp_path / "apps")
    (folder / "OWNER").unlink()
    os.symlink("../../outside.txt", folder / "OWNER")
    os.symlink("/etc", folder / "src" / "link")
    r = _validate(tmp_path)
    assert r.returncode == 1 and sorted(r.stderr.splitlines()) == [
        "ERROR: apps/app-3f9a1c: symlinks are not allowed: OWNER",
        "ERROR: apps/app-3f9a1c: symlinks are not allowed: src/link"]


def test_validate_oversize_rejected_before_parsing(tmp_path):
    folder = make_app(tmp_path / "apps")
    (folder / "Dockerfile").write_text("FROM node:20-alpine\n" + "#" * (5242881 - 20))
    bomb = "a: &a [x, x, x, x, x, x, x, x, x]\nb: &b [*a, *a, *a, *a, *a, *a, *a, *a, *a]\nc: [*b, *b, *b, *b, *b, *b, *b, *b, *b]\n"
    (folder / "app.yaml").write_text(bomb)
    r = _validate(tmp_path)
    assert r.returncode == 1 and r.stderr == "ERROR: apps/app-3f9a1c: folder is larger than 5 MiB\n"


def test_validate_size_cap_is_inclusive(tmp_path):
    folder = make_app(tmp_path / "apps")
    total = sum(os.lstat(os.path.join(d, f)).st_size for d, _, fs in os.walk(folder) for f in fs)
    (folder / "pad.txt").write_text(" " * (5242880 - total))
    r = _validate(tmp_path)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("rel", [".env", ".env.local", ".npmrc", ".netrc", "server.pem", "tls.key",
                                 "store.p12", "store.pfx", "id_rsa", "id_rsa.pub", "src/.env"])
def test_validate_forbidden_files(tmp_path, rel):
    folder = make_app(tmp_path / "apps")
    (folder / rel).write_text("x\n")
    r = _validate(tmp_path)
    assert f"ERROR: apps/app-3f9a1c: file is not allowed (it may hold a secret): {rel}" in r.stderr


@pytest.mark.parametrize("n,ok", [(31, True), (32, False), (63, False), (64, True), (65, False)])
def test_validate_hex_run(tmp_path, n, ok):
    folder = make_app(tmp_path / "apps")
    (folder / "src" / "config.js").write_text(f"const k = '{('ab12' * 20)[:n]}';\n")
    r = _validate(tmp_path)
    assert (r.returncode == 0) is ok
    if not ok:
        assert "file looks like it contains a credential (a long hex string): src/config.js" in r.stderr
        assert ("ab12" * 20)[:n] not in r.stderr


def test_validate_missing_dockerfile(tmp_path):
    folder = make_app(tmp_path / "apps")
    (folder / "Dockerfile").unlink()
    r = _validate(tmp_path)
    assert "ERROR: apps/app-3f9a1c: Dockerfile is missing" in r.stderr


@pytest.mark.parametrize("content,owner", [(b"octo-cat\n", "octo-cat"), (b"Octo-Cat\n", "octo-cat"),
    (b"octo-cat", "octo-cat"), (b"octo-cat\r\n", "octo-cat"), (b"  octo-cat \n", "octo-cat"), (b"x" * 39 + b"\n", "x" * 39)])
def test_validate_owner_valid(tmp_path, content, owner):
    folder = make_app(tmp_path / "apps")
    (folder / "OWNER").write_bytes(content)
    r = _validate(tmp_path)
    assert r.stdout == f"OK apps/app-3f9a1c owner={owner}\n"


@pytest.mark.parametrize("content", [b"", b"\n", b"a--b\n", b"-a\n", b"a-\n", b"x" * 40 + b"\n",
                                     b"one\ntwo\n", b"octo cat\n", b"\xff\n", b"octo-cat\n\n"])
def test_validate_owner_invalid(tmp_path, content):
    folder = make_app(tmp_path / "apps")
    (folder / "OWNER").write_bytes(content)
    r = _validate(tmp_path)
    assert f"ERROR: apps/app-3f9a1c: {OWNER_INVALID}" in r.stderr


# YAML safety: (name, transform of canonical text, expected text). Use str.replace on the canonical text.
SHAPE = "app.yaml: only containerPort and the healthcheck path may differ from the generated file"
YAML_REJECT = [
    ("anchor", ("  replicas: 1\n", "  replicas: &r 1\n"), "app.yaml: aliases and anchors are not allowed"),
    ("alias", ("  namespace: training\n", "  namespace: &ns training\n  x: *ns\n"), "app.yaml: aliases and anchors are not allowed"),
    ("merge_inline", ("  replicas: 1\n", "  <<: {replicas: 1}\n"), "app.yaml: merge keys (<<) are not allowed"),
    ("tag", ("  replicas: 1\n", '  replicas: !!int "1"\n'), "app.yaml: explicit tags are not allowed"),
    ("dup", ("  replicas: 1\n", "  replicas: 1\n  replicas: 1\n"), "app.yaml: duplicate key in a mapping"),
    ("dup_escaped", ("  name: app-3f9a1c\n", '  name: app-3f9a1c\n  "n\\x61me": app-ffffff\n'), "app.yaml: duplicate key in a mapping"),
    ("nonscalar_key", ("kind: Application\n", "kind: Application\n? [a, b]\n: c\n"), "app.yaml: mapping keys must be single values, not lists or maps"),
    ("two_docs", (None, "\n---\nkind: Application\n"), "app.yaml: only one YAML document is allowed"),   # None = append
    ("replicas_true", ("  replicas: 1\n", "  replicas: true\n"), SHAPE),
    ("replicas_str", ("  replicas: 1\n", '  replicas: "1"\n'), SHAPE),
    ("port_float", ("containerPort: 3000\n", "containerPort: 3000.0\n"), "app.yaml: containerPort must be a whole number from 1024 to 65535"),
    ("port_low", ("containerPort: 3000\n", "containerPort: 80\n"), "app.yaml: containerPort must be a whole number from 1024 to 65535"),
    ("port_high", ("containerPort: 3000\n", "containerPort: 65536\n"), "app.yaml: containerPort must be a whole number from 1024 to 65535"),
    ("health_junk", ("path: /healthz\n", "path: PORT\n"), "app.yaml: healthcheck path must start with / and use only letters, digits and . _ ~ / -"),
    ("wrong_name", ("  name: app-3f9a1c\n", "  name: app-ffffff\n"), SHAPE),
    ("wrong_ns", ("  namespace: training\n", "  namespace: default\n"), SHAPE),
    ("wrong_host", ("host: app-3f9a1c-training", "host: evil-training"), SHAPE),
    ("real_image", ("image: IMAGE_SET_BY_WORKFLOW", "image: ghcr.io/x/y:1"), SHAPE),
    ("extra_key", ("  replicas: 1\n", "  replicas: 1\n  hostNetwork: true\n"), SHAPE),
    ("optional_false", ("optional: true", "optional: false"), SHAPE),
    ("other_env", ("- name: OPENWEATHER_API_KEY", "- name: AWS_SECRET"), SHAPE),
    ("bad_yaml", (None, "spec: [\n"), "app.yaml is not valid YAML (line"),
]


def _variant(transform):
    text = app_yaml_text()
    old, new = transform
    if old is None:
        return text + new
    assert old in text
    return text.replace(old, new)


@pytest.mark.parametrize("name,transform,text", YAML_REJECT, ids=[c[0] for c in YAML_REJECT])
def test_validate_yaml_rejected(tmp_path, name, transform, text):
    make_app(tmp_path / "apps", yaml_text=_variant(transform))
    r = _validate(tmp_path)
    assert r.returncode == 1 and f"ERROR: apps/app-3f9a1c: {text}" in r.stderr


YAML_ACCEPT = [("comment", (None, "# hostNetwork: true\n")), ("quoted_key", ("kind: Application\n", '"kind": Application\n')),
               ("escaped_value", ("kind: Application\n", 'kind: "Applic\\x61tion"\n')), ("port_8080", ("containerPort: 3000\n", "containerPort: 8080\n")),
               ("health_root", ("path: /healthz\n", "path: /\n"))]


@pytest.mark.parametrize("name,transform", YAML_ACCEPT, ids=[c[0] for c in YAML_ACCEPT])
def test_validate_yaml_accepted(tmp_path, name, transform):
    make_app(tmp_path / "apps", yaml_text=_variant(transform))
    r = _validate(tmp_path)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("content,text", [(None, "app.yaml is missing"), ("", SHAPE)])
def test_validate_missing_and_empty_app_yaml(tmp_path, content, text):
    folder = make_app(tmp_path / "apps")
    if content is None:
        (folder / "app.yaml").unlink()
    else:
        (folder / "app.yaml").write_text(content)
    r = _validate(tmp_path)
    assert r.returncode == 1 and f"ERROR: apps/app-3f9a1c: {text}" in r.stderr


# owner / author rules (git repos built with init_repo + commit_all; BASE = SHA before the change)
def test_validate_new_folder_author_must_equal_owner(tmp_path):
    repo = init_repo(tmp_path)
    base = git(repo, "rev-parse", "HEAD").strip()
    make_app(repo / "apps")
    commit_all(repo, "add app")
    r = _validate(repo, APP, "--base-ref", base, "--pr-author", "mallory")
    assert "ERROR: apps/app-3f9a1c: The PR author must be the GitHub user named in OWNER." in r.stderr


def test_validate_new_folder_author_case_insensitive(tmp_path):
    repo = init_repo(tmp_path)
    base = git(repo, "rev-parse", "HEAD").strip()
    make_app(repo / "apps")
    commit_all(repo, "add app")
    r = _validate(repo, APP, "--base-ref", base, "--pr-author", "Octo-Cat")
    assert r.returncode == 0, r.stderr


def test_validate_existing_folder_non_owner(tmp_path):
    repo = init_repo(tmp_path)
    folder = make_app(repo / "apps")
    base = commit_all(repo, "add app")
    (folder / "src" / "app-server.js").write_text("app.get('/healthz', h);\napp.listen(3000);\n// edit\n")
    commit_all(repo, "edit")
    r = _validate(repo, APP, "--base-ref", base, "--pr-author", "mallory")
    assert ("ERROR: apps/app-3f9a1c: Only the owner (octo-cat) can change this app; "
            "an instructor can merge it instead.") in r.stderr


def test_validate_owner_change_rejected(tmp_path):
    repo = init_repo(tmp_path)
    folder = make_app(repo / "apps")
    base = commit_all(repo, "add app")
    (folder / "OWNER").write_text("mallory\n")
    commit_all(repo, "take over")
    r = _validate(repo, APP, "--base-ref", base)
    assert "ERROR: apps/app-3f9a1c: OWNER cannot change in a PR; ask an instructor." in r.stderr


def test_validate_owner_case_change_allowed(tmp_path):
    repo = init_repo(tmp_path)
    folder = make_app(repo / "apps")
    base = commit_all(repo, "add app")
    (folder / "OWNER").write_text("OCTO-CAT\n")
    commit_all(repo, "case")
    r = _validate(repo, APP, "--base-ref", base, "--pr-author", "octo-cat")
    assert r.stdout == "OK apps/app-3f9a1c owner=octo-cat\n"


def test_validate_base_ref_unknown_commit(tmp_path):
    repo = init_repo(tmp_path)
    make_app(repo / "apps")
    commit_all(repo, "add app")
    r = _validate(repo, APP, "--base-ref", "f" * 40)
    assert "ERROR: apps/app-3f9a1c: base commit is not available; cannot check OWNER" in r.stderr


def test_validate_base_ref_must_be_sha(tmp_path):
    repo = init_repo(tmp_path)
    make_app(repo / "apps")
    commit_all(repo, "add app")
    r = _validate(repo, APP, "--base-ref", "HEAD")
    assert "ERROR: apps/app-3f9a1c: --base-ref must be a 40-character commit SHA" in r.stderr


# ---- field ----
@pytest.mark.parametrize("name,secret,out", [("port", True, "3000\n"), ("healthcheck_path", True, "/healthz\n"),
    ("needs_secret", True, "yes\n"), ("needs_secret", False, "no\n"), ("owner", True, "octo-cat\n")])
def test_field_values(tmp_path, name, secret, out):
    make_app(tmp_path / "apps", secret=secret)
    r = run_tool("field", f"apps/{APP}", name, cwd=tmp_path)
    assert (r.returncode, r.stdout) == (0, out)


def test_field_fails_on_invalid_folder(tmp_path):
    folder = make_app(tmp_path / "apps")
    (folder / "Dockerfile").unlink()
    r = run_tool("field", f"apps/{APP}", "port", cwd=tmp_path)
    assert r.returncode == 1 and r.stdout == ""


# ---- manifest ----
def test_manifest_equals_application_from_constants(tmp_path):
    make_app(tmp_path / "apps")
    r = run_tool("manifest", f"apps/{APP}", "--image", IMAGE, cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == expected_application(APP, 3000, "/healthz", True, IMAGE)


def test_manifest_without_secret_has_no_env(tmp_path):
    make_app(tmp_path / "apps", secret=False)
    r = run_tool("manifest", f"apps/{APP}", "--image", IMAGE, cwd=tmp_path)
    assert json.loads(r.stdout) == expected_application(APP, 3000, "/healthz", False, IMAGE)
    assert "env" not in json.loads(r.stdout)["spec"]


def test_manifest_ignores_extra_bytes(tmp_path):
    canonical = tmp_path / "one"
    variant = tmp_path / "two"
    make_app(canonical / "apps")
    text = app_yaml_text()
    make_app(variant / "apps", yaml_text=text.replace("kind: Application\n", '"kind": Application\n') + "# MARKER_FROM_LEARNER\n")
    r_canonical = run_tool("manifest", f"apps/{APP}", "--image", IMAGE, cwd=canonical)
    r_variant = run_tool("manifest", f"apps/{APP}", "--image", IMAGE, cwd=variant)
    assert r_canonical.returncode == 0 and r_variant.returncode == 0
    assert r_variant.stdout == r_canonical.stdout and "MARKER_FROM_LEARNER" not in r_variant.stdout


@pytest.mark.parametrize("image", [IMAGE.replace(SHA40, "a" * 39), IMAGE.replace(APP, "app-ffffff"),
    IMAGE.split("@")[0], IMAGE.replace("ghcr.io/fubotv", "ghcr.io/evil"), IMAGE.upper(), IMAGE + "\n"])
def test_manifest_rejects_bad_image(tmp_path, image):
    make_app(tmp_path / "apps")
    r = run_tool("manifest", f"apps/{APP}", "--image", image, cwd=tmp_path)
    assert r.returncode == 1 and r.stdout == ""


# ---- parity ----
CRD = """apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
metadata:
  name: applications.app.smo.tools.fubotv.net
spec:
  group: app.smo.tools.fubotv.net
  scope: Namespaced
  names:
    plural: applications
    singular: application
    kind: Application
  versions:
    - name: v1alpha1
      served: true
      storage: true
      schema:
        openAPIV3Schema:
          type: object
          x-kubernetes-preserve-unknown-fields: true
"""


@pytest.mark.skipif(shutil.which("kind") is None or shutil.which("kubectl") is None, reason="kind/kubectl not installed")
def test_parity_kubectl_reads_yaml_like_python(tmp_path_factory):
    work = tmp_path_factory.mktemp("parity")
    kc = str(work / "kc")
    texts = [app_yaml_text(secret=True), app_yaml_text(secret=False)] + [_variant(t) for _, t in YAML_ACCEPT]
    subprocess.run(["kind", "create", "cluster", "--name", "ops-training-parity", "--wait", "120s",
                    "--kubeconfig", kc], check=True, timeout=600)
    try:
        crd = work / "crd.yaml"
        crd.write_text(CRD)
        subprocess.run(["kubectl", "--kubeconfig", kc, "apply", "-f", str(crd)], check=True, timeout=120)
        subprocess.run(["kubectl", "--kubeconfig", kc, "wait", "--for=condition=Established",
                        "crd/applications.app.smo.tools.fubotv.net", "--timeout=60s"], check=True, timeout=120)
        for i, text in enumerate(texts):
            f = work / f"app-{i}.yaml"
            f.write_text(text)
            out = subprocess.run(["kubectl", "--kubeconfig", kc, "apply", "--dry-run=client", "-o", "json",
                                  "-f", str(f)], check=True, capture_output=True, text=True, timeout=120).stdout
            kubectl_view = json.loads(out)
            ann = kubectl_view["metadata"].get("annotations", {})
            ann.pop("kubectl.kubernetes.io/last-applied-configuration", None)
            if ann:
                kubectl_view["metadata"]["annotations"] = ann
            else:
                kubectl_view["metadata"].pop("annotations", None)
            assert kubectl_view == yaml.safe_load(text)
    finally:
        subprocess.run(["kind", "delete", "cluster", "--name", "ops-training-parity"], timeout=300)


# ---- fix round 1 ----
def test_validate_symlinked_app_folder_rejected(tmp_path):
    make_app(tmp_path / "real", name="app-aaaaaa")
    (tmp_path / "apps").mkdir()
    os.symlink("../real/app-aaaaaa", tmp_path / "apps" / APP)
    r = _validate(tmp_path)
    assert r.returncode == 1
    assert r.stderr == "ERROR: apps/app-3f9a1c: symlinks are not allowed: .\n"


def test_validate_symlinked_parent_rejected(tmp_path):
    make_app(tmp_path / "elsewhere")
    os.symlink("elsewhere", tmp_path / "apps")
    r = _validate(tmp_path)
    assert r.returncode == 1
    assert r.stderr == "ERROR: apps/app-3f9a1c: symlinks are not allowed: apps\n"


def test_validate_deeply_nested_yaml_no_traceback(tmp_path):
    make_app(tmp_path / "apps", yaml_text=app_yaml_text() + "x: " + "[" * 3000 + "]" * 3000 + "\n")
    r = _validate(tmp_path)
    assert r.returncode == 1
    assert "ERROR: apps/app-3f9a1c: " in r.stderr and "Traceback" not in r.stderr
