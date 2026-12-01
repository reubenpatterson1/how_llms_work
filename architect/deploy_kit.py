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
_HEALTH_PATH_RE = re.compile(r"/[A-Za-z0-9._~/%:@!$&()*+,;=-]*")

_EXCLUDED_DIRS = {"__pycache__"}
_EXCLUDED_TOP_LEVEL_FILES = {"_status.json", "_package.yaml"}
_EXCLUDED_FILES = {".env", ".npmrc", ".netrc"}
_EXCLUDED_SUFFIXES = (".pyc", ".pem", ".key", ".p12", ".pfx")
_EXCLUDED_PREFIXES = ("id_rsa",)
MAX_WORKSPACE_BYTES = 5 * 1024 * 1024
_HEX_RUN_RE = re.compile(rb"[0-9a-fA-F]{32,}")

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


class KitTooLarge(KitError):
    """The workspace is too large to ship in a deploy kit."""


def _check(field: str, value, rx, max_len: int) -> str:
    if not isinstance(value, str) or len(value) > max_len or not rx.fullmatch(value):
        raise KitError(f"unsafe value for {field}: {value!r}")
    return value


def _load_app_yaml(app_yaml: str) -> dict:
    """Parse app.yaml, requiring exactly one YAML document."""
    try:
        docs = list(yaml.safe_load_all(app_yaml))
    except yaml.YAMLError as e:
        raise KitError(f"app.yaml is not valid YAML: {e}")
    if len(docs) != 1:
        raise KitError(f"app.yaml is not valid YAML: expected exactly one document, found {len(docs)}")
    return docs[0] if isinstance(docs[0], dict) else {}


def validate_app_yaml(app_yaml: str, fields: dict) -> None:
    """Raise KitError unless app.yaml is the single Application document the script expects."""
    doc = _load_app_yaml(app_yaml)
    meta = doc.get("metadata") or {}
    spec = doc.get("spec") or {}
    if doc.get("kind") != "Application":
        raise KitError("app.yaml kind is not Application")
    if meta.get("name") != fields["name"]:
        raise KitError("app.yaml metadata.name does not match the app name")
    if meta.get("namespace") != fields["namespace"]:
        raise KitError("app.yaml metadata.namespace does not match the namespace")
    if spec.get("image") != fields["image"]:
        raise KitError("app.yaml spec.image does not match the image")


def secret_refs_from_yaml(app_yaml: str) -> list[tuple]:
    """(env var name, Secret name) for every secretKeyRef in spec.env, in YAML order."""
    doc = _load_app_yaml(app_yaml)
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
    if not isinstance(hp, str) or len(hp) > 256 or not _HEALTH_PATH_RE.fullmatch(hp):
        raise KitError(f"unsafe value for healthcheck_path: {hp!r}")
    secret_refs = []
    for env_name, secret_name in secret_refs_from_yaml(app_yaml):
        _check("secret env var", env_name, _ENV_NAME_RE, 128)
        _check("secret name", secret_name, _DNS_LABEL_RE, 63)
        if not secret_name.startswith(fields["name"] + "-"):
            raise KitError(f"unsafe value for secret name: {secret_name!r}")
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
        "health_path": hp,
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
            if fn.startswith(_EXCLUDED_PREFIXES):
                continue
            if fn.startswith(".env.") and fn != ".env.example":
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


def _looks_like_credential(data: bytes) -> bool:
    """True if data has a hex run of 32+ chars that is not exactly a 64-char SHA-256 digest."""
    return any(len(m.group()) != 64 for m in _HEX_RUN_RE.finditer(data))


def build_kit(run_id: str, workspace: str, fields: dict, app_yaml: str, region: str) -> bytes:
    values = kit_values(run_id, fields, app_yaml, region)
    validate_app_yaml(app_yaml, fields)
    script = render_script(values)
    readme = render_readme(values)
    top = f"deploy-kit-{run_id}/"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        _zip_add(zf, top + "README.txt", readme.encode("utf-8"), 0o644)
        _zip_add(zf, top + "app.yaml", app_yaml.encode("utf-8"), 0o644)
        _zip_add(zf, top + "deploy-from-laptop.sh", script.encode("utf-8"), 0o755)
        total = 0
        for full, arcname in workspace_entries(workspace):
            with open(full, "rb") as f:
                content = f.read()
            total += len(content)
            if total > MAX_WORKSPACE_BYTES:
                raise KitTooLarge("The workspace is larger than 5 MiB and cannot be packaged as a deploy kit")
            try:
                content.decode("utf-8")
            except UnicodeDecodeError:
                pass
            else:
                if _looks_like_credential(content):
                    raise KitError(
                        f"A file in the workspace looks like it contains a credential: {arcname[len('ws/'):]}"
                    )
            _zip_add(zf, top + arcname, content, 0o644)
    return buf.getvalue()
