# Deploy page: ECR login refresh and async image build/push. Implementation spec

- Date: 2026-12-08
- Worktree: `/Users/reubenpatterson/LLM_Presentation/.worktrees/deploy-push-async` (branch `deploy-push-async`, base `origin/main` 6bb9a45)
- Status: ready to implement. The executor applies sections 5 to 9 exactly as written and makes no design decisions.
- How this spec was checked: every code block in sections 5 to 9 was applied to a scratch copy of `architect/` (from `git archive HEAD`) and the full suite was run. Result: **515 passed, 2 failed**. The 2 failures are the known `test_analyzer.py::TestAmbiguityDetection` ones. Baseline before the change: 482 passed, 2 failed, so the change adds 33 tests. `node --check architect/static/deploy.js` passes. `runJob` was also run in node with a mocked `fetch` for six cases: done, error, 404, client time limit, 400 on POST, and a non-JSON 504 on POST. All six behaved as section 7.3 says.

## 1. Problem

Both problems were seen live on 2026-12-08 on the course EC2 instance, where the service runs as `ec2-user` via `python3 -m architect`.

1. **The ECR login expires.** `deployer.docker_push` assumes the host's Docker is already logged in to ECR. ECR tokens last 12 hours and nothing renews them, so the first push each day fails with `authorization token has expired`.
2. **The push request is cut off by the proxy.** `POST /deploy/image-push` waits for the whole push in a single request. A push of fresh layers (148 MB image) took longer than the shared ALB idle timeout of 60 s. The page stayed on "Pushing…" and never received the result, although the upload kept going. `POST /deploy/image-build` works the same way and has the same risk on a cold build.

## 2. Success criteria (all must hold)

1. `docker_push` runs `aws ecr get-login-password --region <region>`, then `docker login --username AWS --password-stdin <registry>` with the token on stdin, and only then checks the repo and pushes. If the login fails for any reason, the push still runs.
2. The ECR token never appears in an argv, a return value, an exception message or a log line.
3. `docker build` and `docker push` time out after 900 s. A timeout raises `DeployError("docker build timed out after 900s")` or `DeployError("docker push timed out after 900s")`.
4. `POST /deploy/image-build` and `POST /deploy/image-push` return `202 {"job_id": "<32 hex>"}` immediately. `GET /deploy/job/<job_id>` reports the outcome in exactly the shapes listed in section 6.4.
5. If the same kind of job for the same image is already running, the POST returns that job's id and does not start a second job.
6. The Deploy page polls every 2 s and shows the same button states, labels and log lines as before. It adds a `still working…` log line every 30 s and gives up after 20 minutes. It handles a server restart (404 on poll) with a retry state.
7. Nothing changes in `/deploy/apply`, the deploy kit, or any other route.
8. `python3 -m pytest architect/tests -q` reports **515 passed, 2 failed**, and the 2 failures are exactly `architect/tests/test_analyzer.py::TestAmbiguityDetection::test_detects_simple` and `::test_detects_etc`.

## 3. Scope

**In scope:**
- `architect/deployer.py`: new `ecr_login`; timeouts in `docker_build` and `docker_push`; `docker_push` calls `ecr_login`.
- `architect/webapp.py`: the job store; the two POST routes become async; a new GET route.
- `architect/static/deploy.js`: new `runJob` helper; the two button handlers use it.
- `architect/templates/deploy.html`: cache-bust bump.
- Tests (section 9).

**Out of scope. Do not touch:**
- `/deploy/apply`, `/deploy/render`, `/deploy/kit`, `deploy_kit.py`, and the kit templates.
- `kubectl_apply`, `poll_ingress`, `ensure_ecr_repository`, `_ECR_AUTH_MARKERS`, and the `EcrAuthError` message text.
- The `/api/send` job store (`_send_jobs` and related). It is the pattern copied here; do not edit it and do not share it.
- Refresh timers or cron jobs, the ECR lifecycle, kubectl, IAM, nginx or ALB settings, any `ingress.yaml`, `architect/__main__.py` (the eventlet patching), and `scripts/refresh-ec2-ecr-auth.sh`.
- The kit-note text in `deploy.html` that says the course server cannot push to ECR (see Open point 4).

## 4. Files

| File | Change |
|---|---|
| `architect/deployer.py` | add 2 constants, add `ecr_login`, add a timeout to `docker_build`, add the login and a timeout to `docker_push` (section 5) |
| `architect/webapp.py` | replace the bodies of `deploy_image_build` and `deploy_image_push`; add the job store and `deploy_job_status` (section 6) |
| `architect/static/deploy.js` | replace the build and push click handlers and add `runJob` (section 7) |
| `architect/templates/deploy.html` | change `deploy.js?v=20261130a` to `deploy.js?v=20261208a` (section 8) |
| `architect/tests/test_deployer_subprocess.py` | append the new tests (section 9.1); existing tests stay unchanged |
| `architect/tests/test_deploy_jobs.py` | **new** (section 9.2) |
| `architect/tests/test_build_deploy_routes.py` | rewrite 2 tests for the async responses (section 9.3) |
| `architect/tests/test_student_path.py` | update the cache-bust pin (section 9.4) |
| `architect/tests/test_deploy_kit.py` | update the cache-bust pin (section 9.4) |

Nothing else. Running the suite rewrites `architect/test_results.json` (a pre-existing side effect). **Do not commit that file.** Restore it with `git checkout -- architect/test_results.json`.

## 5. `architect/deployer.py`

### 5.1 Constants

Directly below the existing `_ECR_AUTH_MARKERS = (...)` line (line 151), insert one blank line, then:

```python
# docker build/push of fresh layers can take minutes; bound them so a stuck daemon
# cannot pin a background job forever.
_DOCKER_TIMEOUT_S = 900
_ECR_LOGIN_TIMEOUT_S = 60
```

### 5.2 `docker_build`

Keep the signature and the platform comment. Replace this block:

```python
    cp = subprocess.run(
        ["docker", "build", "--platform", platform, "-t", image_tag, workspace],
        capture_output=True,
        text=True,
    )
    if cp.returncode != 0:
        raise DeployError(f"docker build failed: {cp.stderr.strip() or cp.stdout.strip()}")
```

with:

```python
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
```

`return cp.stdout` stays.

### 5.3 New `ecr_login` and the start of `docker_push`

Replace this text, from the `def docker_push` line up to and including the `subprocess.run(["docker", "push", ...])` call:

```python
def docker_push(image_tag: str, region: str, registry: str) -> str:
    # Auto-create the ECR repo if it doesn't exist yet.
    # First deploy of any new spec lands here — failing on missing repo is unfriendly.
    try:
        ensure_ecr_repository(image_tag, region, registry)
    except DeployError:
        # If we can't create (e.g. IAM policy), let docker push surface the real error
        pass

    cp = subprocess.run(
        ["docker", "push", image_tag],
        capture_output=True,
        text=True,
    )
```

with:

```python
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
    if login.returncode != 0:
        detail = (login.stderr or "").replace(token, "[REDACTED]").strip() or f"exit code {login.returncode}"
        raise DeployError(f"docker login to {registry} failed: {detail}")


def docker_push(image_tag: str, region: str, registry: str) -> str:
    # Refresh the ECR login first: nothing else renews the 12-hour token on the server.
    # A failure is ignored so a host that is already logged in (e.g. a developer laptop)
    # still pushes; docker push then surfaces the real error.
    try:
        ecr_login(region, registry)
    except DeployError:
        pass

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
```

The rest of `docker_push` stays byte for byte: the `if cp.returncode != 0:` block with the `_ECR_AUTH_MARKERS` check, the `EcrAuthError` message, the generic `DeployError`, and `return cp.stdout`.

### 5.4 Behaviour contract

| Call | Order of `subprocess.run` calls | Result |
|---|---|---|
| `ecr_login(region, registry)` | 1. `["aws","ecr","get-login-password","--region",region]` (no `input`) 2. `["docker","login","--username","AWS","--password-stdin",registry]` with `input=<token stripped of whitespace>` | returns `None` |
| aws exits non-zero | call 1 only | `DeployError("aws ecr get-login-password failed: <stripped stderr, or 'exit code N' if stderr is empty>")` |
| aws exits 0 with empty or whitespace stdout | call 1 only | `DeployError("aws ecr get-login-password returned an empty token")` |
| docker login exits non-zero | both | `DeployError("docker login to <registry> failed: <stderr with every occurrence of the token replaced by [REDACTED], stripped; or 'exit code N'>")` |
| aws or docker login times out after 60 s | call 1, or both | `DeployError("aws ecr get-login-password timed out after 60s")` or `DeployError("docker login timed out after 60s")`, raised `from None` |
| `docker_push(...)` | `ecr_login` (its calls), then `ensure_ecr_repository` (its calls), then `["docker","push",image_tag]` with `timeout=900` | any `DeployError` from `ecr_login` or `ensure_ecr_repository` is swallowed |
| push stderr contains an `_ECR_AUTH_MARKERS` entry | as above | `EcrAuthError`, same message as today |
| push times out | as above | `DeployError("docker push timed out after 900s")` (type exactly `DeployError`), raised `from None` |
| `docker_build` times out | 1 call, `timeout=900` | `DeployError("docker build timed out after 900s")`, raised `from None` |

All calls pass `capture_output=True, text=True` and never `shell=True`. `from None` drops the `TimeoutExpired` context, so its `output`/`cmd` can never reach a traceback attached to the `DeployError`.

The existing tests in `test_deployer_subprocess.py` pass unchanged. Their single-`return_value` mock makes `aws get-login-password` "fail" with returncode 1. That failure is swallowed, and the push assertions still hold.

## 6. `architect/webapp.py`

### 6.1 Replace the two routes

Replace the whole of `deploy_image_build` and `deploy_image_push`: from the `@app.post("/deploy/image-build")` line through the last line of `deploy_image_push` (`return jsonify({"error": str(e)}), 500`, just before `@app.post("/deploy/apply")`). Use the block below verbatim. It also adds the job store above the routes and the new GET route below them. The imports it needs (`threading`, `time`, `traceback`, `uuid`) are already at the top of `webapp.py`. Add no imports.

```python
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
    threading.Thread(target=_run_deploy_job, args=(job_id, fn, args, kwargs), daemon=True).start()
    return job_id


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
```

### 6.2 Job record (exact keys)

`{"job_id": str (uuid4 hex, 32 chars), "kind": "build" | "push", "image": str, "state": "running" | "done" | "error", "output": str | None, "error": str | None, "auth": bool, "started": float, "finished": float | None}`

### 6.3 Design notes encoded above (do not change)

- **The route binds the function before the thread starts.** The handler passes `_deployer.docker_build` or `_deployer.docker_push` as an object, and the thread calls that object. Tests that monkeypatch `architect.deployer.docker_*` therefore stay deterministic even if the thread outlives the test.
- **Validation and config load happen before any job exists.** The 400 checks and `_bdcfg.load()` run synchronously in the handler, so a 400 never creates a job.
- **Dedupe key is (`kind`, `image`) among running jobs.** A build and a push of the same image are separate jobs. When a job finishes, the next POST for that key starts a new job (this is how retry works).
- **Exception mapping.** `EcrAuthError` gives `auth: true`. Any other `DeployError` gives `auth: false` and the error text `str(e)`. Any other exception gives `auth: false`, the error text `"<TypeName>: <message>"`, and a traceback on the server log. This matches `_run_send_job`.
- **No server-side expiry of running jobs.** Every subprocess the job calls is bounded (60 s per login call, 900 s for build and push), except `ensure_ecr_repository`'s `aws` calls (see Open point 3).
- **Lifetime.** Records live in memory for one process. A restart loses them, and the GET then returns 404 (the client handles this). Finished records are purged 3600 s after `finished`. The purge runs on every POST and GET.

### 6.4 HTTP contract

| Request | Status | Body |
|---|---|---|
| `POST /deploy/image-build` `{"run_id", "image"}` (both truthy) | 202 | `{"job_id": "<32 hex>"}`: a new id, or the id of the running build job for the same image |
| `POST /deploy/image-build` with `run_id` or `image` missing or empty | 400 | `{"error": "Missing run_id or image"}` |
| `POST /deploy/image-push` `{"image"}` | 202 | `{"job_id": "<32 hex>"}`: a new id, or the id of the running push job for the same image |
| `POST /deploy/image-push` with `image` missing or empty | 400 | `{"error": "Missing image"}` |
| `GET /deploy/job/<id>`, job running | 200 | `{"state": "running"}` |
| `GET /deploy/job/<id>`, job done | 200 | `{"state": "done", "output": "<stdout of docker build or push>"}` |
| `GET /deploy/job/<id>`, job failed | 200 | `{"state": "error", "error": "<message>", "auth": true \| false}` |
| `GET /deploy/job/<id>`, id unknown or purged | 404 | `{"error": "unknown job"}` |

The POST routes no longer return 200, 401 or 500. Outcomes, including ECR auth failures, are reported only through the GET.

## 7. `architect/static/deploy.js`

### 7.1 Replace the build and push handlers

Replace the whole `buildBtn.addEventListener("click", ...)` block and the whole `pushBtn.addEventListener("click", ...)` block (currently lines 102 to 136) with the block below. Insert it at the same position: after `setBtnState`, before `applyBtn.addEventListener`. Nothing else in the file changes.

```javascript
// Image build and push run as server-side jobs: POST starts the job (202 {job_id}),
// then GET /deploy/job/<id> is polled. A single long request would outlive the 60s
// proxy idle timeout. Resolves to {ok: true, output} or {ok: false, error}.
const JOB_POLL_MS = 2000;
const JOB_LIMIT_MS = 20 * 60 * 1000;
const JOB_HEARTBEAT_MS = 30000;

async function runJob(path, payload) {
  const pfx = window.PFX || "";
  let r;
  try {
    r = await fetch(`${pfx}${path}`, {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload),
    });
  } catch (e) {
    return {ok: false, error: `could not reach the server (${e.message || e})`};
  }
  let body = {};
  try { body = await r.json(); } catch (_) { body = {}; }
  if (!r.ok || !body.job_id) {
    return {ok: false, error: body.error || `HTTP ${r.status}`};
  }
  const jobUrl = `${pfx}/deploy/job/${encodeURIComponent(body.job_id)}`;
  const started = Date.now();
  let lastBeat = started;
  while (true) {
    await new Promise(res => setTimeout(res, JOB_POLL_MS));
    const now = Date.now();
    if (now - started >= JOB_LIMIT_MS) {
      return {ok: false, error: "timed out waiting for the server"};
    }
    if (now - lastBeat >= JOB_HEARTBEAT_MS) {
      append("still working…");
      lastBeat = now;
    }
    let jr;
    let job;
    try {
      jr = await fetch(jobUrl, {cache: "no-store"});
      if (jr.status === 404) {
        return {ok: false, error: "the server restarted; click retry"};
      }
      if (!jr.ok) continue;  // proxy hiccup (502/504): keep polling until the limit
      job = await jr.json();
    } catch (_) {
      continue;  // network blip or non-JSON body: keep polling until the limit
    }
    if (job.state === "done") return {ok: true, output: job.output || ""};
    if (job.state === "error") return {ok: false, error: job.error || "unknown error"};
  }
}

buildBtn.addEventListener("click", async () => {
  setBtnState(buildBtn, "running", "1. Building image…");
  append(`> docker build --platform linux/amd64 -t ${imageTag} <workspace>`);
  const res = await runJob("/deploy/image-build", {run_id: window.RUN_ID, image: imageTag});
  if (res.ok) {
    append((res.output || "").trim() || "(image built)");
    setBtnState(buildBtn, "done", "✓ 1. Image built");
    setBtnState(pushBtn, "idle", "2. Push to ECR");
  } else {
    append(`ERROR: ${res.error}`);
    setBtnState(buildBtn, "error", "1. Build Image (retry)");
  }
});

pushBtn.addEventListener("click", async () => {
  setBtnState(pushBtn, "running", "2. Pushing to ECR…");
  append(`> docker push ${imageTag}`);
  const res = await runJob("/deploy/image-push", {image: imageTag});
  if (res.ok) {
    append((res.output || "").trim() || "(pushed)");
    setBtnState(pushBtn, "done", "✓ 2. Pushed to ECR");
    setBtnState(applyBtn, "idle", "3. Apply");
  } else {
    append(`ERROR: ${res.error}`);
    setBtnState(pushBtn, "error", "2. Push to ECR (retry)");
  }
});
```

The `…` characters are U+2026, as in the existing labels. The `✓` is U+2713, unchanged.

### 7.2 What stays the same

The labels, button states, the two `> docker ...` log lines, the `(image built)` and `(pushed)` fallbacks, and the `ERROR: <text>` format are all as they were. `runJob` ignores the `auth` flag: the `EcrAuthError` text already carries the remediation command.

### 7.3 Client behaviour table

| Situation | Log line(s) | Button |
|---|---|---|
| POST returns 400 `{"error": X}` | `ERROR: X` | retry state |
| POST network failure | `ERROR: could not reach the server (<message>)` | retry state |
| POST returns a non-JSON error (e.g. 504 HTML) | `ERROR: HTTP <status>` | retry state |
| Each 30 s while running | `still working…` | running |
| Poll returns `done` | the trimmed output, or `(image built)` / `(pushed)` | done; next button becomes idle |
| Poll returns `error` | `ERROR: <error>` | retry state |
| Poll returns 404 | `ERROR: the server restarted; click retry` | retry state |
| Poll returns another non-2xx, a network error, or non-JSON | none; polling continues | running |
| 20 minutes pass since the POST | `ERROR: timed out waiting for the server` | retry state |

Retry while the server-side job is still running: the POST returns the same `job_id` (dedupe), and the page simply resumes polling it.

## 8. `architect/templates/deploy.html`

Change line 98 from

```html
<script src="{{ pfx }}/static/deploy.js?v=20261130a"></script>
```

to

```html
<script src="{{ pfx }}/static/deploy.js?v=20261208a"></script>
```

No other change to the template.

## 9. Tests

### 9.1 `architect/tests/test_deployer_subprocess.py`: append verbatim at the end of the file

The existing imports at the top (`patch`, `MagicMock`, `pytest`, `docker_build`, `docker_push`, `kubectl_apply`, `EcrAuthError`, `DeployError`) and the `_completed` helper are reused. Leave every existing test unchanged.

```python


# ---- ECR login refresh + subprocess timeouts (2026-12-08) ----

import subprocess
from architect.deployer import ecr_login

TOKEN = "SECRET-ECR-TOKEN-0123456789"
REGION = "us-east-1"
REGISTRY = "registry.example"
IMAGE = "registry.example/architect-builds/app:abc123"
AWS_LOGIN = ("aws", "ecr", "get-login-password")
DOCKER_LOGIN = ("docker", "login")
AWS_DESCRIBE = ("aws", "ecr", "describe-repositories")
DOCKER_PUSH = ("docker", "push")


class _FakeRun:
    """Stand-in for subprocess.run: answers by argv prefix and records every call."""

    def __init__(self, responses):
        self.responses = responses  # list of (argv-prefix tuple, result or exception instance)
        self.calls = []             # list of (argv list, kwargs dict)

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        for prefix, result in self.responses:
            if tuple(argv[:len(prefix)]) == prefix:
                if isinstance(result, BaseException):
                    raise result
                return result
        raise AssertionError(f"unexpected command: {argv}")

    def argvs(self):
        return [argv for argv, _ in self.calls]


def _login_ok():
    return [(AWS_LOGIN, _completed(0, TOKEN + "\n", "")), (DOCKER_LOGIN, _completed(0, "Login Succeeded\n", ""))]


def test_ecr_login_runs_aws_then_docker_login_with_token_on_stdin():
    fake = _FakeRun(_login_ok())
    with patch("architect.deployer.subprocess.run", fake):
        assert ecr_login(REGION, REGISTRY) is None
    assert fake.argvs() == [
        ["aws", "ecr", "get-login-password", "--region", REGION],
        ["docker", "login", "--username", "AWS", "--password-stdin", REGISTRY],
    ]
    aws_kwargs, login_kwargs = fake.calls[0][1], fake.calls[1][1]
    assert "input" not in aws_kwargs
    assert login_kwargs["input"] == TOKEN
    for _, kwargs in fake.calls:
        assert kwargs.get("shell") is not True
        assert kwargs["timeout"] == 60
        assert kwargs["capture_output"] is True and kwargs["text"] is True
    assert all(TOKEN not in arg for argv in fake.argvs() for arg in argv)


def test_ecr_login_aws_failure_raises_deploy_error_with_stderr():
    fake = _FakeRun([(AWS_LOGIN, _completed(255, "", "Unable to locate credentials\n"))])
    with patch("architect.deployer.subprocess.run", fake):
        with pytest.raises(DeployError) as exc:
            ecr_login(REGION, REGISTRY)
    assert str(exc.value) == "aws ecr get-login-password failed: Unable to locate credentials"
    assert len(fake.calls) == 1


def test_ecr_login_empty_token_raises_without_docker_login():
    fake = _FakeRun([(AWS_LOGIN, _completed(0, "  \n", ""))])
    with patch("architect.deployer.subprocess.run", fake):
        with pytest.raises(DeployError) as exc:
            ecr_login(REGION, REGISTRY)
    assert str(exc.value) == "aws ecr get-login-password returned an empty token"
    assert len(fake.calls) == 1


def test_ecr_login_docker_failure_redacts_token():
    fake = _FakeRun([
        (AWS_LOGIN, _completed(0, TOKEN + "\n", "")),
        (DOCKER_LOGIN, _completed(1, "", f"Error response from daemon: login attempt with {TOKEN} failed\n")),
    ])
    with patch("architect.deployer.subprocess.run", fake):
        with pytest.raises(DeployError) as exc:
            ecr_login(REGION, REGISTRY)
    msg = str(exc.value)
    assert TOKEN not in msg
    assert msg == ("docker login to registry.example failed: "
                   "Error response from daemon: login attempt with [REDACTED] failed")


def test_ecr_login_aws_timeout_maps_to_deploy_error():
    fake = _FakeRun([(AWS_LOGIN, subprocess.TimeoutExpired(cmd=["aws"], timeout=60))])
    with patch("architect.deployer.subprocess.run", fake):
        with pytest.raises(DeployError) as exc:
            ecr_login(REGION, REGISTRY)
    assert str(exc.value) == "aws ecr get-login-password timed out after 60s"
    assert exc.value.__cause__ is None and exc.value.__suppress_context__ is True


def test_ecr_login_docker_timeout_maps_to_deploy_error():
    fake = _FakeRun([
        (AWS_LOGIN, _completed(0, TOKEN + "\n", "")),
        (DOCKER_LOGIN, subprocess.TimeoutExpired(cmd=["docker", "login"], timeout=60, output=TOKEN)),
    ])
    with patch("architect.deployer.subprocess.run", fake):
        with pytest.raises(DeployError) as exc:
            ecr_login(REGION, REGISTRY)
    assert str(exc.value) == "docker login timed out after 60s"
    assert exc.value.__cause__ is None and exc.value.__suppress_context__ is True


def test_docker_push_logs_in_before_repo_check_and_push():
    fake = _FakeRun(_login_ok() + [
        (AWS_DESCRIBE, _completed(0, "{}", "")),
        (DOCKER_PUSH, _completed(0, "pushed\n", "")),
    ])
    with patch("architect.deployer.subprocess.run", fake):
        out = docker_push(IMAGE, region=REGION, registry=REGISTRY)
    assert out == "pushed\n"
    assert [argv[:3] for argv in fake.argvs()] == [
        ["aws", "ecr", "get-login-password"],
        ["docker", "login", "--username"],
        ["aws", "ecr", "describe-repositories"],
        ["docker", "push", IMAGE],
    ]
    assert fake.calls[3][1]["timeout"] == 900


def test_docker_push_swallows_login_failure_and_still_pushes():
    fake = _FakeRun([
        (AWS_LOGIN, _completed(255, "", "The SSO session associated with this profile has expired\n")),
        (AWS_DESCRIBE, _completed(0, "{}", "")),
        (DOCKER_PUSH, _completed(0, "pushed\n", "")),
    ])
    with patch("architect.deployer.subprocess.run", fake):
        out = docker_push(IMAGE, region=REGION, registry=REGISTRY)
    assert out == "pushed\n"
    assert ["docker", "push", IMAGE] in fake.argvs()
    assert not any(argv[:2] == ["docker", "login"] for argv in fake.argvs())


def test_docker_push_swallows_login_timeout_and_still_pushes():
    fake = _FakeRun([
        (AWS_LOGIN, subprocess.TimeoutExpired(cmd=["aws"], timeout=60)),
        (AWS_DESCRIBE, _completed(0, "{}", "")),
        (DOCKER_PUSH, _completed(0, "pushed\n", "")),
    ])
    with patch("architect.deployer.subprocess.run", fake):
        assert docker_push(IMAGE, region=REGION, registry=REGISTRY) == "pushed\n"


def test_docker_push_auth_marker_still_raises_ecr_auth_error_after_login():
    fake = _FakeRun(_login_ok() + [
        (AWS_DESCRIBE, _completed(0, "{}", "")),
        (DOCKER_PUSH, _completed(1, "", "denied: Your authorization token has expired. Reauthenticate and try again.\n")),
    ])
    with patch("architect.deployer.subprocess.run", fake):
        with pytest.raises(EcrAuthError) as exc:
            docker_push(IMAGE, region=REGION, registry=REGISTRY)
    msg = str(exc.value)
    assert ("aws ecr get-login-password --region us-east-1 | "
            "docker login --username AWS --password-stdin registry.example") in msg
    assert "authorization token has expired" in msg
    assert TOKEN not in msg


def test_docker_push_timeout_maps_to_deploy_error():
    fake = _FakeRun(_login_ok() + [
        (AWS_DESCRIBE, _completed(0, "{}", "")),
        (DOCKER_PUSH, subprocess.TimeoutExpired(cmd=["docker", "push", IMAGE], timeout=900)),
    ])
    with patch("architect.deployer.subprocess.run", fake):
        with pytest.raises(DeployError) as exc:
            docker_push(IMAGE, region=REGION, registry=REGISTRY)
    assert type(exc.value) is DeployError
    assert str(exc.value) == "docker push timed out after 900s"


def test_docker_build_passes_900s_timeout(tmp_path):
    with patch("architect.deployer.subprocess.run", return_value=_completed(0, "ok", "")) as run:
        docker_build("img:tag", str(tmp_path))
    assert run.call_args.kwargs["timeout"] == 900


def test_docker_build_timeout_maps_to_deploy_error(tmp_path):
    boom = subprocess.TimeoutExpired(cmd=["docker", "build"], timeout=900)
    with patch("architect.deployer.subprocess.run", side_effect=boom):
        with pytest.raises(DeployError) as exc:
            docker_build("img:tag", str(tmp_path))
    assert str(exc.value) == "docker build timed out after 900s"


@pytest.mark.parametrize("responses", [
    # docker login fails and echoes the token -> raised by ecr_login
    [(AWS_LOGIN, _completed(0, TOKEN + "\n", "")),
     (DOCKER_LOGIN, _completed(1, "", f"bad password {TOKEN}"))],
    # docker login times out with the token attached to the exception
    [(AWS_LOGIN, _completed(0, TOKEN + "\n", "")),
     (DOCKER_LOGIN, subprocess.TimeoutExpired(cmd=["docker", "login"], timeout=60, output=TOKEN))],
], ids=["login-stderr", "login-timeout"])
def test_token_never_in_ecr_login_exception(responses):
    with patch("architect.deployer.subprocess.run", _FakeRun(responses)):
        with pytest.raises(DeployError) as exc:
            ecr_login(REGION, REGISTRY)
    assert TOKEN not in str(exc.value)
    assert TOKEN not in repr(exc.value)


@pytest.mark.parametrize("push_result", [
    _completed(1, "", "manifest unknown"),
    _completed(1, "", "no basic auth credentials"),
    subprocess.TimeoutExpired(cmd=["docker", "push", IMAGE], timeout=900),
], ids=["generic", "auth-marker", "timeout"])
def test_token_never_in_docker_push_exception(push_result):
    fake = _FakeRun(_login_ok() + [
        (AWS_DESCRIBE, _completed(0, "{}", "")),
        (DOCKER_PUSH, push_result),
    ])
    with patch("architect.deployer.subprocess.run", fake):
        with pytest.raises(DeployError) as exc:
            docker_push(IMAGE, region=REGION, registry=REGISTRY)
    assert TOKEN not in str(exc.value)
    assert TOKEN not in repr(exc.value)
```

This adds 18 tests: 13 plain, plus 2 and 3 parametrized cases.

### 9.2 `architect/tests/test_deploy_jobs.py`: create verbatim

```python
"""Background jobs for POST /deploy/image-build and /deploy/image-push, polled via
GET /deploy/job/<job_id>. A synchronous push outlived the 60s proxy idle timeout."""

import os
import re
import threading
import time

import pytest

from architect import webapp
from architect.build_deploy_config import BuildDeployConfig
from architect.deployer import DeployError, EcrAuthError
from architect.webapp import app

IMAGE = "650127479436.dkr.ecr.us-east-1.amazonaws.com/architect-builds/app:abc123"
OTHER_IMAGE = "650127479436.dkr.ecr.us-east-1.amazonaws.com/architect-builds/app:def456"
STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as c:
        yield c


@pytest.fixture(autouse=True)
def clean_jobs(monkeypatch):
    webapp._deploy_jobs.clear()
    # Pin config so the push route doesn't depend on a host-local .build_deploy_config.json
    monkeypatch.setattr("architect.webapp._bdcfg.load", lambda *a, **kw: BuildDeployConfig())
    yield
    webapp._deploy_jobs.clear()


def wait(client, job_id, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        r = client.get(f"/deploy/job/{job_id}")
        assert r.status_code == 200
        body = r.get_json()
        if body["state"] != "running":
            return body
        time.sleep(0.02)
    raise AssertionError("job did not finish")


# ---- push ----

def test_image_push_returns_202_with_job_id(client, monkeypatch):
    monkeypatch.setattr("architect.deployer.docker_push", lambda image, region, registry: "pushed\n")
    r = client.post("/deploy/image-push", json={"image": IMAGE})
    assert r.status_code == 202
    body = r.get_json()
    assert set(body) == {"job_id"}
    assert re.fullmatch(r"[0-9a-f]{32}", body["job_id"])
    assert webapp._deploy_jobs[body["job_id"]]["kind"] == "push"
    wait(client, body["job_id"])


def test_image_push_poll_reaches_done_with_output(client, monkeypatch):
    calls = []

    def fake_push(image, region, registry):
        calls.append((image, region, registry))
        return "pushed\n"

    monkeypatch.setattr("architect.deployer.docker_push", fake_push)
    job_id = client.post("/deploy/image-push", json={"image": IMAGE}).get_json()["job_id"]
    assert wait(client, job_id) == {"state": "done", "output": "pushed\n"}
    cfg = BuildDeployConfig()
    assert calls == [(IMAGE, cfg.aws_region, cfg.ecr_registry)]


def test_image_push_running_state_shape(client, monkeypatch):
    release = threading.Event()

    def slow_push(image, region, registry):
        release.wait(5)
        return "pushed\n"

    monkeypatch.setattr("architect.deployer.docker_push", slow_push)
    job_id = client.post("/deploy/image-push", json={"image": IMAGE}).get_json()["job_id"]
    r = client.get(f"/deploy/job/{job_id}")
    assert r.status_code == 200
    assert r.get_json() == {"state": "running"}
    release.set()
    assert wait(client, job_id)["state"] == "done"


def test_image_push_deploy_error_reported(client, monkeypatch):
    def boom(image, region, registry):
        raise DeployError("docker push failed: manifest unknown")

    monkeypatch.setattr("architect.deployer.docker_push", boom)
    job_id = client.post("/deploy/image-push", json={"image": IMAGE}).get_json()["job_id"]
    assert wait(client, job_id) == {
        "state": "error", "error": "docker push failed: manifest unknown", "auth": False,
    }


def test_image_push_ecr_auth_error_sets_auth_flag(client, monkeypatch):
    def boom(image, region, registry):
        raise EcrAuthError("ECR auth missing or expired. Run: aws ecr get-login-password ...")

    monkeypatch.setattr("architect.deployer.docker_push", boom)
    job_id = client.post("/deploy/image-push", json={"image": IMAGE}).get_json()["job_id"]
    assert wait(client, job_id) == {
        "state": "error",
        "error": "ECR auth missing or expired. Run: aws ecr get-login-password ...",
        "auth": True,
    }


def test_image_push_unexpected_exception_reported(client, monkeypatch):
    def boom(image, region, registry):
        raise RuntimeError("boom")

    monkeypatch.setattr("architect.deployer.docker_push", boom)
    job_id = client.post("/deploy/image-push", json={"image": IMAGE}).get_json()["job_id"]
    assert wait(client, job_id) == {"state": "error", "error": "RuntimeError: boom", "auth": False}


def test_image_push_dedupes_while_running(client, monkeypatch):
    release = threading.Event()
    calls = []

    def slow_push(image, region, registry):
        calls.append(image)
        release.wait(5)
        return f"pushed {image}\n"

    monkeypatch.setattr("architect.deployer.docker_push", slow_push)
    first = client.post("/deploy/image-push", json={"image": IMAGE})
    second = client.post("/deploy/image-push", json={"image": IMAGE})
    other = client.post("/deploy/image-push", json={"image": OTHER_IMAGE})
    assert first.status_code == 202 and second.status_code == 202 and other.status_code == 202
    first_id = first.get_json()["job_id"]
    assert second.get_json()["job_id"] == first_id
    assert other.get_json()["job_id"] != first_id
    assert len(webapp._deploy_jobs) == 2
    release.set()
    assert wait(client, first_id) == {"state": "done", "output": f"pushed {IMAGE}\n"}
    wait(client, other.get_json()["job_id"])
    assert sorted(calls) == sorted([IMAGE, OTHER_IMAGE])
    # Once the first job has finished, the same image starts a new job.
    again = client.post("/deploy/image-push", json={"image": IMAGE}).get_json()["job_id"]
    assert again != first_id
    wait(client, again)


def test_image_push_missing_image_400(client):
    r = client.post("/deploy/image-push", json={})
    assert r.status_code == 400
    assert r.get_json() == {"error": "Missing image"}
    assert webapp._deploy_jobs == {}


# ---- build ----

def test_image_build_returns_202_and_reaches_done(client, tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    calls = []

    def fake_build(image, workspace):
        calls.append((image, workspace))
        return "built\n"

    monkeypatch.setattr("architect.webapp._workspace_path", lambda run_id: str(ws))
    monkeypatch.setattr("architect.deployer.docker_build", fake_build)
    r = client.post("/deploy/image-build", json={"run_id": "abc123def456", "image": IMAGE})
    assert r.status_code == 202
    body = r.get_json()
    assert set(body) == {"job_id"}
    assert re.fullmatch(r"[0-9a-f]{32}", body["job_id"])
    assert webapp._deploy_jobs[body["job_id"]]["kind"] == "build"
    assert wait(client, body["job_id"]) == {"state": "done", "output": "built\n"}
    assert calls == [(IMAGE, str(ws))]


def test_image_build_error_reported(client, tmp_path, monkeypatch):
    def boom(image, workspace):
        raise DeployError("docker build timed out after 900s")

    monkeypatch.setattr("architect.webapp._workspace_path", lambda run_id: str(tmp_path))
    monkeypatch.setattr("architect.deployer.docker_build", boom)
    job_id = client.post("/deploy/image-build", json={"run_id": "abc", "image": IMAGE}).get_json()["job_id"]
    assert wait(client, job_id) == {
        "state": "error", "error": "docker build timed out after 900s", "auth": False,
    }


def test_image_build_dedupes_while_running_and_is_separate_from_push(client, tmp_path, monkeypatch):
    release = threading.Event()

    def slow_build(image, workspace):
        release.wait(5)
        return "built\n"

    def slow_push(image, region, registry):
        release.wait(5)
        return "pushed\n"

    monkeypatch.setattr("architect.webapp._workspace_path", lambda run_id: str(tmp_path))
    monkeypatch.setattr("architect.deployer.docker_build", slow_build)
    monkeypatch.setattr("architect.deployer.docker_push", slow_push)
    first = client.post("/deploy/image-build", json={"run_id": "abc", "image": IMAGE}).get_json()["job_id"]
    second = client.post("/deploy/image-build", json={"run_id": "abc", "image": IMAGE}).get_json()["job_id"]
    push = client.post("/deploy/image-push", json={"image": IMAGE}).get_json()["job_id"]
    assert second == first
    assert push != first
    release.set()
    assert wait(client, first)["state"] == "done"
    assert wait(client, push)["state"] == "done"


def test_image_build_missing_fields_400(client):
    for payload in ({}, {"run_id": "abc"}, {"image": IMAGE}):
        r = client.post("/deploy/image-build", json=payload)
        assert r.status_code == 400
        assert r.get_json() == {"error": "Missing run_id or image"}
    assert webapp._deploy_jobs == {}


# ---- job status ----

def test_job_status_unknown_id_404(client):
    r = client.get("/deploy/job/nope")
    assert r.status_code == 404
    assert r.get_json() == {"error": "unknown job"}


def test_ttl_purges_finished_not_running(client):
    now = time.time()
    webapp._deploy_jobs["old"] = {
        "job_id": "old", "kind": "push", "image": IMAGE, "state": "done", "output": "x",
        "error": None, "auth": False, "started": now - 4000, "finished": now - 3601,
    }
    webapp._deploy_jobs["fresh"] = {
        "job_id": "fresh", "kind": "push", "image": OTHER_IMAGE, "state": "error", "output": None,
        "error": "e", "auth": False, "started": now - 100, "finished": now - 10,
    }
    webapp._deploy_jobs["run"] = {
        "job_id": "run", "kind": "build", "image": IMAGE, "state": "running", "output": None,
        "error": None, "auth": False, "started": now - 9999, "finished": None,
    }
    assert client.get("/deploy/job/run").get_json() == {"state": "running"}
    assert "old" not in webapp._deploy_jobs
    assert "fresh" in webapp._deploy_jobs
    assert "run" in webapp._deploy_jobs
    assert client.get("/deploy/job/old").status_code == 404


# ---- deploy.js contract (no JS runner in this repo: pin the strings) ----

def test_deploy_js_polls_jobs():
    js = open(os.path.join(STATIC, "deploy.js")).read()
    assert "async function runJob(path, payload)" in js
    assert "const JOB_POLL_MS = 2000;" in js
    assert "const JOB_LIMIT_MS = 20 * 60 * 1000;" in js
    assert "const JOB_HEARTBEAT_MS = 30000;" in js
    assert "/deploy/job/${encodeURIComponent(body.job_id)}" in js
    assert 'append("still working…");' in js
    assert '"timed out waiting for the server"' in js
    assert '"the server restarted; click retry"' in js
    assert "jr.status === 404" in js
    assert 'runJob("/deploy/image-build", {run_id: window.RUN_ID, image: imageTag})' in js
    assert 'runJob("/deploy/image-push", {image: imageTag})' in js
    # The old one-shot requests are gone.
    assert "`${window.PFX || \"\"}/deploy/image-build`" not in js
    assert "`${window.PFX || \"\"}/deploy/image-push`" not in js
    # Button labels and log lines are unchanged.
    for needle in ['"1. Building image…"', '"✓ 1. Image built"', '"1. Build Image (retry)"',
                   '"2. Pushing to ECR…"', '"✓ 2. Pushed to ECR"', '"2. Push to ECR (retry)"',
                   '"(image built)"', '"(pushed)"', "append(`ERROR: ${res.error}`);",
                   "append(`> docker build --platform linux/amd64 -t ${imageTag} <workspace>`);",
                   "append(`> docker push ${imageTag}`);"]:
        assert needle in js
```

That is 15 tests. Every test that starts a job waits for it to finish, so no thread leaks into another test.

### 9.3 `architect/tests/test_build_deploy_routes.py`: replace two tests

Replace `test_post_deploy_image_build_returns_200` and `test_post_deploy_image_push_surfaces_ecr_auth_error` (currently lines 106 to 123) with the block below. Leave the other tests in the file untouched.

```python
def _wait_deploy_job(client, job_id, timeout=5):
    import time
    end = time.time() + timeout
    while time.time() < end:
        body = client.get(f"/deploy/job/{job_id}").get_json()
        if body["state"] != "running":
            return body
        time.sleep(0.02)
    raise AssertionError("deploy job did not finish")


def test_post_deploy_image_build_returns_202_and_finishes(client, tmp_path, monkeypatch):
    from architect import webapp as _webapp
    _webapp._deploy_jobs.clear()
    ws = tmp_path / "ws"
    (ws / "src").mkdir(parents=True)
    monkeypatch.setattr("architect.webapp._workspace_path", lambda run_id: str(ws))
    monkeypatch.setattr("architect.deployer.docker_build", lambda img, ws_: "ok\n")
    r = client.post("/deploy/image-build", json={"run_id": "abc", "image": "img:tag"})
    assert r.status_code == 202
    assert _wait_deploy_job(client, r.get_json()["job_id"]) == {"state": "done", "output": "ok\n"}


def test_post_deploy_image_push_surfaces_ecr_auth_error(client, monkeypatch):
    from architect import webapp as _webapp
    from architect.deployer import EcrAuthError
    _webapp._deploy_jobs.clear()
    def boom(*a, **kw):
        raise EcrAuthError("ECR auth missing or expired. Run: aws ecr get-login-password ...")
    monkeypatch.setattr("architect.deployer.docker_push", boom)
    r = client.post("/deploy/image-push", json={"image": "img:tag"})
    assert r.status_code == 202
    body = _wait_deploy_job(client, r.get_json()["job_id"])
    assert body["state"] == "error"
    assert body["auth"] is True
    assert "aws ecr get-login-password" in body["error"]
```

### 9.4 Cache-bust pins

- `architect/tests/test_student_path.py`, in `test_templates_cache_bust_scripts`: change `assert "?v=20261130a" in _read("templates/deploy.html")` to `assert "?v=20261208a" in _read("templates/deploy.html")`. Leave the `build.html` line unchanged.
- `architect/tests/test_deploy_kit.py`, in `test_deploy_html_kit_note`: change `assert "deploy.js?v=20261130a" in html` to `assert "deploy.js?v=20261208a" in html`.

### 9.5 Mapping to the required test list

| Required behaviour | Test(s) |
|---|---|
| Login success: aws first, then docker login with the token on stdin | `test_ecr_login_runs_aws_then_docker_login_with_token_on_stdin`, `test_docker_push_logs_in_before_repo_check_and_push` |
| A login failure is swallowed and the push still runs | `test_docker_push_swallows_login_failure_and_still_pushes`, `test_docker_push_swallows_login_timeout_and_still_pushes` |
| A push auth-marker failure still raises `EcrAuthError` | `test_docker_push_auth_marker_still_raises_ecr_auth_error_after_login` (plus the existing 2) |
| `TimeoutExpired` maps to `DeployError` with the exact message | `test_docker_push_timeout_maps_to_deploy_error`, `test_docker_build_timeout_maps_to_deploy_error`, `test_ecr_login_*_timeout_maps_to_deploy_error` |
| The token never appears in an exception message | `test_ecr_login_docker_failure_redacts_token`, `test_token_never_in_ecr_login_exception[*]`, `test_token_never_in_docker_push_exception[*]` |
| POST image-push returns 202 with `job_id` | `test_image_push_returns_202_with_job_id` |
| Polling reaches done with output | `test_image_push_poll_reaches_done_with_output`, `test_image_build_returns_202_and_reaches_done` |
| Error state and the `auth` flag | `test_image_push_deploy_error_reported`, `test_image_push_ecr_auth_error_sets_auth_flag`, `test_image_push_unexpected_exception_reported`, `test_image_build_error_reported` |
| Unknown id returns 404 | `test_job_status_unknown_id_404` |
| Dedupe returns the same id while running | `test_image_push_dedupes_while_running`, `test_image_build_dedupes_while_running_and_is_separate_from_push` |
| The 400 on missing fields remains | `test_image_push_missing_image_400`, `test_image_build_missing_fields_400` |
| TTL purge | `test_ttl_purges_finished_not_running` |
| deploy.js contract and labels | `test_deploy_js_polls_jobs` |

## 10. Acceptance commands

Run from `/Users/reubenpatterson/LLM_Presentation/.worktrees/deploy-push-async`:

1. `python3 -m pytest architect/tests/test_deployer_subprocess.py architect/tests/test_deploy_jobs.py architect/tests/test_build_deploy_routes.py architect/tests/test_student_path.py architect/tests/test_deploy_kit.py -q`. Expected: **121 passed**, 0 failed.
2. `python3 -m pytest architect/tests -q`. Expected: **515 passed, 2 failed**. The failures are exactly `architect/tests/test_analyzer.py::TestAmbiguityDetection::test_detects_simple` and `architect/tests/test_analyzer.py::TestAmbiguityDetection::test_detects_etc`. Any other failure blocks the change.
3. `node --check architect/static/deploy.js`. Expected: exit 0, no output.
4. `grep -n "deploy.js?v=" architect/templates/deploy.html`. Expected: exactly one line, containing `deploy.js?v=20261208a`.
5. `git diff --stat origin/main`. Expected: only the 9 files in section 4. Run `git checkout -- architect/test_results.json` first if it shows as modified.

## 11. Manual checks on the live course site (after deploy and service restart)

Run these on the instance as `ec2-user`, or through SSM as that user:

1. **Credentials.** Run `aws ecr get-login-password --region us-east-1 >/dev/null && echo TOKEN_OK`. It must print `TOKEN_OK`. If it fails, the code change cannot help (see Open point 1). Stop and fix the instance role first.
2. **Login works without help.** Run `docker logout 650127479436.dkr.ecr.us-east-1.amazonaws.com`. This simulates an expired login.
3. **Browser test.** Open the Deploy page for a finished build, hard-reload, and confirm in DevTools that `deploy.js?v=20261208a` loads. Click **1. Build Image**. In the Network tab, `POST .../deploy/image-build` must return `202` within about 1 s, followed by `GET .../deploy/job/<id>` every 2 s returning `200`. The button ends on `✓ 1. Image built`.
4. **Push.** Click **2. Push to ECR**. Expect `202`, then polling. On a fresh image the log shows `still working…` every 30 s, and no request lasts longer than about 1 s. The button ends on `✓ 2. Pushed to ECR`, although `docker logout` ran in step 2. `cat ~/.docker/config.json` lists the registry again.
5. **Other users still get answers.** While step 4 is running, load another page of the course site (e.g. `/architect/intake`). It must respond normally. This confirms the push thread does not block the eventlet hub; see Open point 2.
6. **Dedupe.** During a push, open the same Deploy page in a second tab and click Push. Both tabs poll the same `job_id`, and only one `docker push` process exists (`pgrep -fa "docker push"`).
7. **Restart handling.** Start a push, then run `sudo systemctl restart <architect service>`. Within one poll the page shows `ERROR: the server restarted; click retry` and the button changes to `2. Push to ECR (retry)`. Clicking it succeeds.
8. **No token in logs.** Run `journalctl -u <architect service> --since "-30 min" | grep -c "eyJ"`. The result must be `0`, because ECR tokens are base64 JSON starting `eyJ`.

## 12. Decisions filled in by this spec (within decisions A to F; not reopening them)

- **Login call timeouts.** Each of the two login subprocess calls has a 60 s timeout (`_ECR_LOGIN_TIMEOUT_S`). Without it, a hung `aws` call (for example while it waits on instance metadata or an SSO refresh) would hold the push job forever. A timeout is a swallowed `DeployError`, like any other login failure.
- **Empty token.** If `aws` exits 0 but prints nothing, that is a `DeployError` and `docker login` is not run. This mirrors `scripts/refresh-ec2-ecr-auth.sh`.
- **Redaction.** `docker login` stderr has every occurrence of the token replaced by `[REDACTED]`. The `aws` stdout (the token) is never put into a message; only `aws` stderr is. Exceptions are raised `from None`.
- **Unexpected exceptions in a job** (anything other than a `DeployError`) give state `error`, the text `"<TypeName>: <message>"`, and `auth: false`, and the traceback is printed. This is the same as `_run_send_job`.
- **Job id format.** Job ids are the full `uuid4().hex` (32 characters, per B). `/api/send` uses `[:12]`; the two stores are independent.
- **TTL.** The TTL is 3600 s (per B), against 1800 s for `/api/send`.
- **Client error handling.** Network errors, non-404 non-2xx responses and non-JSON bodies during polling are treated as transient: polling continues until the 20-minute limit. A non-JSON error response to the POST is reported as `HTTP <status>`.
- **Client time limit against the server worst case.** The worst-case push job is 60 + 60 s of login, plus the `ensure_ecr_repository` calls (no timeout), plus 900 s of push. That is roughly 1020 s plus the repo check, under the 1200 s client limit. A build job is 900 s at most.

## 13. Open points

1. **Instance credentials (assumption, not a code conflict).** The fix only helps if `ec2-user`'s AWS CLI credentials can call `ecr:GetAuthorizationToken` for account 650127479436. On the instance that is the `SSMInstanceProfile` role. `docs/superpowers/specs/2026-11-30-course-instance-deploy-access-request.md` requested this permission; the live push on 2026-12-08 suggests network access now works, but the token permission is not confirmed in the repo. If it is missing, `ecr_login` fails silently (by design, decision A) and the push fails with the same `EcrAuthError` text as today. Manual check 1 tests this before anything else.
2. **Eventlet and subprocess.** `architect/__main__.py` patches with `subprocess=False`. I tested the same `monkey_patch(...)` arguments locally (macOS, Python 3.13, eventlet 0.39.1): `subprocess.run` inside a `threading.Thread` used the green `SelectSelector` and did not block the hub. Other green threads kept running during a 3 s child, including the `input=` and `timeout=` paths. This has not been tested on the EC2 Python. If it blocks there, the job still finishes. Polls would stall until the subprocess ends, the ALB would cut them at 60 s, and the client would treat those as transient and keep polling, so the result still arrives. Manual check 5 tests this. No code change is proposed.
3. **`ensure_ecr_repository` has no subprocess timeout.** If its `aws` calls hang, the job stays `running`, and dedupe keeps returning that id until the server restarts. This spec does not change it (surgical scope, decision D/F). A follow-up could add a timeout there.
4. **Stale kit-note copy.** `deploy.html` still says "The course server cannot push to ECR or the cluster." If on-server pushes now work, that sentence is out of date. Decision D (do not change the deploy kit) leaves it unchanged; changing it is the user's call.
5. **No diagnostics for a swallowed login failure.** By decision A, a failed `ecr_login` leaves no server-side trace, so when a push later fails with `EcrAuthError` the operator cannot see why the refresh failed. One option is to print the (token-free) `DeployError` text to the server log inside the `except DeployError` in `docker_push`. This spec does not do so, because decision A says to swallow.
