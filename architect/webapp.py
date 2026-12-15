"""Flask web application for the Architecture Agent.

Production-level dashboard with:
- Real-time channel resolution visualization
- Chat-based intake interface
- Multi-provider LLM analysis (Ollama, OpenAI, Anthropic) with regex fallback
- Dense specification generation and export
- Vague vs Dense comparison view
- Provider settings configuration
"""

import json
import os
import re
import threading
import time
import traceback
import uuid
import yaml
from flask import Flask, render_template, request, jsonify, session, Response, redirect
from flask_socketio import SocketIO, emit

from .channels import ChannelRegistry
from .intake import IntakeEngine
from .spec_generator import SpecGenerator
from .llm_judge import (
    LLMJudge, ProviderConfig, ProviderType, ProjectPhase,
    PROVIDER_DEFAULTS, AVAILABLE_MODELS, PROJECT_PHASE_LABELS,
    PHASE_CHANNEL_WEIGHTS,
)
from .comparator import Comparator
from .mock_llm import MockLLM
from .decomposer import run_decompose_programmatic
from .spec_parser import parse_markdown_to_registry, parse_markdown_summary, parse_density_score
from .analytics import record_event, get_dashboard_data, get_module_locks, set_module_lock
from . import builder as _builder
from . import deployer as _deployer
from . import build_deploy_config as _bdcfg
from . import deploy_kit as _deploy_kit
from . import publish_kit as _publish_kit

# Quality weight per phase: higher = more forgiving of unfilled sub-dimensions
# PoC: mostly quality-based (don't penalize missing subs)
# MVP: blended (some completeness expected)
# Pre-Prod: completeness-based (everything matters)
PHASE_QUALITY_WEIGHT = {
    ProjectPhase.POC: 0.7,
    ProjectPhase.MVP: 0.3,
    ProjectPhase.PREPROD: 0.0,
}

app = Flask(__name__,
            template_folder=os.path.join(os.path.dirname(__file__), "templates"),
            static_folder=os.path.join(os.path.dirname(__file__), "static"))

# URL prefix for reverse-proxy deployments (e.g. /architect behind nginx)
URL_PREFIX = os.environ.get("URL_PREFIX", "")

@app.context_processor
def inject_url_prefix():
    return {"pfx": URL_PREFIX}
app.secret_key = os.environ.get("FLASK_SECRET", "arch-agent-dev-key-change-in-prod")
socketio = SocketIO(app, cors_allowed_origins="*")
from .ask_relay import bp as _ask_relay_bp
app.register_blueprint(_ask_relay_bp)

# ── Config persistence ──
_CONFIG_PATH = os.path.join(os.path.dirname(__file__), ".provider_config.json")

def _load_config() -> ProviderConfig:
    """Load provider config from disk, falling back to defaults."""
    if os.path.exists(_CONFIG_PATH):
        try:
            with open(_CONFIG_PATH, "r") as f:
                data = json.load(f)
            print(f"[Config] Loaded saved config: {data.get('type')}:{data.get('model')}", flush=True)
            return ProviderConfig.from_dict(data)
        except (json.JSONDecodeError, KeyError, ValueError) as e:
            print(f"[Config] Failed to load saved config: {e}", flush=True)
    return ProviderConfig(
        type=ProviderType.OLLAMA,
        model="llama3.2",
        base_url="http://localhost:11434",
        temperature=0.1,
        max_tokens=2048,
        timeout=120,
    )

def _save_config(config: ProviderConfig):
    """Persist provider config to disk."""
    data = {
        "type": config.type.value,
        "model": config.model,
        "api_key": config.api_key,  # Stored locally only
        "base_url": config.base_url,
        "temperature": config.temperature,
        "max_tokens": config.max_tokens,
        "timeout": config.timeout,
    }
    try:
        with open(_CONFIG_PATH, "w") as f:
            json.dump(data, f, indent=2)
    except OSError as e:
        print(f"[Config] Failed to save config: {e}", flush=True)

# ── Global provider config (shared across sessions) ──
_global_config: ProviderConfig = _load_config()

# ── Session state management ──
_sessions: dict[str, dict] = {}


def _get_state(sid: str) -> dict:
    """Get or create session state."""
    if sid not in _sessions:
        registry = ChannelRegistry()
        engine = IntakeEngine(registry)
        engine.set_llm_config(_global_config)
        phase = ProjectPhase.MVP  # Default phase
        judge = LLMJudge(registry, config=_global_config, phase=phase)
        # Set phase-aware completion on engine
        engine.threshold = judge.completion_threshold
        engine.set_critical_channels(judge.critical_channels)
        engine.set_quality_weight(PHASE_QUALITY_WEIGHT.get(phase, 0.0))
        _sessions[sid] = {
            "registry": registry,
            "engine": engine,
            "judge": judge,
            "phase": phase,
            "history": [],
            "created": time.time(),
        }
    return _sessions[sid]


def _reset_state(sid: str):
    """Reset session state for a fresh intake."""
    if sid in _sessions:
        del _sessions[sid]


# in-memory, per process: requires a single server process
_SEND_JOB_TTL_S = 1800
_send_jobs: dict[str, dict] = {}
_send_running_by_sid: dict[str, str] = {}
_send_jobs_lock = threading.Lock()


def _purge_send_jobs():
    """Drop finished jobs older than the TTL. Caller must hold _send_jobs_lock."""
    cutoff = time.time() - _SEND_JOB_TTL_S
    for jid in [j for j, rec in _send_jobs.items()
                if rec["state"] != "running" and rec["finished"] is not None and rec["finished"] < cutoff]:
        del _send_jobs[jid]


def _run_send_job(job_id: str, sid: str, msg: str):
    result = None
    error = None
    try:
        result = _process_send(sid, msg)
    except Exception as e:
        traceback.print_exc()
        error = f"{type(e).__name__}: {e}"
    with _send_jobs_lock:
        rec = _send_jobs.get(job_id)
        if rec is not None and rec["state"] != "cancelled":
            if error is None:
                rec["state"] = "done"
                rec["result"] = result
            else:
                rec["state"] = "error"
                rec["error"] = error
            rec["finished"] = time.time()
        if _send_running_by_sid.get(sid) == job_id:
            _send_running_by_sid.pop(sid, None)


def _update_all_judges():
    """Push the global config to all active session judges and engines."""
    for sid, state in _sessions.items():
        state["judge"].set_config(_global_config)
        state["engine"].set_llm_config(_global_config)


# ── Routes ──

@app.route("/")
def index():
    return render_template("dashboard.html")


@app.route("/intake")
def intake_page():
    return render_template("intake.html")


@app.route("/comparison")
def comparison_page():
    return render_template("comparison.html")


@app.route("/spec")
def spec_page():
    return render_template("spec.html")


@app.route("/decompose")
def decompose_page():
    return render_template("decompose.html")


@app.get("/build")
def build_page():
    # package query param is optional now — user can also upload via the page UI
    package = request.args.get("package", "")
    return render_template("build.html", package=package)


@app.post("/build/start")
def build_start():
    body = request.get_json(silent=True) or {}
    package = body.get("package")
    package_text = body.get("package_text")
    if not package and not package_text:
        return jsonify({"error": "Missing 'package' (path) or 'package_text' (content)"}), 400

    run_id = uuid.uuid4().hex[:12]
    workspace = os.path.join(
        os.path.dirname(__file__), "workspaces", f"{run_id}"
    )
    os.makedirs(workspace, exist_ok=True)

    # Persist the package YAML into the workspace so /deploy can re-read spec_slug
    # for resource naming without needing the user to pass the package path again.
    workspace_pkg = os.path.join(workspace, "_package.yaml")
    if package_text:
        with open(workspace_pkg, "w") as f:
            f.write(package_text)
        package_path = workspace_pkg
    else:
        import shutil as _shutil
        _shutil.copyfile(package, workspace_pkg)
        package_path = package

    try:
        _builder.parse_build_package(package_path)
    except Exception as e:
        import shutil as _shutil
        _shutil.rmtree(workspace, ignore_errors=True)
        if isinstance(e, ValueError):
            return jsonify({"error": str(e)}), 400
        return jsonify({"error": f"Invalid build package: {e}"}), 400

    cfg = _bdcfg.load()
    ollama = _builder.OllamaClient(base_url=cfg.ollama_base_url, model=cfg.ollama_model)

    # Persist build events to _status.json so a polling client can replay them.
    # Socket.IO emits from background tasks proved unreliable behind nginx; polling
    # the status file is robust through any HTTP proxy / async-mode combination.
    status_file = os.path.join(workspace, "_status.json")
    status_state = {"events": [], "complete": False, "fatal": None, "run_id": run_id}
    with open(status_file, "w") as f:
        import json as _json
        _json.dump(status_state, f)

    def emit_event(event, payload):
        merged = {**payload, "run_id": run_id}
        status_state["events"].append({"event": event, "payload": merged})
        if event == "build:complete":
            status_state["complete"] = True
        elif event == "build:fatal":
            status_state["fatal"] = payload.get("error")
        try:
            with open(status_file, "w") as sf:
                import json as _json
                _json.dump(status_state, sf)
        except OSError:
            pass
        # Best-effort socket.io broadcast for clients that have it working
        try:
            socketio.emit(event, merged)
        except Exception:
            pass

    def task():
        try:
            _builder.run_build(
                package_path=package_path,
                workspace=workspace,
                ollama=ollama,
                emit=emit_event,
            )
        except Exception as e:
            emit_event("build:fatal", {"error": str(e)})

    socketio.start_background_task(task)
    return jsonify({"run_id": run_id, "workspace": workspace})


@app.get("/build/status")
def build_status():
    """Polling endpoint: returns the current event log + complete/fatal state for a run."""
    run_id = request.args.get("run")
    if not run_id:
        return jsonify({"error": "Missing 'run' query param"}), 400
    workspace = os.path.join(os.path.dirname(__file__), "workspaces", run_id)
    status_file = os.path.join(workspace, "_status.json")
    if not os.path.exists(status_file):
        # Build hasn't started writing yet, or workspace doesn't exist
        return jsonify({"events": [], "complete": False, "fatal": None, "run_id": run_id})
    try:
        import json as _json
        with open(status_file) as f:
            return jsonify(_json.load(f))
    except (OSError, _json.JSONDecodeError):
        # Race: status file mid-write; client should retry
        return jsonify({"events": [], "complete": False, "fatal": None, "run_id": run_id, "_retry": True})


def _workspace_path(run_id: str) -> str:
    return os.path.join(os.path.dirname(__file__), "workspaces", run_id)


@app.get("/deploy")
def deploy_page():
    run_id = request.args.get("run")
    if not run_id:
        return ("Missing required query param: run", 400)
    workspace = os.path.join(os.path.dirname(__file__), "workspaces", run_id)
    if not os.path.isdir(workspace):
        return (f"Workspace not found: {run_id}", 404)

    # Resolve resource name: <spec_slug>-<run_short>
    # Why: ensures cluster Application name, ECR tag, and ingress host are unique per run AND per user,
    # so two people building the same spec don't overwrite each other's deploys (see plan note + spec §6 step 1).
    # The package path was passed at build time and persisted in the workspace as `_package.yaml`.
    pkg_path = os.path.join(workspace, "_package.yaml")
    if not os.path.exists(pkg_path):
        return (f"Workspace {run_id} missing _package.yaml — re-run build", 404)
    package = _builder.parse_build_package(pkg_path)
    secret_env = package.secret_env or _builder.read_credential_names(os.path.join(workspace, "src"))
    run_short = run_id[:6]
    resource_name = f"{package.spec_slug}-{run_short}"  # e.g. "hello-world-abc123"

    cfg = _bdcfg.load()
    healthcheck_path = _deployer.derive_healthcheck_path(workspace) or "/"
    port = _deployer.derive_port(workspace) or 3000
    # ECR repo is shared across all builds (cfg.ecr_shared_repo_slug); only the tag is
    # per-run. resource_name/host above stay spec_slug-based, preserving per-user isolation.
    image = f"{cfg.ecr_registry}/{cfg.ecr_repository_prefix}/{cfg.ecr_shared_repo_slug}:{run_short}"
    host = f"{resource_name}-{cfg.default_namespace}.tools.fubotv.net"

    template_path = os.path.join(os.path.dirname(__file__), "templates", "deploy_template.yaml")
    rendered = _deployer.render_yaml(
        template_path=template_path,
        name=resource_name,
        namespace=cfg.default_namespace,
        image=image,
        port=port,
        host=host,
        healthcheck_path=healthcheck_path,
        secret_env=secret_env,
    )
    publish_name = _publish_kit.app_name_for_run(run_id)
    return render_template(
        "deploy.html", run_id=run_id, rendered_yaml=rendered, host=host, image=image,
        publish_name=publish_name, publish_host=f"{publish_name}{_publish_kit.HOST_SUFFIX}",
        repo_url=_publish_kit.REPO_URL,
    )


def _resolve_deploy_fields(run_id: str):
    """Shared derivation of resource_name, image, host, port, healthcheck_path
    used by both GET /deploy and POST /deploy/render."""
    workspace = os.path.join(os.path.dirname(__file__), "workspaces", run_id)
    if not os.path.isdir(workspace):
        return None, f"Workspace not found: {run_id}"
    pkg_path = os.path.join(workspace, "_package.yaml")
    if not os.path.exists(pkg_path):
        return None, f"Workspace {run_id} missing _package.yaml — re-run build"
    package = _builder.parse_build_package(pkg_path)
    secret_env = package.secret_env or _builder.read_credential_names(os.path.join(workspace, "src"))
    run_short = run_id[:6]
    resource_name = f"{package.spec_slug}-{run_short}"
    cfg = _bdcfg.load()
    return {
        "name": resource_name,
        "namespace": cfg.default_namespace,
        # Shared ECR repo, per-run-unique tag — see cfg.ecr_shared_repo_slug.
        "image": f"{cfg.ecr_registry}/{cfg.ecr_repository_prefix}/{cfg.ecr_shared_repo_slug}:{run_short}",
        "port": _deployer.derive_port(workspace) or 3000,
        "host": f"{resource_name}-{cfg.default_namespace}.tools.fubotv.net",
        "healthcheck_path": _deployer.derive_healthcheck_path(workspace) or "/",
        "secret_env": secret_env,
    }, None


@app.post("/deploy/render")
def deploy_render():
    body = request.get_json(silent=True) or {}
    run_id = body.get("run_id")
    template_text = body.get("template_text")
    if not run_id or not template_text:
        return jsonify({"error": "Missing 'run_id' or 'template_text'"}), 400
    fields, err = _resolve_deploy_fields(run_id)
    if err:
        return jsonify({"error": err}), 404
    try:
        rendered = _deployer.render_yaml_text(template=template_text, **fields)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    resp = {"yaml": rendered, "host": fields["host"]}
    if fields.get("secret_env") and "{{secret_env}}" not in template_text:
        resp["warnings"] = ["The template has no {{secret_env}} placeholder; "
                            "credential env vars were not injected"]
    return jsonify(resp)


# Image build/push run as background jobs: a push of fresh layers outlasts the 60s
# proxy idle timeout, so the client polls GET /deploy/job/<id> instead of waiting.
# in-memory, per process: requires a single server process
_DEPLOY_JOB_TTL_S = 3600
_deploy_jobs: dict[str, dict] = {}
_deploy_jobs_lock = threading.Lock()


def _purge_deploy_jobs():
    """Drop finished jobs older than the TTL. Caller must hold _deploy_jobs_lock."""
    cutoff = time.time() - _DEPLOY_JOB_TTL_S
    for jid in [j for j, rec in _deploy_jobs.items()
                if rec["state"] != "running" and rec["finished"] is not None and rec["finished"] < cutoff]:
        del _deploy_jobs[jid]


def _run_deploy_job(job_id: str, fn, args: tuple, kwargs: dict):
    output = None
    error = None
    auth = False
    try:
        output = fn(*args, **kwargs)
    except _deployer.EcrAuthError as e:
        error = str(e)
        auth = True
    except _deployer.DeployError as e:
        error = str(e)
    except Exception as e:
        traceback.print_exc()
        error = f"{type(e).__name__}: {e}"
    with _deploy_jobs_lock:
        rec = _deploy_jobs.get(job_id)
        if rec is not None:
            if error is None:
                rec["state"] = "done"
                rec["output"] = output
            else:
                rec["state"] = "error"
                rec["error"] = error
                rec["auth"] = auth
            rec["finished"] = time.time()


def _start_deploy_job(kind: str, image: str, fn, *args, **kwargs) -> str:
    """Start fn(*args, **kwargs) in a daemon thread and return the job id.
    If a job of the same kind for the same image is still running, return its id instead."""
    with _deploy_jobs_lock:
        _purge_deploy_jobs()
        for rec in _deploy_jobs.values():
            if rec["kind"] == kind and rec["image"] == image and rec["state"] == "running":
                return rec["job_id"]
        job_id = uuid.uuid4().hex
        _deploy_jobs[job_id] = {
            "job_id": job_id, "kind": kind, "image": image, "state": "running",
            "output": None, "error": None, "auth": False,
            "started": time.time(), "finished": None,
        }
    try:
        threading.Thread(target=_run_deploy_job, args=(job_id, fn, args, kwargs), daemon=True).start()
    except Exception:
        traceback.print_exc()
        with _deploy_jobs_lock:
            rec = _deploy_jobs.get(job_id)
            if rec is not None:
                rec["state"] = "error"
                rec["error"] = "could not start the background job"
                rec["auth"] = False
                rec["finished"] = time.time()
    return job_id


def _apply_and_poll(yaml_path: str, host: str, healthcheck_path: str) -> dict:
    """Worker for the apply job: kubectl apply, then wait for the ingress. Always removes yaml_path."""
    try:
        try:
            with open(yaml_path) as f:
                doc = yaml.safe_load(f)
            if not isinstance(doc, dict):
                doc = {}
        except Exception:
            doc = {}
        try:
            name = doc["metadata"]["name"]
            namespace = doc["metadata"].get("namespace") or "training"
            if not isinstance(name, str) or not isinstance(namespace, str):
                name = ""
        except (KeyError, TypeError, AttributeError):
            name = namespace = ""
        k8s_name = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
        apply_out = _deployer.kubectl_apply(yaml_path)
        if name and k8s_name.match(name) and k8s_name.match(namespace):
            elapsed = _deployer.poll_ingress_via_alb(name, namespace, host, healthcheck_path, timeout_s=300)
        else:
            elapsed = _deployer.poll_ingress(f"https://{host}{healthcheck_path}", timeout_s=300)
    finally:
        try:
            os.unlink(yaml_path)
        except OSError:
            pass
    return {"applied": apply_out, "ingress_ready_after_s": elapsed, "url": f"https://{host}/",
            "dns_note": "The app is running. DNS for its address can take a few minutes to appear. If the link does not open yet, wait 2 to 3 minutes and try again; opening it too early can make your computer remember the failure."}


@app.post("/deploy/image-build")
def deploy_image_build():
    body = request.get_json(silent=True) or {}
    run_id = body.get("run_id")
    image = body.get("image")
    if not run_id or not image:
        return jsonify({"error": "Missing run_id or image"}), 400
    ws = _workspace_path(run_id)
    job_id = _start_deploy_job("build", image, _deployer.docker_build, image, ws)
    return jsonify({"job_id": job_id}), 202


@app.post("/deploy/image-push")
def deploy_image_push():
    body = request.get_json(silent=True) or {}
    image = body.get("image")
    if not image:
        return jsonify({"error": "Missing image"}), 400
    cfg = _bdcfg.load()
    job_id = _start_deploy_job("push", image, _deployer.docker_push, image,
                               region=cfg.aws_region, registry=cfg.ecr_registry)
    return jsonify({"job_id": job_id}), 202


@app.get("/deploy/job/<job_id>")
def deploy_job_status(job_id):
    with _deploy_jobs_lock:
        _purge_deploy_jobs()
        rec = _deploy_jobs.get(job_id)
        if rec is None:
            return jsonify({"error": "unknown job"}), 404
        if rec["state"] == "done":
            out = {"state": "done", "output": rec["output"]}
        elif rec["state"] == "error":
            out = {"state": "error", "error": rec["error"], "auth": rec["auth"]}
        else:
            out = {"state": "running"}
    return jsonify(out)


@app.post("/deploy/apply")
def deploy_apply():
    import shutil as _sh
    body = request.get_json(silent=True) or {}
    yaml_text = body.get("yaml")
    host = body.get("host")
    healthcheck_path = body.get("healthcheck_path", "/")
    if (not isinstance(host, str) or not re.fullmatch(r"[a-z0-9-]+-training\.tools\.fubotv\.net", host)
            or not isinstance(healthcheck_path, str)
            or not re.fullmatch(r"/[A-Za-z0-9._~/-]*", healthcheck_path)):
        return jsonify({"error": "invalid host or healthcheck_path"}), 400
    if not yaml_text or not host:
        return jsonify({"error": "Missing yaml or host"}), 400

    # If kubectl isn't on this host (e.g. agent runs on EC2 without cluster auth),
    # return the YAML + a copy-pasteable command so the user can apply from their laptop.
    if not _sh.which("kubectl"):
        return jsonify({
            "kubectl_missing": True,
            "yaml": yaml_text,
            "url": f"https://{host}/",
            "host": host,
            "healthcheck_path": healthcheck_path,
            "instructions": (
                "kubectl is not installed on this server (or you don't have cluster auth here).\n"
                "Run this on a machine that does:\n\n"
                f"cat <<'EOF' | kubectl apply -f -\n{yaml_text}EOF\n\n"
                f"Then poll:  curl https://{host}{healthcheck_path}"
            ),
        })

    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as tf:
        tf.write(yaml_text)
        tf_path = tf.name
    started_before = time.time()
    job_id = _start_deploy_job("apply", host, _apply_and_poll, tf_path, host, healthcheck_path)
    with _deploy_jobs_lock:
        rec = _deploy_jobs.get(job_id)
    if rec and rec["started"] < started_before:
        # Deduped onto an apply that is already running: this call's temp file is unused.
        try:
            os.unlink(tf_path)
        except OSError:
            pass
    return jsonify({"job_id": job_id}), 202


@app.get("/deploy/kit")
def deploy_kit_download():
    """Laptop deploy kit (ZIP). The course server cannot reach ECR or the EKS API, so the
    learner downloads this after a successful build and runs the deploy step locally."""
    run_id = request.args.get("run", "")
    if not _deploy_kit.RUN_ID_RE.fullmatch(run_id):
        return jsonify({"error": "Invalid run id: expected 12 lowercase hex characters"}), 400
    fields, err = _resolve_deploy_fields(run_id)
    if err:
        return jsonify({"error": err}), 404
    workspace = _workspace_path(run_id)
    if not os.path.isfile(os.path.join(workspace, "Dockerfile")):
        return jsonify({"error": f"Workspace {run_id} has no Dockerfile — the build has not finished successfully; re-run build"}), 404
    status_path = os.path.join(workspace, "_status.json")
    if not os.path.isfile(status_path):
        return jsonify({"error": f"Workspace not found: {run_id}"}), 404
    try:
        with open(status_path) as f:
            status = json.load(f)
    except (OSError, ValueError):
        status = None
    events = status.get("events") if isinstance(status, dict) else None
    ok = (
        isinstance(status, dict)
        and status.get("complete") is True
        and not status.get("fatal")
        and not any(isinstance(ev, dict) and ev.get("event") == "build:component:error" for ev in (events or []))
    )
    if not ok:
        return jsonify({"error": "The build did not finish successfully; fix it and re-run the build before downloading the kit"}), 409
    template_path = os.path.join(os.path.dirname(__file__), "templates", "deploy_template.yaml")
    app_yaml = _deployer.render_yaml(template_path=template_path, **fields)
    try:
        data = _deploy_kit.build_kit(run_id, workspace, fields, app_yaml, _bdcfg.load().aws_region)
    except _deploy_kit.KitTooLarge as e:
        return jsonify({"error": f"Cannot build deploy kit: {e}"}), 413
    except _deploy_kit.KitError as e:
        return jsonify({"error": f"Cannot build deploy kit: {e}"}), 400
    return Response(data, mimetype="application/zip", headers={
        "Content-Disposition": f'attachment; filename="deploy-kit-{run_id}.zip"',
        "Cache-Control": "no-store",
    })


def _build_succeeded(workspace: str) -> bool:
    status_path = os.path.join(workspace, "_status.json")
    try:
        if not os.path.isfile(status_path):
            return False
        with open(status_path) as f:
            status = json.load(f)
    except (OSError, ValueError):
        return False
    if not isinstance(status, dict):
        return False
    events = status.get("events")
    return (
        status.get("complete") is True
        and not status.get("fatal")
        and not any(isinstance(ev, dict) and ev.get("event") == "build:component:error" for ev in (events or []))
    )


@app.post("/deploy/publish")
def deploy_publish():
    """Publish zip (apps/<app>/) for a PR to Ops_Training_Repo. The email is validated and
    discarded here: it is never bound, logged, stored or echoed."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "Expected a JSON object with run_id, github_login and email"}), 400
    run_id = body.get("run_id")
    if not isinstance(run_id, str) or not _deploy_kit.RUN_ID_RE.fullmatch(run_id):
        return jsonify({"error": "Invalid run id: expected 12 lowercase hex characters"}), 400
    try:
        login = _publish_kit.normalize_login(body.get("github_login"))
        _publish_kit.normalize_email(body.get("email"))
    except _publish_kit.PublishError as e:
        return jsonify({"error": str(e)}), 400
    fields, err = _resolve_deploy_fields(run_id)
    if err:
        return jsonify({"error": err}), 404
    workspace = _workspace_path(run_id)
    if not os.path.isfile(os.path.join(workspace, "Dockerfile")):
        return jsonify({"error": f"Workspace {run_id} has no Dockerfile — the build has not finished successfully; re-run build"}), 404
    if not _build_succeeded(workspace):
        return jsonify({"error": "The build did not finish successfully; fix it and re-run the build before publishing"}), 409
    try:
        data = _publish_kit.build_publish_zip(
            run_id, workspace, login, fields["port"], fields["healthcheck_path"], fields["secret_env"])
    except _publish_kit.PublishTooLarge as e:
        return jsonify({"error": str(e)}), 413
    except _publish_kit.PublishError as e:
        return jsonify({"error": str(e)}), 400
    return Response(data, mimetype="application/zip", headers={
        "Content-Disposition": f'attachment; filename="publish-{_publish_kit.app_name_for_run(run_id)}.zip"',
        "Cache-Control": "no-store",
    })


@app.route("/settings")
def settings_page():
    if not session.get("settings_auth"):
        return render_template("settings_login.html")
    return render_template("settings.html")


@app.route("/settings/login", methods=["POST"])
def settings_login():
    password = request.form.get("password", "")
    if password == os.environ.get("SETTINGS_PASSWORD", "D0ntChangeMe"):
        session["settings_auth"] = True
        return redirect(URL_PREFIX + "/settings")
    return render_template("settings_login.html", error="Incorrect password")


# ── API endpoints ──

@app.route("/api/status")
def api_status():
    """Return current session status and channel resolutions."""
    sid = request.args.get("sid", session.get("sid", "default"))
    state = _get_state(sid)
    registry = state["registry"]
    judge = state["judge"]

    channels = {}
    for ch_id, ch in registry.channels.items():
        subs = {}
        for sub_id, sub in ch.sub_dimensions.items():
            subs[sub_id] = {
                "name": sub.name,
                "description": sub.description,
                "resolution": round(sub.resolution, 3),
                "constraints": sub.constraints,
            }
        channels[ch_id] = {
            "name": ch.name,
            "description": ch.description,
            "resolution": round(ch.resolution, 3),
            "sub_dimensions": subs,
            "constraints": ch.constraints,
        }

    provider = judge.active_provider
    model = judge.active_model
    status = judge.check_provider()
    available = status.get("available", False)
    provider_error = status.get("error")

    if provider == "regex":
        method_label = "Regex patterns"
    elif available:
        method_label = f"{model}"
    else:
        method_label = f"{provider} (offline)"

    phase = state.get("phase", ProjectPhase.MVP)
    phase_weights = PHASE_CHANNEL_WEIGHTS.get(phase, {})
    critical = phase_weights.get("critical", None)

    return jsonify({
        "density_score": round(registry.overall_density_score(critical, PHASE_QUALITY_WEIGHT.get(phase, 0.0)), 3),
        "constraint_quality": round(registry.constraint_quality_score(), 3),
        "channels": channels,
        "history_length": len(state["history"]),
        "provider": provider,
        "model": model,
        "provider_available": available,
        "provider_error": provider_error,
        "analysis_method": method_label,
        "is_complete": state["engine"].is_complete(),
        "phase": phase.value,
        "phase_label": PROJECT_PHASE_LABELS.get(phase, phase.value),
        "completion_threshold": judge.completion_threshold,
        "critical_channels": list(phase_weights.get("critical", [])),
        "optional_channels": list(phase_weights.get("optional", [])),
    })


def _process_send(sid: str, user_response: str) -> dict:
    """Run the LLM judge and update session state; returns the result dict."""
    state = _get_state(sid)
    registry = state["registry"]
    engine = state["engine"]
    judge = state["judge"]
    phase = state.get("phase", ProjectPhase.MVP)
    critical = PHASE_CHANNEL_WEIGHTS.get(phase, {}).get("critical", None)

    # Analyze with LLM judge (falls back to regex)
    updates, ambiguities, method = judge.analyze(user_response)

    # Apply updates to registry
    for u in updates:
        registry.update_resolution(u.channel_id, u.sub_dimension, u.resolution, u.constraint)

    # Feed response into engine's context for contextual question generation
    engine._app_description += " " + user_response
    engine._response_count += 1
    engine.capture_secret_name(user_response)
    engine.apply_dismissal_if_needed(user_response)

    # Get next question (uses LLM for context-aware questions when available)
    is_complete = engine.is_complete()
    next_q = None if is_complete else engine._next_question()

    # Build response
    update_list = [{
        "channel": u.channel_id,
        "sub": u.sub_dimension,
        "resolution": round(u.resolution, 3),
        "constraint": u.constraint,
    } for u in updates]

    ambiguity_list = [{
        "text": a.text,
        "channel": a.channel_id,
        "reason": a.reason,
    } for a in ambiguities]

    # Track history
    entry = {
        "role": "user",
        "message": user_response,
        "updates": update_list,
        "ambiguities": ambiguity_list,
        "method": method,
        "density_after": round(registry.overall_density_score(critical, PHASE_QUALITY_WEIGHT.get(phase, 0.0)), 3),
        "timestamp": time.time(),
    }
    state["history"].append(entry)

    if next_q:
        state["history"].append({
            "role": "agent",
            "message": next_q,
            "timestamp": time.time(),
        })

    # Build channel summary for response
    channels_summary = {}
    for ch_id, ch in registry.channels.items():
        channels_summary[ch_id] = {
            "name": ch.name,
            "resolution": round(ch.resolution, 3),
        }

    return {
        "updates": update_list,
        "ambiguities": ambiguity_list,
        "method": method,
        "fallback_reason": judge.last_fallback_reason,
        "next_question": next_q,
        "is_complete": is_complete,
        "density_score": round(registry.overall_density_score(critical, PHASE_QUALITY_WEIGHT.get(phase, 0.0)), 3),
        "constraint_quality": round(registry.constraint_quality_score(), 3),
        "channels": channels_summary,
        "phase": phase.value,
        "completion_threshold": judge.completion_threshold,
   }


@app.route("/api/send", methods=["POST"])
def api_send():
    """Start processing a user response in the background; client polls /api/send/status."""
    data = request.get_json(silent=True) or {}
    user_response = data.get("message", "").strip()
    sid = data.get("sid", session.get("sid", "default"))

    if not user_response:
        return jsonify({"error": "Empty message"}), 400

    _get_state(sid)
    with _send_jobs_lock:
        _purge_send_jobs()
        stale_id = _send_running_by_sid.get(sid)
        if stale_id is not None:
            stale = _send_jobs.get(stale_id)
            if stale is not None and stale["state"] == "running" and stale["started"] < time.time() - 600:
                stale["state"] = "error"
                stale["error"] = "Timed out on the server; please resend."
                stale["finished"] = time.time()
                _send_running_by_sid.pop(sid, None)
        if sid in _send_running_by_sid:
            return jsonify({
                "error": "A response is already being processed for this session",
                "job_id": _send_running_by_sid[sid],
                "sid": sid,
            }), 409
        job_id = uuid.uuid4().hex[:12]
        _send_jobs[job_id] = {
            "job_id": job_id, "sid": sid, "state": "running", "result": None,
            "error": None, "started": time.time(), "finished": None,
        }
        _send_running_by_sid[sid] = job_id
    threading.Thread(target=_run_send_job, args=(job_id, sid, user_response), daemon=True).start()
    return jsonify({"job_id": job_id, "sid": sid}), 202


@app.get("/api/send/status")
def api_send_status():
    job_id = request.args.get("job")
    if not job_id:
        return jsonify({"error": "Missing 'job' query param"}), 400
    with _send_jobs_lock:
        _purge_send_jobs()
        rec = _send_jobs.get(job_id)
        if rec is None:
            return jsonify({
                "state": "error",
                "error": "Job not found (server restarted or job expired). Please resend your answer.",
            }), 404
        out = {
            "job_id": job_id,
            "state": rec["state"],
            "elapsed_s": round((rec["finished"] or time.time()) - rec["started"], 1),
        }
        if rec["state"] == "done":
            out["result"] = rec["result"]
        elif rec["state"] == "error":
            out["error"] = rec["error"]
    return jsonify(out)


@app.route("/api/first-question")
def api_first_question():
    """Get the first intake question."""
    sid = request.args.get("sid", session.get("sid", "default"))
    state = _get_state(sid)
    q = state["engine"].first_question()
    state["history"].append({
        "role": "agent",
        "message": q,
        "timestamp": time.time(),
    })
    return jsonify({"question": q})


@app.route("/api/history")
def api_history():
    """Get conversation history."""
    sid = request.args.get("sid", session.get("sid", "default"))
    state = _get_state(sid)
    return jsonify({"history": state["history"]})


@app.route("/api/reset", methods=["POST"])
def api_reset():
    """Reset the intake session."""
    sid = request.get_json().get("sid", session.get("sid", "default"))
    _reset_state(sid)
    with _send_jobs_lock:
        running_id = _send_running_by_sid.pop(sid, None)
        if running_id is not None and running_id in _send_jobs:
            _send_jobs[running_id]["state"] = "cancelled"
            _send_jobs[running_id]["finished"] = time.time()
    return jsonify({"status": "reset"})


@app.route("/api/phase", methods=["POST"])
def api_set_phase():
    """Set the project phase for the current session."""
    data = request.get_json()
    sid = data.get("sid", session.get("sid", "default"))
    phase_str = data.get("phase", "mvp")

    try:
        phase = ProjectPhase(phase_str)
    except ValueError:
        return jsonify({"error": f"Unknown phase: {phase_str}"}), 400

    state = _get_state(sid)
    state["phase"] = phase
    state["judge"].phase = phase

    # Update the engine's completion threshold and critical channels to match phase
    state["engine"].threshold = state["judge"].completion_threshold
    state["engine"].set_critical_channels(state["judge"].critical_channels)
    state["engine"].set_quality_weight(PHASE_QUALITY_WEIGHT.get(phase, 0.0))

    # Auto-resolve sub-dimensions that are overkill for PoC
    if phase == ProjectPhase.POC:
        state["engine"].auto_resolve_poc_defaults()

    phase_weights = PHASE_CHANNEL_WEIGHTS.get(phase, {})

    return jsonify({
        "phase": phase.value,
        "phase_label": PROJECT_PHASE_LABELS[phase],
        "completion_threshold": state["judge"].completion_threshold,
        "critical_channels": list(phase_weights.get("critical", [])),
        "optional_channels": list(phase_weights.get("optional", [])),
    })


@app.route("/api/phase")
def api_get_phase():
    """Get available phases and current phase."""
    sid = request.args.get("sid", session.get("sid", "default"))
    state = _get_state(sid)
    current = state.get("phase", ProjectPhase.MVP)

    return jsonify({
        "current": current.value,
        "current_label": PROJECT_PHASE_LABELS[current],
        "phases": [
            {
                "value": p.value,
                "label": PROJECT_PHASE_LABELS[p],
                "threshold": {
                    ProjectPhase.POC: 0.6,
                    ProjectPhase.MVP: 0.8,
                    ProjectPhase.PREPROD: 0.85,
                }[p],
                "critical_channels": list(PHASE_CHANNEL_WEIGHTS[p]["critical"]),
                "optional_channels": list(PHASE_CHANNEL_WEIGHTS[p]["optional"]),
            }
            for p in ProjectPhase
        ],
    })


@app.route("/api/spec")
def api_spec():
    """Generate and return the dense architecture specification."""
    sid = request.args.get("sid", session.get("sid", "default"))
    state = _get_state(sid)
    gen = SpecGenerator(state["registry"])
    return jsonify({
        "spec": gen.generate(),
        "density_score": round(gen.density_score(), 3),
        "unresolved": gen.unresolved_summary(),
    })


@app.route("/api/spec/download")
def api_spec_download():
    """Download spec as a text file."""
    sid = request.args.get("sid", session.get("sid", "default"))
    state = _get_state(sid)
    gen = SpecGenerator(state["registry"])
    spec_text = gen.generate()
    return Response(
        spec_text,
        mimetype="text/plain",
        headers={"Content-Disposition": "attachment; filename=architecture-spec.md"},
    )


@app.route("/api/load-spec", methods=["POST"])
def api_load_spec():
    """Replace session registry with one re-hydrated from a spec.md string.

    Body: { sid?, spec_text, phase? }
    """
    body = request.get_json(silent=True) or {}
    spec_text = (body.get("spec_text") or "").strip()
    if not spec_text or len(spec_text) < 50:
        return jsonify({"ok": False, "error": "spec_text is required (min 50 chars)."}), 400

    sid = body.get("sid") or request.args.get("sid") or session.get("sid", "default")
    phase_str = body.get("phase")

    try:
        phase = ProjectPhase(phase_str) if phase_str else _sessions.get(sid, {}).get("phase", ProjectPhase.MVP)
    except ValueError:
        return jsonify({"ok": False, "error": f"Unknown phase: {phase_str}"}), 400

    try:
        registry = parse_markdown_to_registry(spec_text)
    except Exception as e:
        return jsonify({"ok": False, "error": f"Could not parse spec: {e}"}), 400

    engine = IntakeEngine(registry)
    engine.set_llm_config(_global_config)
    judge = LLMJudge(registry, config=_global_config, phase=phase)
    engine.threshold = judge.completion_threshold
    engine.set_critical_channels(judge.critical_channels)
    engine.set_quality_weight(PHASE_QUALITY_WEIGHT.get(phase, 0.0))

    _sessions[sid] = {
        "registry": registry,
        "engine": engine,
        "judge": judge,
        "phase": phase,
        "history": [],
        "created": time.time(),
    }

    summary = parse_markdown_summary(spec_text)
    declared_density = parse_density_score(spec_text)

    return jsonify({
        "ok": True,
        "sid": sid,
        "phase": phase.value,
        "phase_label": PROJECT_PHASE_LABELS.get(phase, phase.value),
        "density_score": registry.overall_density_score(),
        "declared_density_score": declared_density,
        "constraints_loaded": summary["total_constraints"],
        "channels_with_content": summary["channels_with_content"],
        "constraints_per_channel": summary["constraints_per_channel"],
    })


@app.route("/api/decompose", methods=["POST"])
def api_decompose():
    """Run decomposition agent on current session spec or an uploaded spec.

    Body: { phase?, sid?, spec_text? }
    If spec_text is provided, it bypasses the session registry.
    """
    body = request.get_json(silent=True) or {}
    sid = body.get("sid") or request.args.get("sid") or session.get("sid", "default")
    phase = body.get("phase", "mvp")
    uploaded_spec = (body.get("spec_text") or "").strip()

    state = _get_state(sid)
    if uploaded_spec and len(uploaded_spec) >= 50:
        spec_text = uploaded_spec
        registry = parse_markdown_to_registry(spec_text)
        # Keep session registry in sync so /api/spec returns the same spec
        state["registry"] = registry
    else:
        registry = state["registry"]
        gen = SpecGenerator(registry)
        spec_text = gen.generate()

    if phase == "poc":
        lines = registry.channels["tech_stack"].constraints if "tech_stack" in registry.channels else []
        try:
            _builder._detect_language(lines)
        except ValueError as e:
            return jsonify({"ok": False, "error": str(e)}), 400

    try:
        plan = run_decompose_programmatic(spec_text, registry, phase=phase, llm_config=_global_config)
        return jsonify({
            "ok": True,
            "wave_plan": plan.to_dict(),
            "markdown": plan.to_markdown(),
            "build_package": plan.to_build_package(spec_text),
            "metrics": {
                "total_components": plan.metrics.total_components,
                "total_waves": plan.metrics.total_waves,
                "max_parallelism": plan.metrics.max_parallelism,
                "time_savings_percent": round(plan.metrics.time_savings_percent),
                "estimated_sequential_minutes": round(plan.metrics.estimated_sequential_minutes),
                "estimated_parallel_minutes": round(plan.metrics.estimated_parallel_minutes),
                "dependency_depth": plan.metrics.dependency_depth,
            },
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/compare", methods=["POST"])
def api_compare():
    """Run vague vs dense comparison using the configured LLM provider."""
    global _global_config
    data = request.get_json() or {}
    vague_prompt = data.get("vague_prompt", "Build me a task management API with real-time updates")
    iterations = min(int(data.get("iterations", 3)), 5)  # Cap at 5
    sid = data.get("sid", session.get("sid", "default"))
    state = _get_state(sid)

    gen = SpecGenerator(state["registry"])
    dense_spec = gen.generate()

    # Use real LLM if provider is available and not regex
    from .comparator import Comparator, RealLLM
    judge = state["judge"]
    if _global_config.type != ProviderType.REGEX and judge.provider_available:
        comp = Comparator(config=_global_config, iterations=iterations)
    else:
        # Fall back to mock for demo purposes
        from .mock_llm import MockLLM
        comp = Comparator(MockLLM(), iterations=min(iterations, 5))

    results = comp.run(vague_prompt, dense_spec)
    results["spec_used"] = dense_spec[:500] + "..." if len(dense_spec) > 500 else dense_spec
    results["provider"] = _global_config.type.value
    results["model"] = _global_config.model

    return jsonify(results)


# ── Settings API ──

@app.route("/api/settings")
def api_settings():
    """Get current provider configuration."""
    global _global_config
    sid = request.args.get("sid", session.get("sid", "default"))
    state = _get_state(sid)
    judge = state["judge"]

    # Get provider status
    status = judge.check_provider()

    # Get Ollama models if applicable
    ollama_models = []
    if _global_config.type == ProviderType.OLLAMA or True:  # Always check for the UI
        ollama_models = judge.list_ollama_models()

    return jsonify({
        "config": _global_config.to_dict(),
        "provider_status": status,
        "ollama_models": ollama_models,
        "available_providers": [
            {
                "type": "ollama",
                "label": "Ollama (Local)",
                "description": "Run models locally via Ollama. Free, private, no API key needed.",
                "requires_key": False,
                "models": ollama_models or ["gemma3:12b", "llama3.2", "mistral", "codellama"],
            },
            {
                "type": "openai",
                "label": "OpenAI",
                "description": "GPT-4o, GPT-4o-mini via OpenAI API. Requires API key.",
                "requires_key": True,
                "models": AVAILABLE_MODELS[ProviderType.OPENAI],
                "env_key": "OPENAI_API_KEY",
            },
            {
                "type": "anthropic",
                "label": "Anthropic",
                "description": "Claude Sonnet, Haiku via Anthropic API. Requires API key.",
                "requires_key": True,
                "models": AVAILABLE_MODELS[ProviderType.ANTHROPIC],
                "env_key": "ANTHROPIC_API_KEY",
            },
            {
                "type": "regex",
                "label": "Regex (Offline)",
                "description": "Pattern-based analysis. No LLM required. Always available.",
                "requires_key": False,
                "models": ["regex-patterns"],
            },
        ],
    })


@app.route("/api/settings", methods=["POST"])
def api_settings_update():
    """Update provider configuration."""
    if not session.get("settings_auth"):
        return jsonify({"error": "Unauthorized"}), 401
    global _global_config  # noqa: PLW0603
    data = request.get_json()

    provider_type = data.get("type", "ollama")
    model = data.get("model", "")
    api_key = data.get("api_key", "")
    base_url = data.get("base_url", "")
    temperature = float(data.get("temperature", 0.1))
    max_tokens = int(data.get("max_tokens", 2048))
    timeout = int(data.get("timeout", 120))

    # Build config
    try:
        ptype = ProviderType(provider_type)
    except ValueError:
        return jsonify({"error": f"Unknown provider type: {provider_type}"}), 400

    # Use defaults for base_url if not provided
    if not base_url:
        default = PROVIDER_DEFAULTS.get(ptype)
        base_url = default.base_url if default else ""

    # Preserve existing key if masked or empty; fall back to env var
    if not api_key or api_key == "***":
        # Keep the current key if same provider type
        if _global_config.type == ptype and _global_config.api_key:
            api_key = _global_config.api_key
        elif ptype == ProviderType.OPENAI:
            api_key = os.environ.get("OPENAI_API_KEY", "")
        elif ptype == ProviderType.ANTHROPIC:
            api_key = os.environ.get("ANTHROPIC_API_KEY", "")

    new_config = ProviderConfig(
        type=ptype,
        model=model or (PROVIDER_DEFAULTS[ptype].model if ptype in PROVIDER_DEFAULTS else ""),
        api_key=api_key,
        base_url=base_url,
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=timeout,
    )

    _global_config = new_config
    _save_config(new_config)
    _update_all_judges()

    # Check the new provider
    sid = data.get("sid", session.get("sid", "default"))
    state = _get_state(sid)
    status = state["judge"].check_provider()

    return jsonify({
        "config": new_config.to_dict(),
        "provider_status": status,
        "message": f"Provider updated to {ptype.value}:{new_config.model}",
    })


@app.route("/api/settings/test", methods=["POST"])
def api_settings_test():
    """Test the current provider with a sample message."""
    data = request.get_json() or {}
    sid = data.get("sid", session.get("sid", "default"))
    test_message = data.get("message", "TypeScript Express PostgreSQL Redis JWT RBAC")

    state = _get_state(sid)
    judge = state["judge"]

    start = time.time()
    updates, ambiguities, method = judge.analyze(test_message)
    elapsed = time.time() - start

    return jsonify({
        "method": method,
        "updates_count": len(updates),
        "ambiguities_count": len(ambiguities),
        "elapsed_seconds": round(elapsed, 2),
        "updates": [{
            "channel": u.channel_id,
            "sub": u.sub_dimension,
            "resolution": round(u.resolution, 3),
            "constraint": u.constraint,
        } for u in updates[:10]],  # Cap at 10 for display
        "success": len(updates) > 0,
    })


# ── Legacy compatibility ──

@app.route("/api/ollama/status")
def api_ollama_status():
    """Check provider availability (legacy endpoint, now provider-agnostic)."""
    sid = request.args.get("sid", session.get("sid", "default"))
    state = _get_state(sid)
    judge = state["judge"]
    status = judge.check_provider()

    return jsonify({
        "available": status.get("available", False),
        "provider": judge.active_provider,
        "model": judge.active_model,
        "analysis_log": judge.analysis_log,
    })


# ── WebSocket events ──

@socketio.on("connect")
def ws_connect():
    sid = request.sid
    emit("connected", {"sid": sid})


@socketio.on("join")
def on_join(data):
    room = data.get("room")
    if room:
        from flask_socketio import join_room
        join_room(room)


@socketio.on("send_message")
def ws_send_message(data):
    """Process message via WebSocket for real-time updates."""
    user_msg = data.get("message", "").strip()
    sid = data.get("sid", request.sid)

    if not user_msg:
        return

    state = _get_state(sid)
    registry = state["registry"]
    engine = state["engine"]
    judge = state["judge"]
    phase = state.get("phase", ProjectPhase.MVP)
    critical = PHASE_CHANNEL_WEIGHTS.get(phase, {}).get("critical", None)

    updates, ambiguities, method = judge.analyze(user_msg)

    for u in updates:
        registry.update_resolution(u.channel_id, u.sub_dimension, u.resolution, u.constraint)

    is_complete = engine.is_complete()
    next_q = None if is_complete else engine._next_question()

    update_list = [{
        "channel": u.channel_id,
        "sub": u.sub_dimension,
        "resolution": round(u.resolution, 3),
        "constraint": u.constraint,
    } for u in updates]

    channels_data = {}
    for ch_id, ch in registry.channels.items():
        channels_data[ch_id] = {
            "name": ch.name,
            "resolution": round(ch.resolution, 3),
        }

    emit("analysis_result", {
        "updates": update_list,
        "ambiguities": [{"text": a.text, "reason": a.reason} for a in ambiguities],
        "method": method,
        "next_question": next_q,
        "is_complete": is_complete,
        "density_score": round(registry.overall_density_score(critical, PHASE_QUALITY_WEIGHT.get(phase, 0.0)), 3),
        "constraint_quality": round(registry.constraint_quality_score(), 3),
        "channels": channels_data,
    })


# ── Analytics Routes ──

@app.route("/admin")
def admin_page():
    if not session.get("settings_auth"):
        return render_template("settings_login.html")
    return render_template("admin.html")


@app.route("/api/analytics/event", methods=["POST"])
def analytics_event():
    data = request.get_json(silent=True) or {}
    user_id = data.get("user_id", "")
    event_type = data.get("event_type", "")
    if not user_id or not event_type:
        return jsonify({"error": "user_id and event_type required"}), 400
    record_event(
        user_id=user_id,
        event_type=event_type,
        module=data.get("module"),
        data=data.get("data"),
        user_agent=request.headers.get("User-Agent"),
    )
    return jsonify({"ok": True})


@app.route("/api/analytics/dashboard")
def analytics_dashboard():
    if not session.get("settings_auth"):
        return jsonify({"error": "Unauthorized"}), 401
    return jsonify(get_dashboard_data())


@app.route("/api/analytics/locks")
def analytics_locks():
    """Public endpoint — flow-through script checks this to gate access."""
    return jsonify(get_module_locks())


@app.route("/api/analytics/locks", methods=["POST"])
def analytics_set_lock():
    if not session.get("settings_auth"):
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(silent=True) or {}
    module = data.get("module", "")
    locked = data.get("locked", False)
    if module not in [f"part{i}" for i in range(1, 8)]:
        return jsonify({"error": "Invalid module"}), 400
    set_module_lock(module, locked)
    return jsonify({"ok": True, "module": module, "locked": locked})


def run(host="0.0.0.0", port=5001, debug=True):
    """Run the Flask web application."""
    socketio.run(app, host=host, port=port, debug=debug, allow_unsafe_werkzeug=True)


if __name__ == "__main__":
    run()
