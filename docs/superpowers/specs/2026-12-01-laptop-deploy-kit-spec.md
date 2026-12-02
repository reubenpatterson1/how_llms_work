# Laptop Deploy Kit: Implementation Spec

- Date: 2026-12-01
- Worktree: `/Users/reubenpatterson/LLM_Presentation/.worktrees/deploy-kit` (base `origin/main` a08a819)
- Status: implementation-ready. A no-decisions executor implements it exactly as written.
- Verification of this spec: every file in sections 5 to 9 was applied to a scratch copy of `architect/` and the full suite run: **42 new tests pass; suite total 462 passed, 2 failed (the 2 known `test_analyzer.py::TestAmbiguityDetection` failures)**. The generated script passes `bash -n` under macOS bash 3.2.57, and system `unzip` restores `-rwxr-xr-x` on it.

## 1. Goal

User request: "make this script available via the app after the build completes successfully."

The course instance (EC2, runs the architect app) cannot reach ECR or the EKS API, so the on-server Deploy page (image build, push, `kubectl apply` on the instance) hangs. The user has decided that learners run the deploy step from their laptops. After a successful build the app offers a **laptop deploy kit**: a ZIP with the built workspace, the rendered `app.yaml` (identical to the Deploy page YAML), a generated `deploy-from-laptop.sh`, and a short `README.txt`. This generalizes the proven hand-written flow in `.../scratchpad/deploy-ec2bd7/deploy-from-laptop.sh`.

## 2. Success criteria (all must hold)

1. `GET {pfx}/deploy/kit?run=<run_id>` for a finished build returns `200`, `Content-Type: application/zip`, `Content-Disposition: attachment; filename="deploy-kit-<run_id>.zip"`, `Cache-Control: no-store`.
2. ZIP layout is exactly one top-level folder `deploy-kit-<run_id>/` containing `README.txt`, `app.yaml`, `deploy-from-laptop.sh` (mode 0755), and `ws/` (the workspace minus exclusions in 5.3). No directory entries are written; all other files are mode 0644.
3. `app.yaml` in the kit is byte-identical to `window.DEFAULT_RENDERED_YAML` on `GET /deploy?run=<run_id>` for the same run, and contains the platform-required `spec.ingress.tls.certificateArn` block.
4. The kit contains no secret value: `_package.yaml`, `_status.json`, any file named `.env`, `__pycache__/` and `*.pyc` are excluded; the script reads secrets with `read -rs` into a local variable and never echoes, logs, or writes them.
5. Every value substituted into the script is whitelisted by regex (5.2) **and** shell-quoted with `shlex.quote`. Any failing value makes the route return `400` and no kit is produced.
6. Invalid run ids return `400`; missing workspace, missing `_package.yaml`, or missing `Dockerfile` return `404`; all error bodies are JSON `{"error": "..."}`.
7. Build page: when the build completes with no failed component, a "Download laptop deploy kit" link plus one help line appears directly below "Continue to Deploy →". Deploy page: the same link and help line appear in a note above the editor. Existing on-server Deploy behavior is unchanged.
8. Test suite: `python3 -m pytest architect/tests -q` reports **462 passed, 2 failed**, and the 2 failures are exactly `test_analyzer.py::TestAmbiguityDetection::test_detects_simple` and `::test_detects_etc`.

## 3. Scope

In scope: new module `architect/deploy_kit.py`, two new template files, one new route, the Build page and Deploy page links, one cache-bust bump, and the new test file plus a one-line update to an existing cache-bust assertion.

Out of scope (do not touch): running the script from the server; the on-instance Deploy buttons and `static/deploy.js`; platform access/IAM/RBAC; `deployer.py`; `build_deploy_config.py`; `deploy_template.yaml`; Part 5 lock; unlock-gate files; intake/decompose/build logic (`builder.py`, `intake.py`, etc.); any nginx/ingress annotation or ssl-redirect setting; refactoring `deploy_page` to share `_resolve_deploy_fields` (the equality test guards drift instead); adding run-id validation to the existing `/deploy`, `/build/status`, or `_workspace_path` (pre-existing gap, noted in 13).

### 3.1 Ingress TLS certificate requirement (coordinator finding, resolved)

The Application operator rejects manifests whose `spec.ingress` lacks `tls.certificateArn` when `ingress.enabled=true`. **`architect/templates/deploy_template.yaml` already emits that block**, at the required indentation, and has done so since commit f57a4cc (2026-05-05):

```yaml
  ingress:
    enabled: true
    host: {{host}}
    path: /
    portName: http
    tls:
      certificateArn: arn:aws:acm:us-east-1:650127479436:certificate/18d4217b-cfa1-4420-8710-269e7cf37f36
```

So the on-server Deploy page YAML and the kit's `app.yaml` (same template, same render call) are already valid. The live rejection came from the hand-written reference `deploy-ec2bd7/app.yaml`, which omits the block. **Decision: no config field, no template change, no `render_yaml` signature change.** A configurable ARN would add a settings key, a new `render_yaml_text` parameter, and edits to every caller and pinned test, for zero behavior change. Instead this spec adds two regression tests (`test_rendered_template_has_ingress_tls_certificate`, `test_kit_app_yaml_has_ingress_tls_certificate`) plus the byte-equality test with the Deploy page. The script does not reference the ARN (asserted: `"certificateArn" not in script`). This is a platform-required manifest field, not a TLS termination change; CLAUDE.md's ingress ssl-redirect annotation rules concern `ingress.yaml` annotations and are not touched.

## 4. Files

| File | Change |
|---|---|
| `architect/deploy_kit.py` | NEW (5.1, verbatim) |
| `architect/templates/deploy_kit.sh.tmpl` | NEW (6, verbatim) |
| `architect/templates/deploy_kit_readme.txt.tmpl` | NEW (7, verbatim) |
| `architect/webapp.py` | add 1 import + 1 route (8.1) |
| `architect/static/build.js` | extend `addDeployLink()` (9.1) |
| `architect/templates/build.html` | bump `build.js?v=20261105c` to `?v=20261201a` (9.2) |
| `architect/templates/deploy.html` | add kit note above the editor grid (9.3). `deploy.js?v=20261130a` stays unchanged because `deploy.js` does not change and the HTML is server-rendered. |
| `architect/tests/test_deploy_kit.py` | NEW (10.1, verbatim) |
| `architect/tests/test_student_path.py` | line 62: `"?v=20261105c"` to `"?v=20261201a"` (10.2) |

No other file changes. Running the suite rewrites the tracked `architect/test_results.json` and creates `architect/workspaces/<id>/` dirs (pre-existing test side effects). Revert with `git checkout -- architect/test_results.json` and do not commit `architect/workspaces/` (it is gitignored).

## 5. Module `architect/deploy_kit.py`

### 5.1 Code (create verbatim)

```python
"""Laptop deploy kit.

The course server cannot reach ECR or the EKS API, so after a successful build the learner
downloads a ZIP holding the built workspace, the rendered app.yaml, a bash deploy script and a
README, and runs the deploy step from their laptop. Every value substituted into the script is
validated against a whitelist and shell-quoted; the kit never contains a secret value.
"""

import io
import os
import re
import shlex
import time
import zipfile

import yaml

_TEMPLATES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
SCRIPT_TEMPLATE_PATH = os.path.join(_TEMPLATES_DIR, "deploy_kit.sh.tmpl")
README_TEMPLATE_PATH = os.path.join(_TEMPLATES_DIR, "deploy_kit_readme.txt.tmpl")

# Same values static/deploy.js hard-codes in its manual-apply panel.
KUBE_CONTEXT = "vat-dev"
AWS_PROFILE = "fubo-tools"

RUN_ID_RE = re.compile(r"[0-9a-f]{12}")
_ENV_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_DNS_LABEL_RE = re.compile(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?")
_HOST_RE = re.compile(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*")
_REGISTRY_RE = re.compile(r"[a-z0-9]([-a-z0-9.]*[a-z0-9])?(:[0-9]{1,5})?")
_REPO_RE = re.compile(r"[a-z0-9]+([._/-][a-z0-9]+)*")
_TAG_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")
_REGION_RE = re.compile(r"[a-z]{2}(-[a-z]+)+-[0-9]+")
_HEALTH_PATH_RE = re.compile(r"/[A-Za-z0-9._~/-]*")

_EXCLUDED_DIRS = {"__pycache__"}
_EXCLUDED_TOP_LEVEL_FILES = {"_status.json", "_package.yaml"}
_EXCLUDED_FILES = {".env"}
_EXCLUDED_SUFFIXES = (".pyc",)

_SECRET_SECTION_RE = re.compile(
    r"^# @@SECRET_STEPS_BEGIN@@\n.*?^# @@SECRET_STEPS_END@@\n", re.S | re.M
)
_SCRIPT_SCALARS = (
    ("@@RUN_ID@@", "run_id"),
    ("@@AWS_PROFILE@@", "aws_profile"),
    ("@@REGION@@", "region"),
    ("@@REGISTRY@@", "registry"),
    ("@@REPO@@", "repo"),
    ("@@TAG@@", "tag"),
    ("@@KUBE_CONTEXT@@", "kube_context"),
    ("@@NAMESPACE@@", "namespace"),
    ("@@NAME@@", "name"),
    ("@@HOST@@", "host"),
    ("@@HEALTH_PATH@@", "health_path"),
)
_README_SCALARS = _SCRIPT_SCALARS + (("@@IMAGE@@", "image"),)


class KitError(ValueError):
    """A value destined for the deploy kit failed validation."""


def _check(field: str, value, rx, max_len: int) -> str:
    if not isinstance(value, str) or len(value) > max_len or not rx.fullmatch(value):
        raise KitError(f"unsafe value for {field}: {value!r}")
    return value


def secret_refs_from_yaml(app_yaml: str) -> list[tuple]:
    """(env var name, Secret name) for every secretKeyRef in spec.env, in YAML order."""
    doc = yaml.safe_load(app_yaml) or {}
    refs = []
    for entry in (doc.get("spec") or {}).get("env") or []:
        ref = ((entry or {}).get("valueFrom") or {}).get("secretKeyRef")
        if ref:
            refs.append((ref.get("key"), ref.get("name")))
    return refs


def kit_values(run_id: str, fields: dict, app_yaml: str, region: str) -> dict:
    """Validate every value the script and README need. Raises KitError on the first bad one."""
    _check("run_id", run_id, RUN_ID_RE, 12)
    image = fields["image"]
    registry, sep, rest = image.partition("/")
    repo, sep2, tag = rest.rpartition(":")
    if not sep or not sep2:
        raise KitError(f"unsafe value for image: {image!r}")
    _check("registry", registry, _REGISTRY_RE, 253)
    _check("repo", repo, _REPO_RE, 256)
    _check("tag", tag, _TAG_RE, 128)
    _check("region", region, _REGION_RE, 32)
    _check("namespace", fields["namespace"], _DNS_LABEL_RE, 63)
    _check("name", fields["name"], _DNS_LABEL_RE, 63)
    _check("host", fields["host"], _HOST_RE, 253)
    hp = fields["healthcheck_path"]
    ok = isinstance(hp, str) and len(hp) <= 256 and _HEALTH_PATH_RE.fullmatch(hp)
    secret_refs = []
    for env_name, secret_name in secret_refs_from_yaml(app_yaml):
        _check("secret env var", env_name, _ENV_NAME_RE, 128)
        _check("secret name", secret_name, _DNS_LABEL_RE, 63)
        secret_refs.append((env_name, secret_name))
    return {
        "run_id": run_id,
        "image": image,
        "registry": registry,
        "repo": repo,
        "tag": tag,
        "region": region,
        "namespace": fields["namespace"],
        "name": fields["name"],
        "host": fields["host"],
        "health_path": hp if ok else "/",
        "kube_context": KUBE_CONTEXT,
        "aws_profile": AWS_PROFILE,
        "secret_refs": secret_refs,
    }


def render_script(values: dict) -> str:
    with open(SCRIPT_TEMPLATE_PATH, "r") as f:
        text = f.read()
    refs = values["secret_refs"]
    if refs:
        calls = "\n".join(f"ensure_secret {shlex.quote(e)} {shlex.quote(s)}" for e, s in refs)
        text = (
            text.replace("# @@SECRET_STEPS_BEGIN@@\n", "")
            .replace("# @@SECRET_STEPS_END@@\n", "")
            .replace("@@SECRET_CALLS@@", calls)
        )
    else:
        text = _SECRET_SECTION_RE.sub("", text)
    for token, key in _SCRIPT_SCALARS:
        text = text.replace(token, shlex.quote(values[key]))
    return text


def render_readme(values: dict) -> str:
    with open(README_TEMPLATE_PATH, "r") as f:
        text = f.read()
    refs = values["secret_refs"]
    prefix = f"AWS_PROFILE={values['aws_profile']} kubectl --context {values['kube_context']}"
    if refs:
        step = "Asks for each secret env var (hidden input) and stores it as a Kubernetes Secret."
        help_lines = [
            '  When the script prints "Type the value for <NAME> (input is hidden):",',
            "  paste or type the key and press Enter. Nothing appears while you type;",
            "  the script prints only how many characters it received. If the Secret",
            "  already exists, press Enter on an empty line to keep it.",
            "  Secret env vars in this app:",
        ] + [f"    - {e} -> Kubernetes Secret {s}" for e, s in refs]
        rollback = "".join(
            f"  {prefix} -n {values['namespace']} delete secret {s}\n" for _, s in refs
        )
    else:
        step = "No secret env vars are declared, so this step is skipped."
        help_lines = ["  This app declares no secret env vars, so the script never asks for a key."]
        rollback = ""
    text = (
        text.replace("@@SECRET_STEP@@", step)
        .replace("@@SECRET_HELP@@", "\n".join(help_lines))
        .replace("@@ROLLBACK_SECRET_LINES@@\n", rollback)
    )
    for token, key in _README_SCALARS:
        text = text.replace(token, values[key])
    return text


def workspace_entries(workspace: str) -> list[tuple]:
    """(absolute path, archive name under ws/) for each shippable regular file, sorted walk."""
    entries = []
    for root, dirs, files in os.walk(workspace):
        dirs[:] = sorted(
            d for d in dirs
            if d not in _EXCLUDED_DIRS and not os.path.islink(os.path.join(root, d))
        )
        for fn in sorted(files):
            full = os.path.join(root, fn)
            if os.path.islink(full) or not os.path.isfile(full):
                continue
            if fn in _EXCLUDED_FILES or fn.endswith(_EXCLUDED_SUFFIXES):
                continue
            if root == workspace and fn in _EXCLUDED_TOP_LEVEL_FILES:
                continue
            rel = os.path.relpath(full, workspace).replace(os.sep, "/")
            entries.append((full, "ws/" + rel))
    return entries


def _zip_add(zf: zipfile.ZipFile, arcname: str, data: bytes, mode: int) -> None:
    zi = zipfile.ZipInfo(arcname, date_time=time.localtime()[:6])
    zi.compress_type = zipfile.ZIP_DEFLATED
    zi.create_system = 3
    zi.external_attr = (0o100000 | mode) << 16
    zf.writestr(zi, data)


def build_kit(run_id: str, workspace: str, fields: dict, app_yaml: str, region: str) -> bytes:
    values = kit_values(run_id, fields, app_yaml, region)
    script = render_script(values)
    readme = render_readme(values)
    top = f"deploy-kit-{run_id}/"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        _zip_add(zf, top + "README.txt", readme.encode("utf-8"), 0o644)
        _zip_add(zf, top + "app.yaml", app_yaml.encode("utf-8"), 0o644)
        _zip_add(zf, top + "deploy-from-laptop.sh", script.encode("utf-8"), 0o755)
        for full, arcname in workspace_entries(workspace):
            with open(full, "rb") as f:
                _zip_add(zf, top + arcname, f.read(), 0o644)
    return buf.getvalue()
```

### 5.2 Design decisions encoded above

- **Data source.** The route passes the output of the existing `_resolve_deploy_fields(run_id)` and the YAML from `_deployer.render_yaml(<templates>/deploy_template.yaml, **fields)`. That is the same template and the same field values as `deploy_page`, so the kit and the page cannot disagree. Registry, repo, and tag are **parsed from `fields["image"]`** (`partition("/")`, then `rpartition(":")`), not recomputed from config, so the script pushes exactly the image `app.yaml` references. Region comes from `_bdcfg.load().aws_region`.
- **Secret refs** are read back from the rendered `app.yaml` (`spec.env[].valueFrom.secretKeyRef` as `(key, name)`, in YAML order). This keeps the Secret names the script creates identical to the ones the manifest references. `deployer._secret_env_block` naming is not duplicated.
- **Constants, not config.** `KUBE_CONTEXT = "vat-dev"` and `AWS_PROFILE = "fubo-tools"` are module constants. They match the values `static/deploy.js` already hard-codes in its manual-apply panel. `build_deploy_config.py` has no kube-context field and none is added.
- **Validation (whitelist), checked in this order; the first failure raises `KitError("unsafe value for <field>: <repr>")`:**

| field | regex (`fullmatch`) | max len |
|---|---|---|
| run_id | `[0-9a-f]{12}` (same shape `uuid4().hex[:12]` in `/build/start` produces) | 12 |
| image | must contain `/` and `:` after it, else `unsafe value for image` | - |
| registry | `[a-z0-9]([-a-z0-9.]*[a-z0-9])?(:[0-9]{1,5})?` | 253 |
| repo | `[a-z0-9]+([._/-][a-z0-9]+)*` | 256 |
| tag | `[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}` | 128 |
| region | `[a-z]{2}(-[a-z]+)+-[0-9]+` | 32 |
| namespace | DNS-1123 label `[a-z0-9]([-a-z0-9]*[a-z0-9])?` (deploy.js secret-name rule) | 63 |
| name | DNS-1123 label (same) | 63 |
| host | dot-separated DNS-1123 labels | 253 |
| secret env var | `[A-Za-z_][A-Za-z0-9_]*` (deploy.js key rule) | 128 |
| secret name | DNS-1123 label | 63 |
| healthcheck_path | `/[A-Za-z0-9._~/-]*`, max 256; **on mismatch the script polls `/` instead (no error)** because `app.yaml` keeps the derived path unchanged | 256 |

- **Quoting.** Scalars appear in the script only as right-hand sides of the assignment block at the top (`NAME=@@NAME@@` etc.). Secret pairs appear only as `ensure_secret <env> <secret>` call lines. Every substitution is `shlex.quote(value)`. Whitelisted values made only of shlex-safe characters come out bare (`NAME=svc-abc123`); others are single-quoted (`HEALTH_PATH='/a~b'`). The rest of the script refers only to `"$VAR"`. README values are inserted raw (already whitelisted; README is never executed).
- **Placeholders** use the `@@TOKEN@@` form (no bash meaning). Zero secrets: the regex `_SECRET_SECTION_RE` deletes from `# @@SECRET_STEPS_BEGIN@@` through `# @@SECRET_STEPS_END@@`. One or more secrets: the two marker lines are deleted and `@@SECRET_CALLS@@` becomes the call lines, joined with `\n`.

### 5.3 Workspace walk (path-traversal-proof)

`os.walk(workspace)` (no symlink following). Pruned/excluded: directories named `__pycache__` and symlinked directories; symlinks and non-regular files; files named `.env` anywhere; files ending `.pyc`; top-level `_status.json` and `_package.yaml` (`_package.yaml` is excluded by default because it carries free-form spec text and the Docker build does not need it). Archive names are `deploy-kit-<run_id>/ws/` + `os.path.relpath(full, workspace)` with `/` separators. They are always under the fixed prefix and never contain `..`. Kept: `src/**`, `Dockerfile`, `requirements.txt` / `package.json`, `.env.example` (names only, no values), and any other build output.

ZIP entries: `README.txt`, `app.yaml`, `deploy-from-laptop.sh`, then workspace files in sorted walk order. Each entry is a `ZipInfo` with `date_time=time.localtime()[:6]`, `ZIP_DEFLATED`, `create_system = 3`, and `external_attr = (0o100000 | mode) << 16`.

## 6. Script template `architect/templates/deploy_kit.sh.tmpl` (create verbatim)

Must stay bash 3.2 compatible (macOS default): no associative arrays, no `${var,,}`, no `local -n`.

```bash
#!/usr/bin/env bash
# Laptop deploy kit for build run @@RUN_ID@@, generated by the Architecture Agent.
# Builds the app image on this machine, pushes it to ECR, stores each secret env var the app
# declares as a Kubernetes Secret (you type the value; it is never echoed or written to a file),
# applies app.yaml, and waits for the health check. Read README.txt first.
set -euo pipefail
cd "$(dirname "$0")"

export AWS_PROFILE=@@AWS_PROFILE@@
REGION=@@REGION@@
REGISTRY=@@REGISTRY@@
REPO=@@REPO@@
TAG=@@TAG@@
IMAGE="$REGISTRY/$REPO:$TAG"
CTX=@@KUBE_CONTEXT@@
NS=@@NAMESPACE@@
NAME=@@NAME@@
HOST=@@HOST@@
HEALTH_PATH=@@HEALTH_PATH@@

die() {
  echo "ERROR: $*" >&2
  exit 1
}

# ensure_secret ENV_NAME SECRET_NAME
# Reads the value with hidden input and creates or updates the Secret. Enter on an empty line
# keeps an existing Secret. The value only ever lives in a local shell variable.
ensure_secret() {
  local env_name="$1" secret_name="$2" value="" existed=0
  if kubectl --context "$CTX" -n "$NS" get secret "$secret_name" >/dev/null 2>&1; then
    existed=1
    printf 'Secret %s already exists. Type a new value for %s to replace it, or press Enter to keep it: ' "$secret_name" "$env_name"
  else
    printf 'Type the value for %s (input is hidden): ' "$env_name"
  fi
  IFS= read -rs value || true
  echo
  if [ -n "$value" ]; then
    echo "  got ${#value} characters"
    kubectl --context "$CTX" -n "$NS" create secret generic "$secret_name" \
      --from-literal="$env_name=$value" --dry-run=client -o yaml \
      | kubectl --context "$CTX" -n "$NS" apply -f -
  elif [ "$existed" = 1 ]; then
    echo "  keeping existing secret $secret_name"
  else
    echo "  no value entered: $secret_name not created; the app starts without $env_name"
  fi
  value=""
  unset value
}

echo "== Checking prerequisites"
for cmd in aws docker kubectl curl; do
  command -v "$cmd" >/dev/null 2>&1 || die "$cmd is not installed or not on your PATH"
done
docker info >/dev/null 2>&1 || die "Docker is not running. Start Docker Desktop and run this script again."
aws sts get-caller-identity >/dev/null 2>&1 || die "No valid AWS session for profile $AWS_PROFILE. Run: aws sso login --profile $AWS_PROFILE"
kubectl config get-contexts "$CTX" >/dev/null 2>&1 || die "kubectl context $CTX is not in your kubeconfig. Ask your instructor for the cluster setup step."
kubectl --context "$CTX" --request-timeout=15s version >/dev/null 2>&1 || die "Cannot reach the cluster through kubectl context $CTX. Is the VPN on?"

echo "== ECR: ensure repository $REPO exists and log Docker in"
aws ecr describe-repositories --region "$REGION" --repository-names "$REPO" >/dev/null 2>&1 \
  || aws ecr create-repository --region "$REGION" --repository-name "$REPO" >/dev/null
aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$REGISTRY"

echo "== Building image $IMAGE (linux/amd64)"
docker build --platform linux/amd64 -t "$IMAGE" ws

echo "== Pushing image $IMAGE"
docker push "$IMAGE"

# @@SECRET_STEPS_BEGIN@@
echo "== Kubernetes secrets in namespace $NS"
@@SECRET_CALLS@@
# @@SECRET_STEPS_END@@

echo "== Applying app.yaml (Application $NAME in namespace $NS)"
kubectl --context "$CTX" apply -f app.yaml

echo "== Waiting up to 3 minutes for https://$HOST$HEALTH_PATH"
i=1
while [ "$i" -le 18 ]; do
  code=$(curl -s -o /dev/null -m 5 -w '%{http_code}' "https://$HOST$HEALTH_PATH" || true)
  echo "  try $i: $code"
  case "$code" in
    200|302)
      echo "UP: https://$HOST/"
      exit 0
      ;;
  esac
  sleep 10
  i=$((i + 1))
done
echo "Not healthy yet. Check: kubectl --context $CTX -n $NS get -f app.yaml; kubectl --context $CTX -n $NS get pods" >&2
exit 1
```

Behavior: `set -euo pipefail` and `cd "$(dirname "$0")"`, so it works from any cwd. The preflight checks fail fast with one actionable line before the multi-minute Docker build:

- `aws`, `docker`, `kubectl`, and `curl` are on PATH
- the Docker daemon is up (`docker info`)
- `aws sts get-caller-identity` succeeds under `AWS_PROFILE=fubo-tools`
- the `vat-dev` context exists in the kubeconfig
- the cluster is reachable (`kubectl version --request-timeout=15s`), which catches the VPN being off

Then it ensures the ECR repo exists, logs Docker in, builds `--platform linux/amd64` from `ws`, and pushes. Next it creates or updates the secrets: hidden input, `got N characters` feedback (the length-only check that the 2026-10-26 empty-Secret incident showed was needed), Enter keeps an existing Secret, idempotent `create --dry-run=client -o yaml | apply -f -`, and `unset value`. Finally it runs `kubectl --context vat-dev apply -f app.yaml` and polls `https://$HOST$HEALTH_PATH` 18 times at 10 s intervals, accepting 200 or 302 (as `deployer.poll_ingress` does). It exits 0 when the app is up, otherwise 1 with diagnostic commands.

## 7. README template `architect/templates/deploy_kit_readme.txt.tmpl` (create verbatim)

```text
Laptop deploy kit for build run @@RUN_ID@@
==================================================

The course server cannot push to ECR or reach the cluster, so this kit runs
the deploy step from your laptop (macOS or Linux; on Windows use WSL).

What it deploys
  App:    @@NAME@@ (namespace @@NAMESPACE@@)
  Image:  @@IMAGE@@
  URL:    https://@@HOST@@/

Before you run it
  1. Connect to the VPN.
  2. Start Docker Desktop (or another Docker engine).
  3. Log in to AWS:  aws sso login --profile @@AWS_PROFILE@@
  4. Install kubectl and make sure the @@KUBE_CONTEXT@@ context is in your kubeconfig.
  The aws CLI and curl must also be on your PATH.

How to run
  Unzip the kit, open a terminal in the unzipped folder, and run:
      ./deploy-from-laptop.sh
  If you see "permission denied", run:  bash deploy-from-laptop.sh

What it does
  1. Checks the prerequisites above and stops with a clear message if one is missing.
  2. Makes sure the ECR repository exists and logs Docker in to ECR.
  3. Builds the image from ws/ for linux/amd64 and pushes it.
  4. @@SECRET_STEP@@
  5. Applies app.yaml with kubectl (context @@KUBE_CONTEXT@@).
  6. Waits up to 3 minutes for https://@@HOST@@ (path @@HEALTH_PATH@@) to answer.

Where to type your key
@@SECRET_HELP@@
  Never put a key in a file, in chat, or in this README.

Roll back
  AWS_PROFILE=@@AWS_PROFILE@@ kubectl --context @@KUBE_CONTEXT@@ delete -f app.yaml
@@ROLLBACK_SECRET_LINES@@

Changing a key later
  Pods read secrets only when they start. Run the roll back commands above,
  then run ./deploy-from-laptop.sh again and type the new key.
```

Generated blocks (exact text is in `render_readme`, 5.1): `@@SECRET_STEP@@`, `@@SECRET_HELP@@` (lists `- <ENV> -> Kubernetes Secret <name>`), and `@@ROLLBACK_SECRET_LINES@@` (one `AWS_PROFILE=fubo-tools kubectl --context vat-dev -n <ns> delete secret <name>` line per secret; the placeholder line is removed when there are no secrets).

## 8. Route

### 8.1 `architect/webapp.py` (apply exactly)

Add the import after `from . import build_deploy_config as _bdcfg`. Add the route immediately after `deploy_apply()` (before `@app.route("/settings")`). `Response`, `jsonify`, `request` and `os` are already imported.

```diff
--- a/architect/webapp.py
+++ b/architect/webapp.py
@@ -34,6 +34,7 @@
 from . import builder as _builder
 from . import deployer as _deployer
 from . import build_deploy_config as _bdcfg
+from . import deploy_kit as _deploy_kit
 
 # Quality weight per phase: higher = more forgiving of unfilled sub-dimensions
 # PoC: mostly quality-based (don't penalize missing subs)
@@ -476,6 +477,31 @@
         return jsonify({"error": str(e)}), 504
     except _deployer.DeployError as e:
         return jsonify({"error": str(e)}), 500
+
+
+@app.get("/deploy/kit")
+def deploy_kit_download():
+    """Laptop deploy kit (ZIP). The course server cannot reach ECR or the EKS API, so the
+    learner downloads this after a successful build and runs the deploy step locally."""
+    run_id = request.args.get("run", "")
+    if not _deploy_kit.RUN_ID_RE.fullmatch(run_id):
+        return jsonify({"error": "Invalid run id: expected 12 lowercase hex characters"}), 400
+    fields, err = _resolve_deploy_fields(run_id)
+    if err:
+        return jsonify({"error": err}), 404
+    workspace = _workspace_path(run_id)
+    if not os.path.isfile(os.path.join(workspace, "Dockerfile")):
+        return jsonify({"error": f"Workspace {run_id} has no Dockerfile — the build has not finished successfully; re-run build"}), 404
+    template_path = os.path.join(os.path.dirname(__file__), "templates", "deploy_template.yaml")
+    app_yaml = _deployer.render_yaml(template_path=template_path, **fields)
+    try:
+        data = _deploy_kit.build_kit(run_id, workspace, fields, app_yaml, _bdcfg.load().aws_region)
+    except _deploy_kit.KitError as e:
+        return jsonify({"error": f"Cannot build deploy kit: {e}"}), 400
+    return Response(data, mimetype="application/zip", headers={
+        "Content-Disposition": f'attachment; filename="deploy-kit-{run_id}.zip"',
+        "Cache-Control": "no-store",
+    })
 
 
 @app.route("/settings")
```

### 8.2 Contract

| Condition | Status | Body |
|---|---|---|
| `run` missing, empty, or not `^[0-9a-f]{12}$` | 400 | `{"error": "Invalid run id: expected 12 lowercase hex characters"}` |
| workspace dir missing | 404 | `{"error": "Workspace not found: <run_id>"}` (from `_resolve_deploy_fields`) |
| `_package.yaml` missing | 404 | `{"error": "Workspace <run_id> missing _package.yaml — re-run build"}` |
| `Dockerfile` missing (build not finished/failed) | 404 | `{"error": "Workspace <run_id> has no Dockerfile — the build has not finished successfully; re-run build"}` |
| any value fails 5.2 | 400 | `{"error": "Cannot build deploy kit: unsafe value for <field>: <repr>"}` |
| success | 200 | ZIP bytes, headers per criterion 1 |

The route path deliberately has **no `.zip` suffix**. The course nginx has a `location ~* \.(js|css|...)$` static block, and an extension-less path stays on the `/architect/` proxy location. The filename comes from `Content-Disposition`. Exceptions from `parse_build_package` on a corrupt `_package.yaml` propagate as 500, the same as `deploy_page`; `/build/start` already rejects unparsable packages, so this cannot happen for real runs.

## 9. UI

### 9.1 `architect/static/build.js`: append to the end of `addDeployLink()` (after `grid.appendChild(link);`)

The kit box is created only in `addDeployLink()`, so it inherits the existing guards (`deploy-link` already present means return; `failedComponentIds().length > 0` means return) and appears on both the socket path and the polling path. Do not add a `download` attribute: if the SSO gate session has expired, the browser should navigate to the login page instead of saving it as a file. Do not add the string "Continue to Deploy" anywhere (an existing test pins its count to 1).

### 9.2 `architect/templates/build.html`: cache-bust bump to `?v=20261201a`

### 9.3 `architect/templates/deploy.html`: insert the note between the header row and the editor grid

`{{ pfx }}` is the server-side URL prefix (`/architect` on the instance, `""` locally), matching how `build.js` uses `window.PFX`. `urlencode` is the Jinja filter.

```diff
--- a/architect/static/build.js
+++ b/architect/static/build.js
@@ -83,6 +83,21 @@
   link.textContent = "Continue to Deploy →";
   link.style.cssText = "display:inline-block;margin-top:1rem;color:#60a5fa;font-weight:600;";
   grid.appendChild(link);
+  const kitBox = document.createElement("div");
+  kitBox.id = "deploy-kit-box";
+  kitBox.style.cssText = "margin-top:.75rem;padding:.75rem 1rem;background:#1e293b;border:1px solid #fbbf24;border-radius:8px;";
+  const kitLink = document.createElement("a");
+  kitLink.id = "deploy-kit-link";
+  kitLink.href = `${window.PFX || ""}/deploy/kit?run=${encodeURIComponent(runId)}`;
+  kitLink.textContent = "Download laptop deploy kit";
+  kitLink.style.cssText = "display:inline-block;color:#fbbf24;font-weight:700;font-size:1rem;";
+  const kitHelp = document.createElement("p");
+  kitHelp.id = "deploy-kit-help";
+  kitHelp.textContent = "The course server cannot push to ECR or the cluster. Download this kit and run it from your laptop.";
+  kitHelp.style.cssText = "margin:.4rem 0 0;font-size:.8rem;color:#cbd5e1;";
+  kitBox.appendChild(kitLink);
+  kitBox.appendChild(kitHelp);
+  grid.appendChild(kitBox);
 }
 
 socket.on("build:complete", (p) => {
--- a/architect/templates/build.html
+++ b/architect/templates/build.html
@@ -55,5 +55,5 @@
   window.PACKAGE_PATH = {{ (package or "") | tojson }};
   window.PFX = {{ pfx | tojson }};
 </script>
-<script src="{{ pfx }}/static/build.js?v=20261105c"></script>
+<script src="{{ pfx }}/static/build.js?v=20261201a"></script>
 {% endblock %}
--- a/architect/templates/deploy.html
+++ b/architect/templates/deploy.html
@@ -34,6 +34,12 @@
     </div>
   </div>
 
+  <div id="deploy-kit-note" style="margin-bottom: 24px; padding: 14px 18px; background: #1e293b; border: 1px solid #fbbf24; border-radius: 10px;">
+    <a id="deploy-kit-link" href="{{ pfx }}/deploy/kit?run={{ run_id | urlencode }}"
+       style="color: #fbbf24; font-weight: 700; font-size: 15px; text-decoration: none;">Download laptop deploy kit</a>
+    <p style="margin: 6px 0 0; font-size: 13px; color: #cbd5e1;">The course server cannot push to ECR or the cluster. Download this kit and run it from your laptop.</p>
+  </div>
+
   <div style="display: grid; grid-template-columns: 1fr 360px; gap: 24px;">
     <!-- Left: Monaco YAML editor + action bar -->
     <div>
```

## 10. Tests

### 10.1 `architect/tests/test_deploy_kit.py` (create verbatim)

The fixture follows the existing convention in `test_secret_env_deploy.py`: a fake workspace under `tmp_path/architect/workspaces/<run>`, `os.path.dirname` monkeypatched for `webapp.__file__` only, and `_bdcfg.load` returning `BuildDeployConfig()` defaults. It also copies the real `deploy_template.yaml` into the fake root, because both `deploy_page` and the kit route resolve the template path through the patched `dirname`. `deploy_kit.py` resolves its own templates from its real `__file__` at import time and needs no copy. The generated script is never executed; only `bash -n` runs (skipped if bash is absent). The synthetic sentinel `KIT_SENTINEL_NOT_A_SECRET_7f3e` is not key-shaped and proves that `.env` and `_package.yaml` contents never reach the ZIP.

```python
"""Laptop deploy kit: GET /deploy/kit, script/README generation, UI links.

The generated script is NEVER executed here; only `bash -n` (syntax check) is run on it.
"""
import io
import json
import os
import re
import shutil
import subprocess
import zipfile

import pytest
import yaml

from architect import deploy_kit
from architect import webapp as _webapp
from architect.build_deploy_config import BuildDeployConfig
from architect.deployer import render_yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ARCH = os.path.dirname(HERE)
TEMPLATE = os.path.join(ARCH, "templates", "deploy_template.yaml")

RUN = "abc123def456"
TOP = f"deploy-kit-{RUN}/"
SENTINEL = "KIT_SENTINEL_NOT_A_SECRET_7f3e"
CERT_ARN = "arn:aws:acm:us-east-1:650127479436:certificate/18d4217b-cfa1-4420-8710-269e7cf37f36"
HELP = "The course server cannot push to ECR or the cluster. Download this kit and run it from your laptop."
IMAGE = "650127479436.dkr.ecr.us-east-1.amazonaws.com/architect-builds/app:abc123"
PKG = (
    f"# {SENTINEL}\n"
    "metadata:\n  name: svc\n  total_components: 0\n  total_waves: 0\n  max_parallelism: 1\n"
    "spec:\n  tech_stack:\n    - \"Language: JavaScript (ES2022)\"\n"
    "    - \"Secret env var: MY_SERVICE_KEY (read it)\"\ndag: {}\n"
)
KEY_SHAPED = re.compile(
    rb"sk-ant-[A-Za-z0-9_-]+|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16}"
    rb"|(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])"
)


@pytest.fixture
def kit_ws(tmp_path, monkeypatch):
    root = tmp_path / "architect"
    ws = root / "workspaces" / RUN
    (ws / "src" / "__pycache__").mkdir(parents=True)
    (root / "templates").mkdir()
    shutil.copy(TEMPLATE, root / "templates" / "deploy_template.yaml")
    (ws / "src" / "app-server.js").write_text("app.get('/healthz', h);\napp.listen(3000);\n")
    (ws / "src" / "__pycache__" / "app.cpython-311.pyc").write_bytes(b"\x00pyc")
    (ws / "src" / "stale.pyc").write_bytes(b"\x00pyc")
    (ws / "Dockerfile").write_text("FROM node:20-alpine\n")
    (ws / "package.json").write_text("{}\n")
    (ws / ".env.example").write_text("MY_SERVICE_KEY=\n")
    (ws / ".env").write_text(f"MY_SERVICE_KEY={SENTINEL}\n")
    (ws / "_status.json").write_text('{"complete": true}')
    (ws / "_package.yaml").write_text(PKG)
    real_dirname = os.path.dirname
    monkeypatch.setattr(
        "architect.webapp.os.path.dirname",
        lambda p: str(root) if p == _webapp.__file__ else real_dirname(p),
    )
    monkeypatch.setattr("architect.webapp._bdcfg.load", lambda *a, **kw: BuildDeployConfig())
    _webapp.app.config["TESTING"] = True
    return ws


def _get(url):
    with _webapp.app.test_client() as c:
        return c.get(url)


def _kit_zip():
    r = _get(f"/deploy/kit?run={RUN}")
    assert r.status_code == 200
    return zipfile.ZipFile(io.BytesIO(r.data))


def _deploy_page_yaml():
    r = _get(f"/deploy?run={RUN}")
    assert r.status_code == 200
    m = re.search(r"window\.DEFAULT_RENDERED_YAML = (.*?);\n", r.get_data(as_text=True))
    return json.loads(m.group(1))


def _values(secret_env=(), region="us-east-1", **overrides):
    fields = {
        "name": "svc-abc123",
        "namespace": "training",
        "image": IMAGE,
        "port": 3000,
        "host": "svc-abc123-training.tools.fubotv.net",
        "healthcheck_path": "/healthz",
        "secret_env": list(secret_env),
    }
    fields.update(overrides)
    app_yaml = render_yaml(TEMPLATE, **fields)
    return deploy_kit.kit_values(RUN, fields, app_yaml, region)


def _call_lines(script):
    return [ln for ln in script.splitlines() if ln.startswith("ensure_secret ")]


# ---- route ----

def test_kit_route_returns_zip_attachment(kit_ws):
    r = _get(f"/deploy/kit?run={RUN}")
    assert r.status_code == 200
    assert r.mimetype == "application/zip"
    assert r.headers["Content-Disposition"] == f'attachment; filename="deploy-kit-{RUN}.zip"'
    assert r.headers["Cache-Control"] == "no-store"


def test_kit_zip_member_names_exact(kit_ws):
    names = sorted(_kit_zip().namelist())
    assert names == sorted(TOP + n for n in [
        "README.txt", "app.yaml", "deploy-from-laptop.sh",
        "ws/.env.example", "ws/Dockerfile", "ws/package.json", "ws/src/app-server.js",
    ])
    assert all(n.startswith(TOP) and ".." not in n.split("/") for n in names)


def test_kit_app_yaml_equals_deploy_page_yaml(kit_ws):
    kit_yaml = _kit_zip().read(TOP + "app.yaml").decode()
    assert kit_yaml == _deploy_page_yaml()


def test_kit_app_yaml_has_ingress_tls_certificate(kit_ws):
    kit_yaml = _kit_zip().read(TOP + "app.yaml").decode()
    assert f"    tls:\n      certificateArn: {CERT_ARN}" in kit_yaml
    assert yaml.safe_load(kit_yaml)["spec"]["ingress"]["tls"]["certificateArn"] == CERT_ARN


def test_kit_script_has_run_values(kit_ws):
    script = _kit_zip().read(TOP + "deploy-from-laptop.sh").decode()
    assert script.startswith("#!/usr/bin/env bash\n")
    for line in [
        "export AWS_PROFILE=fubo-tools\n",
        "REGION=us-east-1\n",
        "REGISTRY=650127479436.dkr.ecr.us-east-1.amazonaws.com\n",
        "REPO=architect-builds/app\n",
        "TAG=abc123\n",
        "CTX=vat-dev\n",
        "NS=training\n",
        "NAME=svc-abc123\n",
        "HOST=svc-abc123-training.tools.fubotv.net\n",
        "HEALTH_PATH=/healthz\n",
    ]:
        assert line in script
    assert _call_lines(script) == ["ensure_secret MY_SERVICE_KEY svc-abc123-my-service"]
    assert "@@" not in script
    assert "certificateArn" not in script


def test_kit_file_modes(kit_ws):
    for info in _kit_zip().infolist():
        mode = (info.external_attr >> 16) & 0o777
        if info.filename == TOP + "deploy-from-laptop.sh":
            assert mode == 0o755
        else:
            assert mode == 0o644, info.filename


def test_kit_excludes_status_pycache_package_and_env(kit_ws):
    z = _kit_zip()
    names = z.namelist()
    assert not any(n.endswith("_status.json") for n in names)
    assert not any(n.endswith("_package.yaml") for n in names)
    assert not any("__pycache__" in n or n.endswith(".pyc") for n in names)
    assert TOP + "ws/.env" not in names
    for n in names:
        assert SENTINEL.encode() not in z.read(n), n


def test_kit_readme_has_prereqs_and_rollback(kit_ws):
    readme = _kit_zip().read(TOP + "README.txt").decode()
    for needle in [
        "VPN",
        "Docker",
        "aws sso login --profile fubo-tools",
        "./deploy-from-laptop.sh",
        "MY_SERVICE_KEY -> Kubernetes Secret svc-abc123-my-service",
        "https://svc-abc123-training.tools.fubotv.net/",
        "AWS_PROFILE=fubo-tools kubectl --context vat-dev delete -f app.yaml",
        "AWS_PROFILE=fubo-tools kubectl --context vat-dev -n training delete secret svc-abc123-my-service",
    ]:
        assert needle in readme
    assert "@@" not in readme


def test_kit_has_no_key_shaped_strings(kit_ws):
    z = _kit_zip()
    for n in z.namelist():
        assert KEY_SHAPED.search(z.read(n)) is None, n


@pytest.mark.parametrize("query", [
    "", "?run=", "?run=abc", "?run=ABC123DEF456", "?run=..%2F..%2Fetcpa",
    "?run=abc123def4567", "?run=abc123def45g",
])
def test_kit_rejects_bad_run_id(kit_ws, query):
    r = _get("/deploy/kit" + query)
    assert r.status_code == 400
    assert r.get_json() == {"error": "Invalid run id: expected 12 lowercase hex characters"}


def test_kit_missing_workspace_404(kit_ws):
    r = _get("/deploy/kit?run=0123456789ab")
    assert r.status_code == 404
    assert r.get_json()["error"] == "Workspace not found: 0123456789ab"


def test_kit_missing_package_yaml_404(kit_ws):
    (kit_ws / "_package.yaml").unlink()
    r = _get(f"/deploy/kit?run={RUN}")
    assert r.status_code == 404
    assert "missing _package.yaml" in r.get_json()["error"]


def test_kit_missing_dockerfile_404(kit_ws):
    (kit_ws / "Dockerfile").unlink()
    r = _get(f"/deploy/kit?run={RUN}")
    assert r.status_code == 404
    assert "has no Dockerfile" in r.get_json()["error"]


def test_kit_unsafe_field_returns_400(kit_ws, monkeypatch):
    bad = {
        "name": "evil$(id)", "namespace": "training", "image": IMAGE, "port": 3000,
        "host": "svc-abc123-training.tools.fubotv.net", "healthcheck_path": "/healthz",
        "secret_env": [],
    }
    monkeypatch.setattr("architect.webapp._resolve_deploy_fields", lambda rid: (bad, None))
    r = _get(f"/deploy/kit?run={RUN}")
    assert r.status_code == 400
    assert r.get_json()["error"].startswith("Cannot build deploy kit: unsafe value for name")


def test_deploy_page_shows_kit_link(kit_ws):
    html = _get(f"/deploy?run={RUN}").get_data(as_text=True)
    assert 'id="deploy-kit-note"' in html
    assert f'href="{_webapp.URL_PREFIX}/deploy/kit?run={RUN}"' in html
    assert HELP in html


# ---- script / README generation ----

def test_rendered_template_has_ingress_tls_certificate():
    out = render_yaml(TEMPLATE, name="svc-abc123", namespace="training", image=IMAGE, port=3000,
                      host="svc-abc123-training.tools.fubotv.net", healthcheck_path="/healthz")
    assert "  ingress:\n    enabled: true\n" in out
    assert f"    tls:\n      certificateArn: {CERT_ARN}" in out
    assert yaml.safe_load(out)["spec"]["ingress"]["tls"] == {"certificateArn": CERT_ARN}


def test_script_zero_secret_env_vars():
    script = deploy_kit.render_script(_values())
    assert _call_lines(script) == []
    assert "== Kubernetes secrets" not in script
    assert "SECRET_STEPS" not in script
    assert "ensure_secret() {" in script
    assert "@@" not in script


def test_script_one_secret_env_var():
    script = deploy_kit.render_script(_values(["OPENWEATHER_API_KEY"]))
    assert _call_lines(script) == ["ensure_secret OPENWEATHER_API_KEY svc-abc123-openweather"]
    assert script.count("== Kubernetes secrets in namespace $NS") == 1
    assert "@@" not in script


def test_script_two_secret_env_vars():
    script = deploy_kit.render_script(_values(["FOO_KEY", "FOO_TOKEN"]))
    assert _call_lines(script) == [
        "ensure_secret FOO_KEY svc-abc123-foo",
        "ensure_secret FOO_TOKEN svc-abc123-foo-token",
    ]
    assert script.count("== Kubernetes secrets in namespace $NS") == 1
    assert "@@" not in script


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash not installed")
@pytest.mark.parametrize("secret_env", [[], ["OPENWEATHER_API_KEY"], ["FOO_KEY", "FOO_TOKEN"]])
def test_script_bash_syntax(tmp_path, secret_env):
    path = tmp_path / "deploy-from-laptop.sh"
    path.write_text(deploy_kit.render_script(_values(secret_env)))
    cp = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
    assert cp.returncode == 0, cp.stderr
    assert cp.stderr == ""


@pytest.mark.parametrize("overrides,region,field", [
    ({"name": "x; rm -rf ~"}, "us-east-1", "name"),
    ({"namespace": "training$(id)"}, "us-east-1", "namespace"),
    ({"host": "h.example.com;id"}, "us-east-1", "host"),
    ({"image": IMAGE + ";id"}, "us-east-1", "tag"),
    ({"image": "evil$(id)/app:abc123"}, "us-east-1", "registry"),
    ({}, "us-east-1`id`", "region"),
    ({"secret_env": ["A$(id)"]}, "us-east-1", "secret env var"),
])
def test_injection_rejected(overrides, region, field):
    with pytest.raises(deploy_kit.KitError, match=re.escape(f"unsafe value for {field}:")):
        _values(region=region, **overrides)


def test_injected_secret_name_rejected():
    fields = {
        "name": "svc-abc123", "namespace": "training", "image": IMAGE, "port": 3000,
        "host": "svc-abc123-training.tools.fubotv.net", "healthcheck_path": "/healthz",
        "secret_env": ["MY_SERVICE_KEY"],
    }
    app_yaml = render_yaml(TEMPLATE, **fields).replace(
        "name: svc-abc123-my-service", "name: s$(id)")
    with pytest.raises(deploy_kit.KitError, match=re.escape("unsafe value for secret name:")):
        deploy_kit.kit_values(RUN, fields, app_yaml, "us-east-1")


def test_health_path_with_tilde_is_quoted():
    script = deploy_kit.render_script(_values(healthcheck_path="/a~b"))
    assert "HEALTH_PATH='/a~b'\n" in script


def test_unsafe_health_path_falls_back_to_root():
    script = deploy_kit.render_script(_values(healthcheck_path="/users/:id"))
    assert "HEALTH_PATH=/\n" in script


def test_script_reads_secret_hidden_and_never_echoes():
    script = deploy_kit.render_script(_values(["OPENWEATHER_API_KEY"]))
    assert "IFS= read -rs value || true" in script
    assert "unset value" in script
    assert "set -x" not in script
    assert re.search(r"(echo|printf)[^\n]*\$value\b", script) is None
    assert re.search(r"(echo|printf)[^\n]*\$\{value\}", script) is None


def test_readme_zero_secrets_says_no_key():
    readme = deploy_kit.render_readme(_values())
    assert "This app declares no secret env vars, so the script never asks for a key." in readme
    assert "No secret env vars are declared, so this step is skipped." in readme
    assert "delete secret" not in readme
    assert "@@" not in readme


# ---- UI ----

def _read(rel):
    with open(os.path.join(ARCH, rel)) as f:
        return f.read()


def test_build_js_kit_link_inside_add_deploy_link():
    js = _read("static/build.js")
    start = js.index("function addDeployLink")
    fn = js[start:js.index("socket.on", start)]
    assert 'kitLink.id = "deploy-kit-link"' in fn
    assert 'kitLink.href = `${window.PFX || ""}/deploy/kit?run=${encodeURIComponent(runId)}`;' in fn
    assert '"Download laptop deploy kit"' in fn
    assert HELP in fn
    assert fn.index('grid.appendChild(link)') < fn.index('grid.appendChild(kitBox)')
    assert "build.js?v=20261201a" in _read("templates/build.html")


def test_deploy_html_kit_note():
    html = _read("templates/deploy.html")
    assert 'id="deploy-kit-note"' in html
    assert 'id="deploy-kit-link" href="{{ pfx }}/deploy/kit?run={{ run_id | urlencode }}"' in html
    assert ">Download laptop deploy kit</a>" in html
    assert HELP in html
    assert html.index('id="deploy-kit-note"') < html.index('id="editor"')
    assert "deploy.js?v=20261130a" in html
```

Test inventory (42 collected items):

| Group | Tests | Count |
|---|---|---|
| Route | `test_kit_route_returns_zip_attachment`, `test_kit_zip_member_names_exact`, `test_kit_app_yaml_equals_deploy_page_yaml`, `test_kit_app_yaml_has_ingress_tls_certificate`, `test_kit_script_has_run_values`, `test_kit_file_modes`, `test_kit_excludes_status_pycache_package_and_env`, `test_kit_readme_has_prereqs_and_rollback`, `test_kit_has_no_key_shaped_strings` | 9 |
| Route | `test_kit_rejects_bad_run_id` x7 params | 7 |
| Route | `test_kit_missing_workspace_404`, `test_kit_missing_package_yaml_404`, `test_kit_missing_dockerfile_404`, `test_kit_unsafe_field_returns_400`, `test_deploy_page_shows_kit_link` | 5 |
| Generation | `test_rendered_template_has_ingress_tls_certificate`, `test_script_zero_secret_env_vars`, `test_script_one_secret_env_var`, `test_script_two_secret_env_vars` | 4 |
| Generation | `test_script_bash_syntax` x3 params (0/1/2 secrets) | 3 |
| Generation | `test_injection_rejected` x7 params, `test_injected_secret_name_rejected` | 8 |
| Generation | `test_health_path_with_tilde_is_quoted`, `test_unsafe_health_path_falls_back_to_root`, `test_script_reads_secret_hidden_and_never_echoes`, `test_readme_zero_secrets_says_no_key` | 4 |
| UI | `test_build_js_kit_link_inside_add_deploy_link`, `test_deploy_html_kit_note` | 2 |
| | **Total** | **42** |

### 10.2 `architect/tests/test_student_path.py`

Change only the build.html cache-bust assertion. The test count is unchanged.

```diff
--- a/architect/tests/test_student_path.py
+++ b/architect/tests/test_student_path.py
@@ -59,7 +59,7 @@
 
 
 def test_templates_cache_bust_scripts():
-    assert "?v=20261105c" in _read("templates/build.html")
+    assert "?v=20261201a" in _read("templates/build.html")
     assert "?v=20261130a" in _read("templates/deploy.html")
 
 
```

### 10.3 Expected results

- `python3 -m pytest architect/tests/test_deploy_kit.py -q`: `42 passed`
- `python3 -m pytest architect/tests -q`: `462 passed, 2 failed` (baseline 420 passed + 2 known failures; +42 new). The only failures are `architect/tests/test_analyzer.py::TestAmbiguityDetection::test_detects_simple` and `::test_detects_etc`.
- If bash is absent, the 3 `test_script_bash_syntax` items report as skipped (459 passed, 3 skipped). The course hosts and the author's Mac have bash.

## 11. Live verification plan (after shipping)

Ship only these files to the course instance (`i-0ce74e74a6d36f20b`, behind the ALB/SSO gate):

- `architect/deploy_kit.py`
- `architect/webapp.py`
- `architect/templates/deploy_kit.sh.tmpl`
- `architect/templates/deploy_kit_readme.txt.tmpl`
- `architect/templates/deploy.html`
- `architect/templates/build.html`
- `architect/static/build.js`

Tests do not need to ship. Use the established ship method (rsync excluding `workspaces/`, `__pycache__/`, `.provider_config.json`, `.build_deploy_config.json`, `analytics.db`, `test_results.json`, or the SSM equivalent). Then run `sudo systemctl restart llm-architect.service && systemctl is-active llm-architect.service` and expect `active`.

Checks (record each PASS/FAIL with timestamp):

1. **Build page link.** Run a build to a green "Build complete". Below "Continue to Deploy →", "Download laptop deploy kit" and the help line are visible. Hovering the link shows `https://llm-course.tools.fubotv.net/architect/deploy/kit?run=<RUN_ID>`. Hard-reload first if `build.js?v=20261201a` is not loaded (check the Network tab).
2. **Deploy page note.** Open `/architect/deploy?run=<RUN_ID>`. The note appears above the editor. The three on-server buttons still render and behave as before.
3. **Download.** Click the link (behind the gate). `deploy-kit-<RUN_ID>.zip` downloads. Also open `/architect/deploy/kit?run=bad` and expect the 400 JSON error.
4. **Unpack.** Unzip into a new, empty directory, e.g. `mkdir ~/kitcheck && cd ~/kitcheck && unzip -q ~/Downloads/deploy-kit-<RUN_ID>.zip && ls -l deploy-kit-<RUN_ID>/`. Expect `deploy-from-laptop.sh` as `-rwxr-xr-x`, and `README.txt`, `app.yaml`, `ws/`.
5. **Syntax only.** Run `bash -n deploy-kit-<RUN_ID>/deploy-from-laptop.sh`; expect exit 0 and no output. Do not execute the script as part of verification.
6. **YAML parity.** On the Deploy page, in the DevTools console, run `copy(window.DEFAULT_RENDERED_YAML)`. Then in a terminal, `pbpaste > page.yaml && diff page.yaml deploy-kit-<RUN_ID>/app.yaml`. Expect no output, and confirm `grep -n certificateArn deploy-kit-<RUN_ID>/app.yaml` shows the ACM ARN under `ingress.tls`.
7. **No secrets.** All of these should print nothing:
   - `ls -a deploy-kit-<RUN_ID>/ws | grep -E '^(_status\.json|_package\.yaml|\.env)$'`
   - `find deploy-kit-<RUN_ID> -name __pycache__ -o -name '*.pyc'`
   - `grep -rEn 'sk-ant-|AKIA[0-9A-Z]{16}|(^|[^0-9a-f])[0-9a-f]{32}([^0-9a-f]|$)' deploy-kit-<RUN_ID>`
8. **Script values.** `head -20 deploy-kit-<RUN_ID>/deploy-from-laptop.sh` shows the run's `TAG=<run_id[:6]>`, `NAME=<slug>-<run_short>`, `HOST=...`, and one `ensure_secret <ENV> <secret>` line per declared secret env var (`grep '^ensure_secret ' ...`).
9. (User-run, optional end-to-end.) On the VPN, after `aws sso login --profile fubo-tools`, the user runs `./deploy-from-laptop.sh`, types the key at the hidden prompt, and confirms `UP: https://<host>/`. Roll back with the two README commands.

## 12. Security invariants (reviewer checklist)

- No secret value enters the server, the ZIP, the README, or the terminal output. The only secret handling is client-side `read -rs` into a function-local variable, which is then unset. The value passes as a `kubectl --from-literal` argument, identical to the proven reference flow (briefly visible in the laptop's process list; accepted).
- No server-side execution of any kit content; the route only reads files and builds bytes in memory.
- Path traversal is impossible: there is no user-supplied path. The run id is regex-whitelisted before any filesystem access by the new route, archive names are derived from a non-following walk under a fixed prefix, and symlinks are skipped.
- Shell injection: whitelist plus `shlex.quote` on every substituted token; covered by 8 injection tests and the 400-route test.

## 13. Notes (pre-existing, not changed by this work)

- `deploy_page`, `/build/status`, `/deploy/image-build` and `_workspace_path` do not validate `run` (path-shaped values reach `os.path.join`). `_workspace_path` has no validation, so the new route adds its own `RUN_ID_RE` check. Consider hardening separately.
- `deploy_page` duplicates `_resolve_deploy_fields` instead of calling it; the kit uses `_resolve_deploy_fields`, and `test_kit_app_yaml_equals_deploy_page_yaml` fails if the two ever diverge.
- The suite rewrites the tracked `architect/test_results.json` on every run.

## 14. Open questions (only the user can answer; none block implementation)

1. **Learner access.** The script needs each learner's `fubo-tools` SSO role to push to ECR repo `architect-builds/app`, and to get/create Secrets and Applications in namespace `training` via context `vat-dev`. The pending training deploy-role request suggests learners may not have this yet. Is access in place for learners, or is the kit instructor-only until it is? (Platform access is out of scope here.)
2. **Kube context setup.** Learners without a `vat-dev` context get "Ask your instructor for the cluster setup step." Should the README instead carry the exact `aws eks update-kubeconfig --name <cluster> --alias vat-dev --profile fubo-tools` command? If so, what is the cluster name?
3. **Changing a key on a running app.** Pods read secrets only at start, so the README says to roll back and re-run. If the Application controller's Deployment name is known (e.g. equal to the Application name), the script could `kubectl rollout restart` instead. Is it?
