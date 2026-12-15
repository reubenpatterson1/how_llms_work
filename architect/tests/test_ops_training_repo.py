"""Tests for ops-training-repo/.github/scripts/training/training_apps.py."""

import base64
import json
import os
import re
import shutil
import subprocess
import sys

import pytest
import yaml

from architect.tests.ops_training_helpers import (
    APP, DIGEST, IMAGE, SHA40, app_yaml_text, commit_all, expected_application,
    ROOT, SENTINEL, git, init_repo, make_app, run_tool,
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


# ---- deploy_app.sh ----
DEPLOY_SH = os.environ.get("DEPLOY_SH_UNDER_TEST") or str(
    ROOT / "ops-training-repo" / ".github" / "scripts" / "training" / "deploy_app.sh")
DNS_NOTE = ("The app is running. DNS for a new address can take a few minutes to appear. If the link "
            "does not open yet, wait 2 to 3 minutes and try again; opening it too early can make "
            "your computer remember the failure.")
GHCR = "ghcr.io/fubotv/ops_training_repo/app-3f9a1c@"

MOCK_KUBECTL = f"""#!{sys.executable}
import base64, json, os, sys

argv = sys.argv[1:]
stdin = None
if ("-f" in argv and argv[argv.index("-f") + 1:argv.index("-f") + 2] == ["-"]) or any(
        a.endswith("=/dev/stdin") for a in argv):
    stdin = sys.stdin.read()
with open(os.environ["MOCK_LOG"], "a") as f:
    f.write(json.dumps({{"argv": argv, "stdin": stdin, "env_has_key": "OPENWEATHER_API_KEY" in os.environ}}) + "\\n")
sc = json.load(open(os.environ["MOCK_SCENARIO"]))
a = argv[4:]
if a[:3] == ["create", "secret", "generic"]:
    b = base64.b64encode((stdin or "").encode()).decode()
    print("apiVersion: v1\\nkind: Secret\\nmetadata:\\n  name: " + a[3] + "\\ndata:\\n  OPENWEATHER_API_KEY: " + b)
elif a[:2] == ["apply", "--server-side"]:
    name = [l.split(": ", 1)[1] for l in (stdin or "").splitlines() if l.startswith("  name: ")][0]
    print("secret/" + name + " serverside-applied")
elif a == ["apply", "-f", "-"]:
    open(os.path.join(os.environ["MOCK_DIR"], "applied.json"), "w").write(stdin)
    print("configured")
elif a[:2] == ["get", "deployment"] and a[3:4] == ["-o"] and a[4].startswith("jsonpath="):
    print(sc["images"])
elif a[:2] == ["rollout", "status"]:
    sys.exit(sc["rollout_rc"])
elif a[:2] == ["get", "deployment"] and a[3:] == ["-o", "json"]:
    if sc.get("deployment_json_rc"):
        sys.stderr.write("Unable to connect\\n")
        sys.exit(sc["deployment_json_rc"])
    print(json.dumps({{"spec": {{"selector": {{"matchLabels": sc["labels"]}}}}}}))
elif a[:3] == ["get", "pods", "-l"] and a[-2:] == ["-o", "json"]:
    print(json.dumps({{"items": sc["pods"]}}))
elif a[:1] == ["get"] and a[1].startswith("application/") and a[-2:] == ["-o", "wide"]:
    print("NAME READY")
else:
    sys.stderr.write("mock: unexpected\\n")
    sys.exit(3)
"""


def _pod(ready=True, phase="Running", image_ids=None, waiting=None):
    statuses = [{"imageID": i} for i in (image_ids or [GHCR + DIGEST])]
    if waiting:
        statuses[0]["state"] = {"waiting": {"reason": waiting}}
    return {"metadata": {"name": "app-3f9a1c-abc"}, "status": {
        "phase": phase, "conditions": [{"type": "Ready", "status": "True" if ready else "False"}],
        "containerStatuses": statuses}}


def _scenario(**kw):
    sc = {"images": GHCR + DIGEST, "rollout_rc": 0, "labels": {"app": APP}, "pods": [_pod()]}
    sc.update(kw)
    return sc


OK = _scenario()


def run_deploy(tmp_path, scenario, key=SENTINEL, secret=True, **env):
    tmp_path = tmp_path.resolve()
    (tmp_path / "bin").mkdir()
    (tmp_path / "mock").mkdir()
    kubectl = tmp_path / "bin" / "kubectl"
    kubectl.write_text(MOCK_KUBECTL)
    kubectl.chmod(0o755)
    (tmp_path / "scenario.json").write_text(json.dumps(scenario))
    folder = make_app(tmp_path / "apps", secret=secret)
    e = dict(os.environ)
    e.pop("OPENWEATHER_API_KEY", None)
    e.update({
        "APP": APP, "IMAGE": IMAGE, "APP_DIR": str(folder), "KUBECTL": str(kubectl),
        "PATH": f"{tmp_path / 'bin'}:{os.path.dirname(sys.executable)}:{os.environ['PATH']}",
        "MOCK_LOG": str(tmp_path / "mock.log"), "MOCK_SCENARIO": str(tmp_path / "scenario.json"),
        "MOCK_DIR": str(tmp_path / "mock"), "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
        "OPERATOR_TIMEOUT_S": "2", "ROLLOUT_TIMEOUT_S": "5", "READY_TIMEOUT_S": "2", "POLL_S": "0",
    })
    if key is not None:
        e["OPENWEATHER_API_KEY"] = key
    e.update(env)
    proc = subprocess.run(["bash", DEPLOY_SH], env=e, stdin=subprocess.DEVNULL, text=True,
                          capture_output=True, timeout=60)
    log = tmp_path / "mock.log"
    records = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    summary = tmp_path / "summary.md"
    return proc, records, summary.read_text() if summary.exists() else ""


def test_deploy_sh_happy_path(tmp_path):
    p, recs, summary = run_deploy(tmp_path, OK)
    assert p.returncode == 0, p.stderr
    assert all(r["argv"][:4] == ["--context", "vat-dev", "-n", "training"] for r in recs)
    assert [r["argv"][4:] for r in recs] == [
        ["create", "secret", "generic", "app-3f9a1c-openweather", "--from-file=OPENWEATHER_API_KEY=/dev/stdin",
         "--dry-run=client", "-o", "yaml"],
        ["apply", "--server-side", "--force-conflicts", "--field-manager=ops-training-deploy", "-f", "-"],
        ["apply", "-f", "-"],
        ["get", "deployment", "app-3f9a1c", "-o", "jsonpath={.spec.template.spec.containers[*].image}"],
        ["rollout", "status", "deployment/app-3f9a1c", "--timeout=5s"],
        ["get", "deployment", "app-3f9a1c", "-o", "json"],
        ["get", "pods", "-l", "app=app-3f9a1c", "-o", "json"],
    ]
    creates = [r for r in recs if r["argv"][4:7] == ["create", "secret", "generic"]]
    assert len(creates) == 1 and creates[0]["stdin"] == SENTINEL
    b64 = base64.b64encode(SENTINEL.encode()).decode()
    for r in recs:
        assert SENTINEL not in " ".join(r["argv"]) and b64 not in " ".join(r["argv"])
        if r is not creates[0]:
            assert SENTINEL not in (r["stdin"] or "")
        assert r["env_has_key"] is False
    assert SENTINEL not in p.stdout + p.stderr + summary
    assert json.loads((tmp_path / "mock" / "applied.json").read_text()) == expected_application(APP, 3000, "/healthz", True, IMAGE)
    assert not any("logs" in r["argv"] for r in recs)
    assert "- Owner: octo-cat" in summary and f"- Image: {IMAGE}" in summary
    assert "- URL: https://app-3f9a1c-training.tools.fubotv.net/" in summary
    assert re.search(r"- Seconds: secret \d+, apply \d+, operator \d+, rollout \d+, ready \d+, total \d+", summary)
    assert DNS_NOTE in summary


def test_deploy_sh_key_trimmed(tmp_path):
    p, recs, _ = run_deploy(tmp_path, OK, key="  " + SENTINEL + "\r\n")
    assert p.returncode == 0, p.stderr
    creates = [r for r in recs if r["argv"][4:7] == ["create", "secret", "generic"]]
    assert creates[0]["stdin"] == SENTINEL


@pytest.mark.parametrize("key", [None, "", "  \r\n"])
def test_deploy_sh_empty_key_fails_before_any_kubectl(tmp_path, key):
    p, recs, _ = run_deploy(tmp_path, OK, key=key)
    assert p.returncode == 1 and recs == []
    assert "OPENWEATHER_API_KEY is not set for environment training-dev; ask an admin" in p.stderr


def test_deploy_sh_no_secret_skips_secret_even_without_key(tmp_path):
    p, recs, summary = run_deploy(tmp_path, OK, key=None, secret=False)
    assert p.returncode == 0, p.stderr
    assert not any(r["argv"][4] == "create" or "--server-side" in r["argv"] for r in recs)
    applied = (tmp_path / "mock" / "applied.json").read_text()
    assert "env" not in json.loads(applied)["spec"] and "- Seconds: secret 0," in summary


def test_deploy_sh_operator_timeout(tmp_path):
    p, recs, _ = run_deploy(tmp_path, _scenario(images="ghcr.io/fubotv/ops_training_repo/app-3f9a1c@sha256:" + "c" * 64))
    assert p.returncode == 1
    assert "did not update deployment/app-3f9a1c to the new image within 2s" in p.stderr
    assert any(r["argv"][4:] == ["get", "application/app-3f9a1c", "deployment/app-3f9a1c", "-o", "wide"] for r in recs)
    assert not any(r["argv"][4] == "rollout" for r in recs) and not any("logs" in r["argv"] for r in recs)


def test_deploy_sh_rollout_failure(tmp_path):
    p, _, _ = run_deploy(tmp_path, _scenario(rollout_rc=1))
    assert p.returncode == 1 and "rollout did not complete" in p.stderr


def test_deploy_sh_not_ready_pod(tmp_path):
    p, _, _ = run_deploy(tmp_path, _scenario(pods=[_pod(ready=False)]))
    assert p.returncode == 1 and "no ready pod runs the new image within 2s" in p.stderr


def test_deploy_sh_ready_pod_with_old_digest(tmp_path):
    p, _, _ = run_deploy(tmp_path, _scenario(pods=[_pod(image_ids=[GHCR + "sha256:" + "c" * 64])]))
    assert p.returncode == 1 and "no ready pod runs the new image" in p.stderr


def test_deploy_sh_selector_fetch_failure_reports_and_diagnoses(tmp_path):
    p, recs, _ = run_deploy(tmp_path, _scenario(deployment_json_rc=1))
    assert p.returncode == 1
    assert "ERROR: app-3f9a1c: no ready pod runs the new image within 2s" in p.stderr
    assert "Traceback" not in p.stderr
    assert "no pods selected: deployment/app-3f9a1c not found" in p.stdout
    assert any(r["argv"][4:] == ["get", "application/app-3f9a1c", "deployment/app-3f9a1c", "-o", "wide"] for r in recs)
    assert not any(r["argv"][4:6] == ["get", "pods"] for r in recs)


def test_deploy_sh_err_image_pull_in_diagnostics(tmp_path):
    p, _, _ = run_deploy(tmp_path, _scenario(pods=[_pod(ready=False, phase="Pending", waiting="ErrImagePull")]))
    assert p.returncode == 1
    assert "pod app-3f9a1c-abc phase=Pending waiting=ErrImagePull" in p.stdout


def test_deploy_sh_digest_on_second_container_counts(tmp_path):
    sc = _scenario(images="sidecar:1 " + GHCR + DIGEST,
                   pods=[_pod(image_ids=["docker.io/sidecar@sha256:" + "d" * 64, GHCR + DIGEST])])
    p, _, _ = run_deploy(tmp_path, sc)
    assert p.returncode == 0, p.stderr


def test_deploy_sh_app_dir_mismatch(tmp_path):
    p, recs, _ = run_deploy(tmp_path, OK, APP="app-000000")
    assert p.returncode == 1 and recs == []


def test_deploy_sh_text_rules():
    text = open(DEPLOY_SH).read()
    stmts = [l for l in text.splitlines()[1:] if l.strip() and not l.lstrip().startswith("#")]
    assert text.splitlines()[0] == "#!/usr/bin/env bash"
    assert stmts[0] == "set -euo pipefail"
    assert stmts[1] == 'key="${OPENWEATHER_API_KEY-}"; unset OPENWEATHER_API_KEY'
    assert "set -x" not in text and not re.search(r"\b(logs|curl|wget|nslookup|dig|getent)\b", text)
    assert os.access(DEPLOY_SH, os.X_OK)


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
def test_deploy_sh_shellcheck():
    assert subprocess.run(["shellcheck", DEPLOY_SH]).returncode == 0


# ---- workflows ----
WF_DIR = os.path.join(ROOT, "ops-training-repo", ".github", "workflows")
CHECK_WF = os.path.join(WF_DIR, "training-app-check.yml")
DEPLOY_WF = os.path.join(WF_DIR, "training-app-deploy.yml")
REQS = os.path.join(ROOT, "ops-training-repo", ".github", "scripts", "training", "requirements.txt")
CHECK_TEXT = open(CHECK_WF).read()
DEPLOY_TEXT = open(DEPLOY_WF).read()
SCOPE_MSG = "Learner PRs may change files in exactly one apps/<app>/ folder and nothing else."


def load_wf(name):
    with open(os.path.join(WF_DIR, name)) as f:
        return yaml.safe_load(f)


check = load_wf("training-app-check.yml")
deploy = load_wf("training-app-deploy.yml")


def on(wf):
    return wf.get("on", wf.get(True))


def step(wf, job, step_id):
    for s in wf["jobs"][job]["steps"]:
        if s.get("id") == step_id:
            return s
    raise KeyError(step_id)


def _steps(wf):
    return [s for job in wf["jobs"].values() for s in job["steps"]]


def run_step(script, env, cwd):
    tmp = os.path.join(str(cwd), "_step_tmp")
    os.makedirs(tmp, exist_ok=True)
    path = os.path.join(tmp, "step.sh")
    with open(path, "w") as f:
        f.write(script)
    full = {
        "PATH": os.path.dirname(sys.executable) + os.pathsep + os.environ["PATH"],
        "HOME": os.environ.get("HOME", tmp),
        "GITHUB_OUTPUT": os.path.join(tmp, "gh_out"),
        "GITHUB_STEP_SUMMARY": os.path.join(tmp, "summary"),
        "RUNNER_TEMP": tmp,
    }
    full.update(env)
    for k in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY"):
        open(full[k], "a").close()
    return subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", path],
                          cwd=str(cwd), env=full, text=True, capture_output=True, timeout=60)


def outputs(path):
    out = {}
    for line in open(path).read().splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k] = v
    return out


def _gh(tmp_path, name):
    return str(tmp_path / "_step_tmp" / name)


def test_workflow_names_and_jobs():
    assert check["name"] == "training-app-check" and set(check["jobs"]) == {"check"}
    assert deploy["name"] == "training-app-deploy"
    assert set(deploy["jobs"]) == {"detect", "build", "deploy", "pull-check"}


def test_workflow_forbidden_triggers():
    for t in (CHECK_TEXT, DEPLOY_TEXT):
        for s in ("pull_request_target", "workflow_call", "workflow_run"):
            assert s not in t


def test_workflow_triggers():
    assert set(on(check)) == {"pull_request"}
    assert set(on(deploy)) == {"push", "workflow_dispatch", "schedule"}
    assert on(check) == {"pull_request": {"branches": ["main"]}}
    assert on(deploy)["push"] == {"branches": ["main"], "paths": ["apps/**"]}
    assert on(deploy)["schedule"] == [{"cron": "17 13 * * 1-5"}]
    assert on(deploy)["workflow_dispatch"]["inputs"]["app"]["required"] is True


def test_workflow_permissions():
    assert check["permissions"] == {} and deploy["permissions"] == {}
    assert check["jobs"]["check"]["permissions"] == {"contents": "read"}
    j = deploy["jobs"]
    assert j["detect"]["permissions"] == {"contents": "read"}
    assert j["build"]["permissions"] == {"contents": "read", "packages": "write"}
    assert j["deploy"]["permissions"] == {"contents": "read", "id-token": "write"}
    assert j["pull-check"]["permissions"] == {"id-token": "write"}


def test_workflow_default_shell_bash():
    for wf in (check, deploy):
        assert wf["defaults"] == {"run": {"shell": "bash"}}


def test_environment_only_on_deploy_and_pull_check():
    assert "environment" not in check["jobs"]["check"]
    assert {k for k, v in deploy["jobs"].items() if "environment" in v} == {"deploy", "pull-check"}
    assert all(deploy["jobs"][k]["environment"] == "training-dev" for k in ("deploy", "pull-check"))


def test_check_workflow_has_no_secret_login_or_push():
    for s in ("secrets.", "environment", "docker login", "--push", "packages:"):
        assert s not in CHECK_TEXT


def test_check_workflow_loads_tools_from_base():
    assert 'git show "$BASE:.github/scripts/training/training_apps.py" > "$RUNNER_TEMP/training_apps.py"' in CHECK_TEXT
    assert 'git show "$BASE:.github/scripts/training/requirements.txt" > "$RUNNER_TEMP/requirements.txt"' in CHECK_TEXT
    assert 'python3 "$RUNNER_TEMP/training_apps.py" validate "apps/$APP" --base-ref "$BASE" --pr-author "$PR_AUTHOR"' in CHECK_TEXT
    assert ".github/scripts/training/training_apps.py validate" not in CHECK_TEXT.replace("$BASE:.github", "")


def test_runs_use_env_not_interpolation():
    for wf in (check, deploy):
        for job in wf["jobs"].values():
            for s in job["steps"]:
                if "run" in s:
                    assert "${{" not in s["run"] and s["run"].lstrip().startswith("set -euo pipefail")
    assert check["jobs"]["check"]["env"] == {
        "BASE": "${{ github.event.pull_request.base.sha }}",
        "HEAD": "${{ github.event.pull_request.head.sha }}",
        "PR_AUTHOR": "${{ github.event.pull_request.user.login }}"}


def test_job_conditions_and_concurrency():
    j = deploy["jobs"]
    assert j["detect"]["if"] == "github.event_name != 'schedule'"
    assert j["build"]["if"] == "needs.detect.outputs.apps != '[]'"
    assert "needs.detect.result == 'success'" in j["deploy"]["if"] and "!cancelled()" in j["deploy"]["if"]
    assert j["deploy"]["needs"] == ["detect", "build"]
    assert j["deploy"]["concurrency"] == {"group": "training-deploy-${{ matrix.app }}", "cancel-in-progress": False}
    assert j["build"]["strategy"]["fail-fast"] is False and j["pull-check"]["if"] == "github.event_name == 'schedule'"


def test_runners_and_timeouts():
    assert all(job["runs-on"] == "ubuntu-24.04" for wf in (check, deploy) for job in wf["jobs"].values())
    assert (check["jobs"]["check"]["timeout-minutes"], deploy["jobs"]["build"]["timeout-minutes"],
            deploy["jobs"]["deploy"]["timeout-minutes"]) == (15, 20, 15)
    assert deploy["jobs"]["detect"]["timeout-minutes"] == 10 and deploy["jobs"]["pull-check"]["timeout-minutes"] == 10


def test_actions_sha_pinned():
    uses = re.findall(r"^\s*(?:-\s*)?uses:\s*(.+)$", CHECK_TEXT + DEPLOY_TEXT, re.M)
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40} # v\S+", u.strip()) for u in uses)
    assert {u.split("@")[0] for u in uses} == {
        "actions/checkout", "actions/setup-python", "actions/upload-artifact",
        "actions/download-artifact", "aws-actions/configure-aws-credentials"}


def test_python_setup_and_hash_pins():
    for wf in (check, deploy):
        for s in _steps(wf):
            if s.get("uses", "").startswith("actions/setup-python@"):
                assert s["with"]["python-version"] == "3.12"
            if "run" in s and "pip install" in s["run"]:
                assert "--require-hashes" in s["run"]
    lines = open(REQS).read().splitlines()
    assert len(lines) == 3 and lines[0] == "pyyaml==6.0.2 \\"
    assert re.fullmatch(r"    --hash=sha256:[0-9a-f]{64} \\", lines[1])
    assert re.fullmatch(r"    --hash=sha256:[0-9a-f]{64}", lines[2])


def test_secrets_scoped_to_single_steps():
    assert DEPLOY_TEXT.count("secrets.OPENWEATHER_API_KEY") == 1 and DEPLOY_TEXT.count("secrets.GITHUB_TOKEN") == 1
    holders = [s for s in _steps(deploy) if "secrets.OPENWEATHER_API_KEY" in str(s.get("env", {}))]
    assert len(holders) == 1 and "bash .github/scripts/training/deploy_app.sh" in holders[0]["run"]
    holders = [s for s in _steps(deploy) if "secrets.GITHUB_TOKEN" in str(s.get("env", {}))]
    assert len(holders) == 1 and "docker login" in holders[0]["run"]


def test_build_and_deploy_commands_pinned():
    for s in ['printf \'%s\' "$GH_TOKEN" | docker login ghcr.io -u "$GITHUB_ACTOR" --password-stdin',
              'docker buildx build --platform linux/amd64 --push --label org.opencontainers.image.source=https://github.com/fubotv/Ops_Training_Repo --metadata-file "$RUNNER_TEMP/meta.json" -t "$IMAGE" "apps/$APP"',
              'aws eks update-kubeconfig --name vat-development-blue --region us-east-1 --alias vat-dev --kubeconfig "$RUNNER_TEMP/kubeconfig"',
              'validate "apps/$APP" --base-ref "$BEFORE"', "Build failed for $APP; nothing to deploy."]:
        assert s in DEPLOY_TEXT
    for s in _steps(deploy):
        if s.get("uses", "").startswith("actions/upload-artifact@"):
            assert s["with"]["retention-days"] == 1
        if s.get("uses", "").startswith("aws-actions/configure-aws-credentials@"):
            assert s["with"]["role-to-assume"] == "${{ vars.TRAINING_DEPLOY_ROLE_ARN }}"
            assert s["with"]["aws-region"] == "us-east-1"


# step scripts executed for real against temp git repos
def _scope_repo(tmp_path, case):
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    for rel in ("apps/app-aaaaaa/src/a.js", "apps/app-aaaaaa/b.txt", "apps/app-bbbbbb/c.txt", "README.md"):
        _write(repo / rel, "x\n")
    base = commit_all(repo, "base")
    if case == "ok":
        _write(repo / "apps/app-aaaaaa/b.txt", "y\n")
        _write(repo / "apps/app-aaaaaa/new.txt", "y\n")
    elif case == "two_folders":
        _write(repo / "apps/app-aaaaaa/b.txt", "y\n")
        _write(repo / "apps/app-bbbbbb/c.txt", "y\n")
    elif case == "github_file":
        _write(repo / "apps/app-aaaaaa/b.txt", "y\n")
        _write(repo / ".github/workflows/x.yml", "y\n")
    elif case == "codeowners":
        _write(repo / "apps/app-aaaaaa/b.txt", "y\n")
        _write(repo / ".github/CODEOWNERS", "y\n")
    elif case == "root_apps_file":
        _write(repo / "apps/README.md", "y\n")
    elif case == "no_apps_paths":
        _write(repo / "README.md", "y\n")
    elif case in ("newline_folder", "cr_folder"):
        sep = "\n" if case == "newline_folder" else "\r"
        _write(repo / f"apps/zzz{sep}app=app-aaaaaa/f", "y\n")
    elif case == "bad_folder_name":
        _write(repo / "apps/My-App/f", "y\n")
    elif case == "rename":
        (repo / "apps/app-bbbbbb").mkdir(parents=True, exist_ok=True)
        git(repo, "mv", "apps/app-aaaaaa/src/a.js", "apps/app-bbbbbb/a.js")
    head = commit_all(repo, "head")
    return repo, base, head


def _scope(tmp_path, case):
    repo, base, head = _scope_repo(tmp_path, case)
    p = run_step(step(check, "check", "scope")["run"], {"BASE": base, "HEAD": head}, repo)
    return p, _gh(repo, "gh_out")


def test_scope_step_accepts_one_folder(tmp_path):
    p, gh_out = _scope(tmp_path, "ok")
    assert p.returncode == 0, p.stderr
    assert outputs(gh_out) == {"app": "app-aaaaaa"}


@pytest.mark.parametrize("case", ["two_folders", "github_file", "codeowners", "root_apps_file", "no_apps_paths",
                                  "newline_folder", "cr_folder", "bad_folder_name"])
def test_scope_step_rejects(tmp_path, case):
    p, _ = _scope(tmp_path, case)
    assert p.returncode == 1 and SCOPE_MSG in p.stderr


def test_scope_step_rejects_cross_folder_rename(tmp_path):
    p, _ = _scope(tmp_path, "rename")
    assert p.returncode == 1 and SCOPE_MSG in p.stderr


def _detect_repo(tmp_path):
    repo = tmp_path / "d"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    dest = repo / ".github" / "scripts" / "training"
    dest.mkdir(parents=True)
    shutil.copy(os.path.join(ROOT, "ops-training-repo", ".github", "scripts", "training", "training_apps.py"), dest)
    _write(repo / "apps/app-aaaaaa/a.txt", "x\n")
    _write(repo / "apps/app-bbbbbb/b.txt", "x\n")
    before = commit_all(repo, "base")
    _write(repo / "apps/app-aaaaaa/a.txt", "y\n")
    head = commit_all(repo, "head")
    return repo, before, head


def test_detect_step_push_lists_changed(tmp_path):
    repo, before, head = _detect_repo(tmp_path)
    p = run_step(step(deploy, "detect", "apps")["run"],
                 {"EVENT": "push", "BEFORE": before, "INPUT_APP": "", "GITHUB_SHA": head}, repo)
    assert p.returncode == 0, p.stderr
    assert outputs(_gh(repo, "gh_out")) == {"apps": '["app-aaaaaa"]'}


def test_detect_step_rejects_zero_before(tmp_path):
    repo, _, head = _detect_repo(tmp_path)
    p = run_step(step(deploy, "detect", "apps")["run"],
                 {"EVENT": "push", "BEFORE": "0" * 40, "INPUT_APP": "", "GITHUB_SHA": head}, repo)
    assert p.returncode == 1
    assert 'Cannot work out which apps changed. Re-run per app with "Run workflow" on main.' in p.stderr


@pytest.mark.parametrize("inp,ok", [("app-aaaaaa", True), ("app-ffffff", False), ("../x", False), ("app-AAAAAA", False)])
def test_detect_step_dispatch(tmp_path, inp, ok):
    repo = tmp_path / "d"
    _write(repo / "apps/app-aaaaaa/a.txt", "x\n")
    p = run_step(step(deploy, "detect", "apps")["run"],
                 {"EVENT": "workflow_dispatch", "BEFORE": "", "INPUT_APP": inp, "GITHUB_SHA": "a" * 40}, repo)
    assert (p.returncode == 0) is ok, p.stderr
    if ok:
        assert outputs(_gh(repo, "gh_out")) == {"apps": '["app-aaaaaa"]'}
    else:
        assert "Input app must look like app-xxxxxx and apps/<app> must exist on main." in p.stderr


def _guard_repo(tmp_path, y_touches):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    work = tmp_path / "work"
    work.mkdir()
    git(work, "init", "-q", "-b", "main")
    git(work, "config", "user.email", "t@example.com")
    git(work, "config", "user.name", "t")
    git(work, "remote", "add", "origin", str(origin))
    _write(work / "apps/app-aaaaaa/a.txt", "0\n")
    _write(work / "apps/app-bbbbbb/b.txt", "0\n")
    commit_all(work, "init")
    _write(work / "apps/app-aaaaaa/a.txt", "1\n")
    x = commit_all(work, "X")
    _write(work / f"apps/{y_touches}/z.txt", "1\n")
    y = commit_all(work, "Y")
    git(work, "push", "-q", "origin", "main")
    return work, x, y


def _guard(tmp_path, y_touches, use_y=False):
    work, x, y = _guard_repo(tmp_path, y_touches)
    sha = y if use_y else x
    git(work, "checkout", "-q", sha)
    p = run_step(step(deploy, "deploy", "guard")["run"], {"APP": "app-aaaaaa", "GITHUB_SHA": sha}, work)
    assert p.returncode == 0, p.stderr
    return outputs(_gh(work, "gh_out")), open(_gh(work, "summary")).read()


def test_guard_step_skips_when_newer_commit_touches_app(tmp_path):
    out, summary = _guard(tmp_path, "app-aaaaaa")
    assert out == {"skip": "true"}
    assert "Skipped: a newer commit changes apps/app-aaaaaa and will deploy it." in summary


def test_guard_step_deploys_when_newer_commit_touches_other_app(tmp_path):
    out, _ = _guard(tmp_path, "app-bbbbbb")
    assert out == {"skip": "false"}


def test_guard_step_deploys_newest(tmp_path):
    out, _ = _guard(tmp_path, "app-aaaaaa", use_y=True)
    assert out == {"skip": "false"}


def _pods(kind):
    def pod(image, waiting=None):
        state = {"waiting": {"reason": waiting}} if waiting else {"running": {}}
        return {"metadata": {"name": "app-aaaaaa-x"},
                "status": {"containerStatuses": [{"image": image, "state": state}]}}
    ghcr = "ghcr.io/fubotv/ops_training_repo/app-aaaaaa:" + "a" * 40
    items = {
        "ghcr_errimagepull": [pod(ghcr, "ErrImagePull")],
        "ghcr_backoff": [pod(ghcr, "ImagePullBackOff")],
        "other_registry_backoff": [pod("docker.io/library/nginx:1", "ImagePullBackOff")],
        "healthy": [pod(ghcr)],
    }[kind]
    return {"items": items}


@pytest.mark.parametrize("pods,rc", [("ghcr_errimagepull", 1), ("ghcr_backoff", 1),
                                     ("other_registry_backoff", 0), ("healthy", 0)])
def test_pull_scan_step(tmp_path, pods, rc):
    tmp = tmp_path / "_step_tmp"
    tmp.mkdir()
    (tmp / "pods.json").write_text(json.dumps(_pods(pods)))
    p = run_step(step(deploy, "pull-check", "pull-scan")["run"], {}, tmp_path)
    assert p.returncode == rc, p.stderr
    if rc:
        assert "Image pull failures for ghcr.io/fubotv/ops_training_repo images:" in p.stdout
        assert "app-aaaaaa-x: ErrImagePull" in p.stdout or "app-aaaaaa-x: ImagePullBackOff" in p.stdout
    else:
        assert "No image pull failures." in p.stdout


@pytest.mark.skipif(shutil.which("actionlint") is None, reason="actionlint not installed")
def test_actionlint():
    assert subprocess.run(["actionlint", CHECK_WF, DEPLOY_WF]).returncode == 0


# ---- admin files ----
PARENT_DIR = os.path.join(str(ROOT), "ops-training-repo")
CODEOWNERS = os.path.join(PARENT_DIR, ".github", "CODEOWNERS")
README = os.path.join(PARENT_DIR, "README.md")


def test_codeowners_exact():
    assert open(CODEOWNERS).read() == (
        "*          @fubotv/ops-training-instructors\n"
        "/apps/     @fubotv/ops-training-instructors\n"
        "/.github/  @fubotv/ops-training-instructors\n")


def test_readme_content():
    t = open(README).read()
    assert len(t.splitlines()) <= 40
    for s in ["[skip ci]", "only one pending run", "60 days", "Never put keys in files",
              "Run workflow", "CODEOWNERS", "required status check `check`",
              "TRAINING_DEPLOY_ROLE_ARN", "ghcr-pull", "bypass", "OWNER",
              "hard gate", "not a control"]:
        assert s in t, s


def test_staged_tree_is_exactly_the_parent_repo_files():
    found = []
    for dirpath, dirnames, filenames in os.walk(PARENT_DIR):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for fn in filenames:
            if fn.endswith(".pyc"):
                continue
            found.append(os.path.relpath(os.path.join(dirpath, fn), PARENT_DIR))
    assert sorted(found) == sorted([
        "README.md", ".github/CODEOWNERS",
        ".github/workflows/training-app-check.yml",
        ".github/workflows/training-app-deploy.yml",
        ".github/scripts/training/requirements.txt",
        ".github/scripts/training/training_apps.py",
        ".github/scripts/training/deploy_app.sh"])


# ---- guard gating ----
GUARD_IF = "steps.guard.outputs.skip != 'true'"


def _guard_problems(steps):
    names = [s.get("name") for s in steps]
    ids = [s.get("id") for s in steps]
    g = ids.index("guard")
    problems = []
    for n in ("Configure AWS credentials", "Deploy the app"):
        if names.index(n) < g:
            problems.append(f"{n} runs before guard")
    for s in steps[g + 1:]:
        if s.get("if") != GUARD_IF:
            problems.append(f"{s.get('name')} is not gated by guard")
    return problems


def test_guard_gates_later_deploy_steps():
    import copy
    steps = deploy["jobs"]["deploy"]["steps"]
    assert _guard_problems(steps) == []
    # mutation 1: drop the if from "Deploy the app"
    m1 = copy.deepcopy(steps)
    del next(s for s in m1 if s["name"] == "Deploy the app")["if"]
    assert _guard_problems(m1) == ["Deploy the app is not gated by guard"]
    # mutation 2: move the guard step after the deploy step
    m2 = copy.deepcopy(steps)
    g = next(s for s in m2 if s.get("id") == "guard")
    m2.remove(g)
    m2.append(g)
    assert _guard_problems(m2)
