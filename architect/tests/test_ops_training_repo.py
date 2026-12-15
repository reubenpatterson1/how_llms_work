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
