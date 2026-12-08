"""Deploy stage: YAML render, image build/push, kubectl apply, ingress poll."""

import os
import re
import socket
import subprocess
import sys
import time
import warnings

import requests
import urllib3


_SECRET_SUFFIX_RE = re.compile(
    r"_(?:api_key|apikey|key|token|secret|password|passwd|pwd|appid|credentials?)$"
)


def _dns_part(s: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9-]", "-", s.lower())).strip("-")


def _secret_env_block(name: str, secret_env) -> str:
    if not secret_env:
        return ""
    block = "  env:\n"
    used: set[str] = set()
    for n in secret_env:
        low = n.lower()
        suffix = _dns_part(_SECRET_SUFFIX_RE.sub("", low))
        if not suffix or suffix in used:
            suffix = _dns_part(low) or "secret"
        suffix = _dns_part(suffix[: max(1, 62 - len(name))])
        used.add(suffix)
        block += (
            f"    - name: {n}\n"
            f"      valueFrom:\n"
            f"        secretKeyRef:\n"
            f"          name: {name}-{suffix}\n"
            f"          key: {n}\n"
            f"          optional: true\n"
        )
    return block


def render_yaml_text(
    template: str,
    name: str,
    namespace: str,
    image: str,
    port: int,
    host: str,
    healthcheck_path: str,
    secret_env=(),
) -> str:
    if not healthcheck_path:
        raise ValueError(
            "healthcheck_path is required — must be derived from the generated app, "
            "not defaulted (see spec §6 step 1)"
        )
    block = _secret_env_block(name, secret_env)
    template = template.replace("{{secret_env}}\n", block).replace(
        "{{secret_env}}", block[:-1] if block.endswith("\n") else block
    )
    return (
        template
        .replace("{{name}}", name)
        .replace("{{namespace}}", namespace)
        .replace("{{image}}", image)
        .replace("{{port}}", str(port))
        .replace("{{host}}", host)
        .replace("{{healthcheck_path}}", healthcheck_path)
    )


def render_yaml(
    template_path: str,
    name: str,
    namespace: str,
    image: str,
    port: int,
    host: str,
    healthcheck_path: str,
    secret_env=(),
) -> str:
    with open(template_path, "r") as f:
        template = f.read()
    return render_yaml_text(
        template=template,
        name=name,
        namespace=namespace,
        image=image,
        port=port,
        host=host,
        healthcheck_path=healthcheck_path,
        secret_env=secret_env,
    )


_GET_ROUTE_RE = re.compile(r"""\.get\(\s*['"]([^'"]+)['"]""")
_LISTEN_RE = re.compile(r"""\.listen\(\s*(\d+)""")
_HEALTH_PRIORITY = ["/healthz", "/health", "/readyz", "/ready", "/ping", "/"]


def _scan_files(workspace: str) -> list[str]:
    src = os.path.join(workspace, "src")
    if not os.path.isdir(src):
        return []
    files = []
    for root, _, names in os.walk(src):
        for n in names:
            files.append(os.path.join(root, n))
    return files


def derive_healthcheck_path(workspace: str) -> str | None:
    found_routes: set[str] = set()
    for fp in _scan_files(workspace):
        try:
            text = open(fp, "r").read()
        except (OSError, UnicodeDecodeError):
            continue
        for m in _GET_ROUTE_RE.finditer(text):
            found_routes.add(m.group(1))
    if not found_routes:
        return None
    for candidate in _HEALTH_PRIORITY:
        if candidate in found_routes:
            return candidate
    # No priority match — return any route, prefer shortest
    return sorted(found_routes, key=len)[0]


def derive_port(workspace: str) -> int | None:
    for fp in _scan_files(workspace):
        try:
            text = open(fp, "r").read()
        except (OSError, UnicodeDecodeError):
            continue
        m = _LISTEN_RE.search(text)
        if m:
            return int(m.group(1))
    return None


class DeployError(Exception):
    """Generic deploy step failure."""


class EcrAuthError(DeployError):
    """ECR docker login is missing or expired."""


_ECR_AUTH_MARKERS = ("no basic auth credentials", "denied: User", "401 Unauthorized", "authorization token has expired")

# docker build/push of fresh layers can take minutes; bound them so a stuck daemon
# cannot pin a background job forever.
_DOCKER_TIMEOUT_S = 900
_ECR_LOGIN_TIMEOUT_S = 60


def docker_build(image_tag: str, workspace: str, platform: str = "linux/amd64") -> str:
    # Pin platform so Mac (arm64) hosts produce amd64 images for the fubo cluster.
    # Caught in Phase 4 smoke test 2026-05-05: pod entered ImagePullBackOff with
    # "no match for platform in manifest" because docker on Apple Silicon defaulted to arm64.
    try:
        cp = subprocess.run(
            ["docker", "build", "--platform", platform, "-t", image_tag, workspace],
            capture_output=True,
            text=True,
            timeout=_DOCKER_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        raise DeployError(f"docker build timed out after {_DOCKER_TIMEOUT_S}s") from None
    if cp.returncode != 0:
        raise DeployError(f"docker build failed: {cp.stderr.strip() or cp.stdout.strip()}")
    return cp.stdout


def _extract_repo_name(image_tag: str, registry: str) -> str | None:
    """Extract the ECR repo path from a full image tag.
    e.g. '650127479436.dkr.ecr.us-east-1.amazonaws.com/architect-builds/foo:abc'
         → 'architect-builds/foo'
    """
    if not image_tag.startswith(registry + "/"):
        return None
    rest = image_tag[len(registry) + 1:]
    return rest.split(":", 1)[0]


def ensure_ecr_repository(image_tag: str, region: str, registry: str) -> str:
    """Create the ECR repository for image_tag if it doesn't exist.

    Returns the repo name. Raises DeployError if AWS CLI fails for non-NotFound reasons.
    """
    repo = _extract_repo_name(image_tag, registry)
    if not repo:
        return ""  # not an ECR image; skip
    describe = subprocess.run(
        ["aws", "ecr", "describe-repositories", "--region", region, "--repository-names", repo],
        capture_output=True, text=True,
    )
    if describe.returncode == 0:
        return repo  # already exists
    if "RepositoryNotFoundException" not in (describe.stderr or "") + (describe.stdout or ""):
        raise DeployError(
            f"aws ecr describe-repositories failed (non-NotFound): {describe.stderr.strip() or describe.stdout.strip()}"
        )
    create = subprocess.run(
        ["aws", "ecr", "create-repository", "--region", region, "--repository-name", repo],
        capture_output=True, text=True,
    )
    if create.returncode != 0:
        raise DeployError(
            f"aws ecr create-repository {repo} failed: {create.stderr.strip() or create.stdout.strip()}"
        )
    return repo


def ecr_login(region: str, registry: str) -> None:
    """Refresh this host's docker login to ECR (tokens expire after 12 hours).

    Runs `aws ecr get-login-password` and feeds its output to
    `docker login --password-stdin` through stdin. The token is never logged,
    returned, or included in an exception message.
    """
    try:
        pw = subprocess.run(
            ["aws", "ecr", "get-login-password", "--region", region],
            capture_output=True,
            text=True,
            timeout=_ECR_LOGIN_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        raise DeployError(f"aws ecr get-login-password timed out after {_ECR_LOGIN_TIMEOUT_S}s") from None
    except OSError as e:
        raise DeployError(f"aws ecr get-login-password could not run: {e.__class__.__name__}") from None
    if pw.returncode != 0:
        detail = (pw.stderr or "").strip() or f"exit code {pw.returncode}"
        raise DeployError(f"aws ecr get-login-password failed: {detail}")
    token = (pw.stdout or "").strip()
    if not token:
        raise DeployError("aws ecr get-login-password returned an empty token")
    try:
        login = subprocess.run(
            ["docker", "login", "--username", "AWS", "--password-stdin", registry],
            input=token,
            capture_output=True,
            text=True,
            timeout=_ECR_LOGIN_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        raise DeployError(f"docker login timed out after {_ECR_LOGIN_TIMEOUT_S}s") from None
    except OSError as e:
        raise DeployError(f"docker login could not run: {e.__class__.__name__}") from None
    if login.returncode != 0:
        detail = (login.stderr or "").replace(token, "[REDACTED]").strip() or f"exit code {login.returncode}"
        raise DeployError(f"docker login to {registry} failed: {detail}")


def docker_push(image_tag: str, region: str, registry: str) -> str:
    # Refresh the ECR login first: nothing else renews the 12-hour token on the server.
    # A failure is ignored so a host that is already logged in (e.g. a developer laptop)
    # still pushes; docker push then surfaces the real error.
    try:
        ecr_login(region, registry)
    except DeployError as e:
        print(f"[Deployer] ECR login failed: {e}", file=sys.stderr)

    # Auto-create the ECR repo if it doesn't exist yet.
    # First deploy of any new spec lands here — failing on missing repo is unfriendly.
    try:
        ensure_ecr_repository(image_tag, region, registry)
    except DeployError:
        # If we can't create (e.g. IAM policy), let docker push surface the real error
        pass

    try:
        cp = subprocess.run(
            ["docker", "push", image_tag],
            capture_output=True,
            text=True,
            timeout=_DOCKER_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        raise DeployError(f"docker push timed out after {_DOCKER_TIMEOUT_S}s") from None
    if cp.returncode != 0:
        stderr = cp.stderr or ""
        if any(marker in stderr for marker in _ECR_AUTH_MARKERS):
            raise EcrAuthError(
                f"ECR auth missing or expired. Run: "
                f"aws ecr get-login-password --region {region} | "
                f"docker login --username AWS --password-stdin {registry}\n\n"
                f"Original error: {stderr.strip()}"
            )
        raise DeployError(f"docker push failed: {stderr.strip()}")
    return cp.stdout


def kubectl_apply(yaml_path: str) -> str:
    cp = subprocess.run(
        ["kubectl", "apply", "-f", yaml_path],
        capture_output=True,
        text=True,
    )
    if cp.returncode != 0:
        raise DeployError(f"kubectl apply failed: {cp.stderr.strip() or cp.stdout.strip()}")
    return cp.stdout


class IngressTimeout(DeployError):
    """Ingress did not become ready within the deadline."""


def poll_ingress(url: str, timeout_s: int = 120, interval_s: int = 5) -> float:
    started = time.time()
    while True:
        try:
            r = requests.get(url, timeout=5, allow_redirects=False)
            if r.status_code in (200, 302):
                return time.time() - started
        except requests.RequestException:
            pass
        if time.time() - started >= timeout_s:
            raise IngressTimeout(f"{url} did not become ready within {timeout_s}s")
        time.sleep(interval_s)


def _ingress_address(name: str, namespace: str) -> tuple:
    """(load balancer hostname or '', error text or '') for the ingress."""
    try:
        cp = subprocess.run(
            ["kubectl", "get", "ingress", name, "-n", namespace, "-o",
             "jsonpath={.status.loadBalancer.ingress[0].hostname}"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "", str(exc)[:200]
    except Exception as exc:
        return "", str(exc)[:200]
    if cp.returncode != 0:
        return "", cp.stderr.strip()[:200]
    return cp.stdout.strip(), ""


def poll_ingress_via_alb(name: str, namespace: str, host: str, healthcheck_path: str,
                         timeout_s: int = 300, interval_s: int = 5) -> float:
    started = time.time()
    alb_ok = False
    last_err = ""
    while True:
        addr, err = _ingress_address(name, namespace)
        if err:
            last_err = err
        if addr:
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", urllib3.exceptions.InsecureRequestWarning)
                    r = requests.get(f"https://{addr}{healthcheck_path}", headers={"Host": host},
                                     timeout=5, allow_redirects=False, verify=False)
                if r.status_code in (200, 302):
                    alb_ok = True
            except requests.RequestException:
                pass
        else:
            try:
                r = requests.get(f"https://{host}{healthcheck_path}", timeout=5, allow_redirects=False)
                if r.status_code in (200, 302):
                    return time.time() - started
            except requests.RequestException:
                pass
        if alb_ok:
            try:
                socket.getaddrinfo(host, 443)
                return time.time() - started
            except socket.gaierror:
                pass
        if time.time() - started >= timeout_s:
            msg = (f"https://{host}{healthcheck_path} did not become ready within {timeout_s}s "
                   f"(checked through the load balancer)")
            if alb_ok:
                msg += f"; the app is up but DNS for {host} had not appeared yet, wait a minute and retry"
            if last_err:
                msg += f"; kubectl said: {last_err}"
            raise IngressTimeout(msg)
        time.sleep(interval_s)
