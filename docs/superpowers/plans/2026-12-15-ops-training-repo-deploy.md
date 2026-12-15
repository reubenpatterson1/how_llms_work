# Ops_Training_Repo PR-to-Deploy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A learner downloads a publish zip from the course app's Deploy page, opens a PR to `fubotv/Ops_Training_Repo`, and a merge to `main` builds the image on a GitHub-hosted runner, pushes it to ghcr.io and deploys it to namespace `training` with no human step.

**Architecture:** Every parent-repo file (validator `training_apps.py`, `deploy_app.sh`, the two workflows, CODEOWNERS, README) is written and tested in this repo under `ops-training-repo/`, which mirrors the parent repo's layout. An admin copies it over in one bypass PR. The course app gains `architect/publish_kit.py`, a `POST /deploy/publish` route, and a "Publish to GitHub" panel. The old ECR/laptop-kit controls move unchanged into a collapsed section. The workflow never applies learner bytes: it builds the Application JSON from constants plus four validated values.

**Tech Stack:** Python 3.12 (workflow) / 3.13 (local) with PyYAML (6.0.2 hash-pinned in the workflow); bash; GitHub Actions (`ubuntu-24.04`, buildx, OIDC); AWS EKS (`aws eks update-kubeconfig`, kubectl); Flask 3; vanilla JS; pytest; optional local tools `actionlint`, `shellcheck`, `node`, `kind`.

**Spec:** `docs/superpowers/specs/2026-12-15-ops-training-repo-deploy-design.md` (approved, 619 lines). The spec is the authority. Wherever this plan settles something the spec leaves open, the line is marked **(plan resolution)**.

**Who acts:**
- Tasks 1 to 7 need no admin action.
  - Tasks 1 to 6 and Task 7 Part A: the `code-executor` subagent (Sonnet) writes them exactly as written here, with no design choices of its own. If a step allows more than one reasonable result, the executor stops and asks.
  - Task 7 Part B: the agent builds the tarball. The **user** ships it and restarts the service.
- **Task 8 is BLOCKED** on the Jira sub-tasks SMOCI-379 (AWS role and access entry), SMOCI-380 (operator facts), SMOCI-381 (ghcr pull) and SMOCI-383 (commit workflows and CODEOWNERS, code-owner review, required check). SMOCI-382 (instructor team) is done. The platform admin (Johnny) owns 379, 380, 381 and 383; the workflow files and CODEOWNERS are committed to the parent repo by him, not by the agent.
- Reviews:
  - Each task gets its own reviewer before the next one starts.
  - After Task 7 Part A, and before the PR, an **Opus whole-branch review** runs: `design-reviewer` subagent, Opus at high effort, given this plan, the spec and `git diff origin/main...HEAD`.
  - No task is "done" until its reviewer passes it.

## Global Constraints

- Worktree `/Users/reubenpatterson/LLM_Presentation/.worktrees/ops-repo-impl`, branch `ops-repo-impl`, created from `origin/main` (which contains the spec and, once merged, this plan). All paths below are relative to that worktree. Untracked scratch: `.claude/ops-repo-work/` (never committed, never holds a secret).
- Snapshot before the first edit (user rule): `mkdir -p .claude/snapshots && tar -czf ".claude/snapshots/ops-repo-$(date +%Y%m%dT%H%M%S).tar.gz" --exclude='node_modules' --exclude='dist' --exclude='./.claude/snapshots' . && ls -lh .claude/snapshots | tail -1`.
- Baseline before Task 1: run `python3 -m pytest architect/tests -q 2>&1 | tail -3` and save the summary line in `.claude/ops-repo-work/baseline.txt`. Known pre-existing failures: `test_analyzer.py::TestAmbiguityDetection::test_detects_simple` and `::test_detects_etc`. After each task, any failure must already be in the baseline. Skips are allowed only for missing `kind`, `actionlint`, `shellcheck` or `node`.
- Commits name explicit paths only. Never use `git add -A`, `git add .` or `git commit -a`. Never commit `architect/test_results.json`: the suite rewrites it, so run `git checkout -- architect/test_results.json` before each commit. End commit messages with the session's Co-Authored-By trailer. Push and open the PR only after the whole-branch review passes and the user asks for it.
- **No secrets anywhere.** The only key-like value in code or tests is the sentinel `SENTINEL_NOT_A_REAL_KEY_000`. No step prints, logs or writes a real key or token.
- Do not edit `architect/deployer.py`, `architect/deploy_kit.py`, `architect/templates/deploy_template.yaml`, the `GET /deploy/kit` route, or any existing line of `architect/static/deploy.js` (spec 3, 7.9).
- Every regex test uses `re.fullmatch`, never `re.match` with `$`, because Python's `$` also matches before a trailing newline.
- Exact values (spec 5, 7.5, 7.7, 7.9). Copy them verbatim:
  - `APP_RE = ^app-[0-9a-f]{6}$`
  - `LOGIN_RE = ^[a-z0-9](?:[a-z0-9]|-(?=[a-z0-9])){0,38}$` (after `strip().lower()`)
  - `HEALTH_RE = ^/[A-Za-z0-9._~/-]{0,255}$`
  - port range 1024 to 65535; size cap 5 MiB = 5242880 bytes
  - `EMAIL_RE = ^[a-z0-9](?:[a-z0-9._+-]{0,62}[a-z0-9])?@(?:fubo\.tv|fubotv\.net)$`; `MAX_INPUT = 100`
  - `IMAGE_PLACEHOLDER = IMAGE_SET_BY_WORKFLOW`; `NAMESPACE = training`; `HOST_SUFFIX = -training.tools.fubotv.net`
  - `CERT_ARN = arn:aws:acm:us-east-1:650127479436:certificate/18d4217b-cfa1-4420-8710-269e7cf37f36`
  - image `ghcr.io/fubotv/ops_training_repo/<app>:<40-hex sha>@sha256:<64-hex>`
  - cluster `vat-development-blue`; context `vat-dev`; region `us-east-1`; environment `training-dev`; repo variable `TRAINING_DEPLOY_ROLE_ARN`
  - schedule `17 13 * * 1-5`
  - `REPO_URL = https://github.com/fubotv/Ops_Training_Repo`
- Workflow rules (spec 7.3):
  - `permissions: {}` at the top; `defaults.run.shell: bash`.
  - Every `run:` starts with `set -euo pipefail`; never `set -x`.
  - No `${{ ... }}` inside any `run:` text. Event values reach scripts through `env:` only **(plan resolution: a test enforces this)**.
  - Every `uses:` is pinned to a 40-hex SHA with `# vX.Y.Z` after it.
  - None of the strings `pull_request_target`, `workflow_call`, `workflow_run` may appear.
- Files under `ops-training-repo/.github/` do not run in this repo, because GitHub reads only the root `.github/`. They are tested locally.
- Test commands run from the worktree root with `python3 -m pytest <path> -q`.

## Review Focus

Most likely first. Each item names the test that pins it and the task that owns that test.

1. **A second merge to the same app while a deploy is running.** Expected: legs never overlap, and the older run skips with the summary line while the newer one deploys. Concurrency is GitHub's job; the newest-commit guard is ours. Owner: Task 3, `test_guard_step_skips_when_newer_commit_touches_app` and `test_guard_step_deploys_when_newer_commit_touches_other_app`, plus the static concurrency pin.
2. **A build package with no secret (no `env` in `app.yaml`).** Expected: no Secret step at all, and an unset or empty key is not an error. Owner: Task 2, `test_deploy_sh_no_secret_skips_secret_even_without_key`; Task 1, `test_manifest_without_secret_has_no_env`; Task 4, `test_publish_zip_passes_validator[no-secret]`.
3. **A learner whose GitHub login case differs** (types `Octo-Cat`; the PR author is `octo-cat`; or OWNER is hand-edited to `OCTO-CAT`). Expected: OWNER is stored lowercased, matching ignores case, and a case-only change to OWNER is not an owner change. Owner: Task 4, `test_zip_owner_is_lowercased_login`; Task 1, `test_validate_owner_case_change_allowed` and `test_validate_new_folder_author_case_insensitive`.
4. **A folder with symlinks, or a huge file** (for example a 6 MiB Dockerfile or a vendored `node_modules`). Expected: rejected without following a link or parsing anything. Publish's size count matches the validator's, so a zip that publish accepts never fails the size check. Owner: Task 1, `test_validate_symlinks_rejected_and_not_followed` and `test_validate_oversize_rejected_before_parsing`; Task 4, `test_zip_size_counts_generated_files` and `test_zip_skips_workspace_symlinks`.
5. **A rename across two folders** (`git mv apps/app-aaaaaa/x apps/app-bbbbbb/x`). Expected: the PR check fails as two apps; on push, both apps rebuild. Owner: Task 3, `test_scope_step_rejects_cross_folder_rename`; Task 1, `test_changed_rename_across_folders_yields_both`.

---

## File map

| File | Task | Responsibility |
|---|---|---|
| `ops-training-repo/.github/scripts/training/training_apps.py` | 1 | CLI: `changed`, `validate`, `field`, `manifest` |
| `ops-training-repo/.github/scripts/training/requirements.txt` | 3 | `pyyaml==6.0.2` with two `--hash` lines |
| `ops-training-repo/.github/scripts/training/deploy_app.sh` | 2 | Secret, apply, operator wait, rollout, ready-pod check, diagnostics, summary |
| `ops-training-repo/.github/workflows/training-app-check.yml` | 3 | PR check, job `check` |
| `ops-training-repo/.github/workflows/training-app-deploy.yml` | 3 | jobs `detect`, `build`, `deploy`, `pull-check` |
| `ops-training-repo/.github/CODEOWNERS`, `ops-training-repo/README.md` | 7 | admin-facing files |
| `architect/publish_kit.py` | 4 | publish zip builder and input normalizers |
| `architect/webapp.py` | 5 | `deploy_page` context, `_build_succeeded`, `POST /deploy/publish` |
| `architect/templates/deploy.html`, `architect/static/deploy.js` | 6 | Publish panel; legacy section |
| `architect/tests/ops_training_helpers.py` | 1 | shared test helpers (not collected) |
| `architect/tests/test_ops_training_repo.py` | 1, 2, 3, 7 | parent-repo tests (spec 10.3) |
| `architect/tests/test_publish_kit.py` | 4, 5, 6 | course-app tests (spec 10.2) |
| `architect/tests/test_deploy_kit.py:377`, `architect/tests/test_student_path.py:63` | 6 | cache-bust pin `20261208e` → `20261215b` only **(plan resolution: spec 7.9 requires the bump, and these two pre-existing assertions pin the old value; every earlier bump updated them the same way)** |

---

### Task 1: `training_apps.py` validator CLI (code-executor)

**Files:**
- Create: `ops-training-repo/.github/scripts/training/training_apps.py`
- Create: `architect/tests/ops_training_helpers.py`
- Create: `architect/tests/test_ops_training_repo.py` (sections `# ---- changed ----`, `# ---- validate ----`, `# ---- field ----`, `# ---- manifest ----`, `# ---- parity ----`)

**Interfaces:**
- Consumes: `architect.deployer.render_yaml` (tests only, to render canonical `app.yaml`).
- Produces:
  - CLI `python3 training_apps.py {changed --range R | validate DIR [--base-ref SHA] [--pr-author LOGIN] | field DIR {port,healthcheck_path,needs_secret,owner} | manifest DIR --image IMAGE}`. Exit 0 on success, 1 on any reported problem, 2 on argparse usage errors.
  - Module functions:
    - `application(app: str, port: int, health: str, needs_secret: bool, image: str) -> dict` (the 7.7 structure);
    - `yaml_safety_errors(text: str) -> list[str]`;
    - `validate_dir(path: str, base_ref: str | None = None, pr_author: str | None = None) -> tuple[list[str], dict | None]`. It returns error texts without the `ERROR: apps/<app>: ` prefix and, only when there are no errors, the facts dict `{"app", "owner", "port", "healthcheck_path", "needs_secret"}` (`needs_secret` is a bool);
    - `main(argv: list[str] | None = None) -> int`.
  - Helper module `architect/tests/ops_training_helpers.py`:
    - `TOOL` (absolute path of the script), `TEMPLATE`, `APP = "app-3f9a1c"`, `SHA40 = "a" * 40`, `DIGEST = "sha256:" + "b" * 64`, `IMAGE = f"ghcr.io/fubotv/ops_training_repo/{APP}:{SHA40}@{DIGEST}"`, `SENTINEL = "SENTINEL_NOT_A_REAL_KEY_000"`;
    - `run_tool(*args, cwd) -> CompletedProcess` (`[sys.executable, TOOL, *args]`, text, captured, `timeout=60`);
    - `app_yaml_text(name=APP, port=3000, health="/healthz", secret=True) -> str` (`render_yaml(TEMPLATE, name, "training", "IMAGE_SET_BY_WORKFLOW", port, f"{name}-training.tools.fubotv.net", health, ["OPENWEATHER_API_KEY"] if secret else [])`);
    - `make_app(parent: Path, name=APP, owner="octo-cat\n", yaml_text=None, secret=True) -> Path` (writes `Dockerfile` = `FROM node:20-alpine\n`, `OWNER`, `app.yaml`, `.env.example` = `OPENWEATHER_API_KEY=\n`, `src/app-server.js` = `app.get('/healthz', h);\napp.listen(3000);\n`);
    - `init_repo(tmp_path) -> Path` (`git init -b main`, local `user.name`/`user.email` set to `test`/`test@example.invalid`, `commit.gpgsign false`, a first commit of `README.md`);
    - `git(repo, *args) -> str`; `commit_all(repo, msg) -> str` (returns the new HEAD SHA);
    - `expected_application(app, port, health, needs_secret, image) -> dict`. This is a literal dict, written independently of the script, equal to spec 7.7: `apiVersion`, `kind`, `metadata{name,namespace}`, `spec{image, replicas: 1, resources{requests{cpu: "50m", memory: "64Mi"}, limits{memory: "128Mi"}}, ports[{name: "http", containerPort}], healthcheck{path, portName: "http"}, [env[{name: "OPENWEATHER_API_KEY", valueFrom{secretKeyRef{name: f"{app}-openweather", key: "OPENWEATHER_API_KEY", optional: True}}}]], ingress{enabled: True, host, path: "/", portName: "http", tls{certificateArn}}}`, with the keys in that order.

**Error texts** (each printed as `ERROR: apps/<app>: <text>` on stderr, in this check order; `<app>` is `os.path.basename(os.path.normpath(DIR))`; spec-worded texts are marked S, all others are a **(plan resolution)**):

| Check | Text |
|---|---|
| 1 | `folder name must look like app-xxxxxx (6 lowercase hex digits)` |
| 2 | `symlinks are not allowed: <rel>` (one line per link, any depth, dirs included, never followed) / `folder is larger than 5 MiB` |
| 3 | `file is not allowed (it may hold a secret): <rel>` |
| 4 | `file looks like it contains a credential (a long hex string): <rel>` (never the matched text) |
| 5 | `Dockerfile is missing` |
| 6 | S `OWNER file is missing or invalid: it must hold the owner's GitHub username on one line` |
| 7 | `app.yaml is missing` / `app.yaml is not valid YAML (line <n>)` / `app.yaml: aliases and anchors are not allowed` / `app.yaml: explicit tags are not allowed` / `app.yaml: merge keys (<<) are not allowed` / `app.yaml: mapping keys must be single values, not lists or maps` / `app.yaml: duplicate key in a mapping` / `app.yaml: only one YAML document is allowed` |
| 8 | `app.yaml: containerPort must be a whole number from 1024 to 65535` / `app.yaml: healthcheck path must start with / and use only letters, digits and . _ ~ / -` / `app.yaml: only containerPort and the healthcheck path may differ from the generated file` |
| 9 | `--base-ref must be a 40-character commit SHA` / `base commit is not available; cannot check OWNER` / `the OWNER file on the base commit is invalid; ask an instructor` / S `OWNER cannot change in a PR; ask an instructor.` / S `Only the owner (<base login>) can change this app; an instructor can merge it instead.` / S `The PR author must be the GitHub user named in OWNER.` |

Rules that the spec leaves open **(plan resolution)**:
- If check 2 finds any symlink or the size is over the cap, checks 4, 6, 7, 8 and 9 are skipped, because nothing may be read or parsed. Checks 1, 3 and 5 look only at names, so they still run.
- Size = sum of `os.lstat().st_size` over the regular files from `os.walk(followlinks=False)`. Exactly 5242880 bytes passes.
- OWNER parsing: decode as UTF-8, remove one trailing `\n` and then one trailing `\r`. No `\n` or `\r` may remain. Then `strip(" \t").lower()` and fullmatch `LOGIN_RE`. The base OWNER is parsed by the same rule.
- Check 8 runs only if check 7 found nothing.
  - Read `port = spec.ports[0].containerPort` and `health = spec.healthcheck.path` defensively; `needs_secret = "env" in spec`.
  - Port and health each get their own message.
  - If both are valid, compare the document with `application(folder, port, health, needs_secret, IMAGE_PLACEHOLDER)` using an exact deep compare: dict key sets equal, lists of equal length, and scalars must satisfy `type(a) is type(b) and a == b`.
  - Any mismatch, or a document that is not a mapping, gives the "only containerPort…" text.
- Check 9 runs only if check 6 passed.
  - `--base-ref` must fullmatch `[0-9a-f]{40}`.
  - Repo root: `git rev-parse --show-toplevel` run in DIR. `rel` is DIR relative to that root, with `/` separators.
  - Fail closed if `git cat-file -e <sha>^{commit}` fails.
  - The base OWNER exists iff `git cat-file -e <sha>:<rel>/OWNER` succeeds. Read it with `git show`.
- `changed`:
  - `--range` must fullmatch `[0-9a-f]{40}\.\.[0-9a-f]{40}`, otherwise print `ERROR: --range must be two 40-character commit SHAs joined by ..`.
  - A bad path prints `ERROR: <path>: changed path is not inside a valid apps/app-xxxxxx/ folder` (every bad path, nothing on stdout).
  - NOTICE lines go to stderr. Stdout is `json.dumps(sorted(set(names)), separators=(",", ":"))` plus a newline. The deleted-folder test is `os.path.isdir(<toplevel>/apps/<name>)`.
- `field` and `manifest` call `validate_dir(DIR)` with no base ref. On errors they print them and exit 1 with empty stdout. `field` prints only the value: `needs_secret` prints `yes`/`no`, `port` prints the integer.
- `manifest`:
  - The image must fullmatch `ghcr\.io/fubotv/ops_training_repo/<folder>:[0-9a-f]{40}@sha256:[0-9a-f]{64}`, otherwise print `ERROR: apps/<app>: --image must be ghcr.io/fubotv/ops_training_repo/<app>:<40-hex sha>@sha256:<64-hex digest>`.
  - Output is `json.dumps(application(...), indent=2, sort_keys=True)` plus a newline.

The YAML event scan (spec 7.5 check 7) is an algorithm the tests do not fully determine, so it is pinned here. Each message is reported once, in first-seen order. A `yaml.YAMLError` stops the scan with the "not valid YAML (line `problem_mark.line + 1`)" text:

```
stack = []   # ["map", expecting_key, seen_keys] or ["seq"]
for ev in yaml.parse(text, Loader=yaml.SafeLoader):
    count DocumentStartEvent
    AliasEvent, or getattr(ev, "anchor", None) is not None  -> anchors/aliases
    getattr(ev, "tag", None) is not None                    -> explicit tags
    if ev is a node (Scalar/MappingStart/SequenceStart/Alias) and stack and stack[-1][0] == "map":
        if stack[-1][1]:                                    # this node is a key
            not a ScalarEvent                               -> non-scalar key
            elif ev.value == "<<"                           -> merge key
            elif ev.value in stack[-1][2]                   -> duplicate key   (decoded value, so "n\x61me" == name)
            else add ev.value to stack[-1][2]
        stack[-1][1] = not stack[-1][1]
    MappingStart -> push ["map", True, set()];  SequenceStart -> push ["seq"];  *End -> pop
documents > 1 -> one document only
```

`yaml.safe_load` runs only after a scan with no errors.

- [ ] **Step 1: Write the helpers module and the failing tests.** Use the helpers above. Every test below builds its folder under `tmp_path / "apps"` and runs the tool with `cwd=tmp_path` and the relative path `apps/<name>`. Unless a test says otherwise, `make_app` writes OWNER `octo-cat`, port 3000, `/healthz` and the secret.

```python
# ---- changed ----
def test_changed_lists_sorted_unique(tmp_path):        # one commit touches apps/app-bbbbbb/x and apps/app-aaaaaa/{y,z}
    assert r.returncode == 0 and r.stdout == '["app-aaaaaa","app-bbbbbb"]\n'
def test_changed_rejects_root_and_bad_names(tmp_path): # apps/README.md and apps/My-App/x changed
    assert r.returncode == 1 and r.stdout == ""
    assert "ERROR: apps/README.md: changed path is not inside a valid apps/app-xxxxxx/ folder" in r.stderr
    assert "ERROR: apps/My-App/x: changed path is not inside a valid apps/app-xxxxxx/ folder" in r.stderr
def test_changed_deleted_folder_notice(tmp_path):      # apps/app-cccccc removed entirely; apps/app-aaaaaa edited
    assert r.returncode == 0 and r.stdout == '["app-aaaaaa"]\n'
    assert "NOTICE: apps/app-cccccc was deleted; its Application is not removed automatically." in r.stderr
def test_changed_rename_across_folders_yields_both(tmp_path):  # git mv apps/app-aaaaaa/src/a.js apps/app-bbbbbb/src/a.js; both folders keep other files
    assert r.stdout == '["app-aaaaaa","app-bbbbbb"]\n'
def test_changed_ignores_paths_outside_apps(tmp_path): # only README.md changed
    assert r.returncode == 0 and r.stdout == "[]\n"
def test_changed_range_must_be_two_shas(tmp_path):     # --range HEAD~1..HEAD
    assert r.returncode == 1 and "ERROR: --range must be two 40-character commit SHAs joined by .." in r.stderr

# ---- validate ----
def test_validate_ok_prints_owner(tmp_path):
    assert (r.returncode, r.stdout, r.stderr) == (0, "OK apps/app-3f9a1c owner=octo-cat\n", "")
def test_validate_ok_without_secret(tmp_path):         # make_app(secret=False)
    assert r.returncode == 0
@pytest.mark.parametrize("name", ["app-3F9A1C", "app-3f9a1", "myapp-3f9a1c", "app-3f9a1c0"])
def test_validate_bad_folder_name(tmp_path, name):     # yaml rendered with name=name
    assert r.returncode == 1
    assert f"ERROR: apps/{name}: folder name must look like app-xxxxxx (6 lowercase hex digits)" in r.stderr
def test_validate_reports_every_failure(tmp_path):     # add .env, delete Dockerfile, OWNER "a--b\n"
    lines = r.stderr.splitlines()
    assert len(lines) == 3 and all(l.startswith("ERROR: apps/app-3f9a1c: ") for l in lines)
def test_validate_symlinks_rejected_and_not_followed(tmp_path):  # OWNER -> ../../outside.txt ("octo-cat\n"); src/link -> /etc
    assert r.returncode == 1 and sorted(r.stderr.splitlines()) == [
        "ERROR: apps/app-3f9a1c: symlinks are not allowed: OWNER",
        "ERROR: apps/app-3f9a1c: symlinks are not allowed: src/link"]
def test_validate_oversize_rejected_before_parsing(tmp_path):    # Dockerfile padded to 5242881 bytes; app.yaml = billion-laughs alias bomb
    assert r.returncode == 1 and r.stderr == "ERROR: apps/app-3f9a1c: folder is larger than 5 MiB\n"
def test_validate_size_cap_is_inclusive(tmp_path):     # pad.txt sized so the folder total == 5242880 (spaces)
    assert r.returncode == 0
@pytest.mark.parametrize("rel", [".env", ".env.local", ".npmrc", ".netrc", "server.pem", "tls.key",
                                 "store.p12", "store.pfx", "id_rsa", "id_rsa.pub", "src/.env"])
def test_validate_forbidden_files(tmp_path, rel):
    assert f"ERROR: apps/app-3f9a1c: file is not allowed (it may hold a secret): {rel}" in r.stderr
@pytest.mark.parametrize("n,ok", [(31, True), (32, False), (63, False), (64, True), (65, False)])
def test_validate_hex_run(tmp_path, n, ok):           # src/config.js = f"const k = '{('ab12'*20)[:n]}';\n"
    assert (r.returncode == 0) is ok
    if not ok:
        assert "file looks like it contains a credential (a long hex string): src/config.js" in r.stderr
        assert ("ab12" * 20)[:n] not in r.stderr
def test_validate_missing_dockerfile(tmp_path):
    assert "ERROR: apps/app-3f9a1c: Dockerfile is missing" in r.stderr
@pytest.mark.parametrize("content,owner", [(b"octo-cat\n", "octo-cat"), (b"Octo-Cat\n", "octo-cat"),
    (b"octo-cat", "octo-cat"), (b"octo-cat\r\n", "octo-cat"), (b"  octo-cat \n", "octo-cat"), (b"x" * 39 + b"\n", "x" * 39)])
def test_validate_owner_valid(tmp_path, content, owner):
    assert r.stdout == f"OK apps/app-3f9a1c owner={owner}\n"
@pytest.mark.parametrize("content", [b"", b"\n", b"a--b\n", b"-a\n", b"a-\n", b"x" * 40 + b"\n",
                                     b"one\ntwo\n", b"octo cat\n", b"\xff\n", b"octo-cat\n\n"])
def test_validate_owner_invalid(tmp_path, content):
    assert ("ERROR: apps/app-3f9a1c: OWNER file is missing or invalid: it must hold the owner's "
            "GitHub username on one line") in r.stderr
# YAML safety: (name, transform of canonical text, expected text). Use str.replace on the canonical text.
YAML_REJECT = [
    ("anchor", ("  replicas: 1\n", "  replicas: &r 1\n"), "app.yaml: aliases and anchors are not allowed"),
    ("alias", ("  namespace: training\n", "  namespace: &ns training\n  x: *ns\n"), "app.yaml: aliases and anchors are not allowed"),
    ("merge_inline", ("  replicas: 1\n", "  <<: {replicas: 1}\n"), "app.yaml: merge keys (<<) are not allowed"),
    ("tag", ("  replicas: 1\n", '  replicas: !!int "1"\n'), "app.yaml: explicit tags are not allowed"),
    ("dup", ("  replicas: 1\n", "  replicas: 1\n  replicas: 1\n"), "app.yaml: duplicate key in a mapping"),
    ("dup_escaped", ("  name: app-3f9a1c\n", '  name: app-3f9a1c\n  "n\\x61me": app-ffffff\n'), "app.yaml: duplicate key in a mapping"),
    ("nonscalar_key", ("kind: Application\n", "kind: Application\n? [a, b]\n: c\n"), "app.yaml: mapping keys must be single values, not lists or maps"),
    ("two_docs", (None, "\n---\nkind: Application\n"), "app.yaml: only one YAML document is allowed"),   # None = append
    ("replicas_true", ("  replicas: 1\n", "  replicas: true\n"), "app.yaml: only containerPort and the healthcheck path may differ from the generated file"),
    ("replicas_str", ("  replicas: 1\n", '  replicas: "1"\n'), "app.yaml: only containerPort and the healthcheck path may differ from the generated file"),
    ("port_float", ("containerPort: 3000\n", "containerPort: 3000.0\n"), "app.yaml: containerPort must be a whole number from 1024 to 65535"),
    ("port_low", ("containerPort: 3000\n", "containerPort: 80\n"), "app.yaml: containerPort must be a whole number from 1024 to 65535"),
    ("port_high", ("containerPort: 3000\n", "containerPort: 65536\n"), "app.yaml: containerPort must be a whole number from 1024 to 65535"),
    ("health_junk", ("path: /healthz\n", "path: PORT\n"), "app.yaml: healthcheck path must start with / and use only letters, digits and . _ ~ / -"),
    ("wrong_name", ("  name: app-3f9a1c\n", "  name: app-ffffff\n"), "app.yaml: only containerPort and the healthcheck path may differ from the generated file"),
    ("wrong_ns", ("  namespace: training\n", "  namespace: default\n"), "app.yaml: only containerPort and the healthcheck path may differ from the generated file"),
    ("wrong_host", ("host: app-3f9a1c-training", "host: evil-training"), "app.yaml: only containerPort and the healthcheck path may differ from the generated file"),
    ("real_image", ("image: IMAGE_SET_BY_WORKFLOW", "image: ghcr.io/x/y:1"), "app.yaml: only containerPort and the healthcheck path may differ from the generated file"),
    ("extra_key", ("  replicas: 1\n", "  replicas: 1\n  hostNetwork: true\n"), "app.yaml: only containerPort and the healthcheck path may differ from the generated file"),
    ("optional_false", ("optional: true", "optional: false"), "app.yaml: only containerPort and the healthcheck path may differ from the generated file"),
    ("other_env", ("- name: OPENWEATHER_API_KEY", "- name: AWS_SECRET"), "app.yaml: only containerPort and the healthcheck path may differ from the generated file"),
    ("bad_yaml", (None, "spec: [\n"), "app.yaml is not valid YAML (line"),
]
@pytest.mark.parametrize("name,transform,text", YAML_REJECT, ids=[c[0] for c in YAML_REJECT])
def test_validate_yaml_rejected(tmp_path, name, transform, text):
    assert r.returncode == 1 and f"ERROR: apps/app-3f9a1c: {text}" in r.stderr
YAML_ACCEPT = [("comment", (None, "# hostNetwork: true\n")), ("quoted_key", ("kind: Application\n", '"kind": Application\n')),
               ("escaped_value", ("kind: Application\n", 'kind: "Applic\\x61tion"\n')), ("port_8080", ("containerPort: 3000\n", "containerPort: 8080\n")),
               ("health_root", ("path: /healthz\n", "path: /\n"))]
@pytest.mark.parametrize("name,transform", YAML_ACCEPT, ids=[c[0] for c in YAML_ACCEPT])
def test_validate_yaml_accepted(tmp_path, name, transform):
    assert r.returncode == 0
@pytest.mark.parametrize("content,text", [(None, "app.yaml is missing"),
    ("", "app.yaml: only containerPort and the healthcheck path may differ from the generated file")])
def test_validate_missing_and_empty_app_yaml(tmp_path, content, text):   # None = delete app.yaml
    assert r.returncode == 1 and f"ERROR: apps/app-3f9a1c: {text}" in r.stderr
# owner / author rules (git repos built with init_repo + commit_all; BASE = SHA before the change)
def test_validate_new_folder_author_must_equal_owner(tmp_path):    # --base-ref BASE --pr-author mallory
    assert "ERROR: apps/app-3f9a1c: The PR author must be the GitHub user named in OWNER." in r.stderr
def test_validate_new_folder_author_case_insensitive(tmp_path):    # --pr-author Octo-Cat
    assert r.returncode == 0
def test_validate_existing_folder_non_owner(tmp_path):             # base has the folder; head edits src; --pr-author mallory
    assert ("ERROR: apps/app-3f9a1c: Only the owner (octo-cat) can change this app; "
            "an instructor can merge it instead.") in r.stderr
def test_validate_owner_change_rejected(tmp_path):                 # head OWNER mallory; --base-ref only
    assert "ERROR: apps/app-3f9a1c: OWNER cannot change in a PR; ask an instructor." in r.stderr
def test_validate_owner_case_change_allowed(tmp_path):             # base "octo-cat\n", head "OCTO-CAT\n"; --pr-author octo-cat
    assert r.stdout == "OK apps/app-3f9a1c owner=octo-cat\n"
def test_validate_base_ref_unknown_commit(tmp_path):               # --base-ref "f"*40
    assert "ERROR: apps/app-3f9a1c: base commit is not available; cannot check OWNER" in r.stderr
def test_validate_base_ref_must_be_sha(tmp_path):                  # --base-ref HEAD
    assert "ERROR: apps/app-3f9a1c: --base-ref must be a 40-character commit SHA" in r.stderr

# ---- field ----
@pytest.mark.parametrize("name,secret,out", [("port", True, "3000\n"), ("healthcheck_path", True, "/healthz\n"),
    ("needs_secret", True, "yes\n"), ("needs_secret", False, "no\n"), ("owner", True, "octo-cat\n")])
def test_field_values(tmp_path, name, secret, out):
    assert (r.returncode, r.stdout) == (0, out)
def test_field_fails_on_invalid_folder(tmp_path):      # Dockerfile removed
    assert r.returncode == 1 and r.stdout == ""

# ---- manifest ----
def test_manifest_equals_application_from_constants(tmp_path):
    assert json.loads(r.stdout) == expected_application(APP, 3000, "/healthz", True, IMAGE)
def test_manifest_without_secret_has_no_env(tmp_path):
    assert json.loads(r.stdout) == expected_application(APP, 3000, "/healthz", False, IMAGE)
    assert "env" not in json.loads(r.stdout)["spec"]
def test_manifest_ignores_extra_bytes(tmp_path):       # comment "# MARKER_FROM_LEARNER" + quoted-key variant
    assert r_variant.stdout == r_canonical.stdout and "MARKER_FROM_LEARNER" not in r_variant.stdout
@pytest.mark.parametrize("image", [IMAGE.replace(SHA40, "a" * 39), IMAGE.replace(APP, "app-ffffff"),
    IMAGE.split("@")[0], IMAGE.replace("ghcr.io/fubotv", "ghcr.io/evil"), IMAGE.upper(), IMAGE + "\n"])
def test_manifest_rejects_bad_image(tmp_path, image):
    assert r.returncode == 1 and r.stdout == ""

# ---- parity ----
@pytest.mark.skipif(shutil.which("kind") is None or shutil.which("kubectl") is None, reason="kind/kubectl not installed")
def test_parity_kubectl_reads_yaml_like_python(tmp_path_factory):
    # For every YAML_ACCEPT variant and the canonical text (with and without secret):
    assert kubectl_view == yaml.safe_load(text)
```

The parity test owns its cluster:
- `kind create cluster --name ops-training-parity --wait 120s --kubeconfig <tmp>/kc`, then `kubectl --kubeconfig <tmp>/kc apply -f <stub CRD>`.
- The stub CRD: group `app.smo.tools.fubotv.net`, version `v1alpha1` (served and storage), kind `Application`, plural `applications`, `scope: Namespaced`, schema `{type: object, x-kubernetes-preserve-unknown-fields: true}`.
- For each text: `kubectl --kubeconfig <tmp>/kc apply --dry-run=client -o json -f <file>`. From the output remove `metadata.annotations["kubectl.kubernetes.io/last-applied-configuration"]`, and then `metadata.annotations` if it is empty. The result is `kubectl_view`.
- `kind delete cluster --name ops-training-parity` runs in a `finally`.

- [ ] **Step 2: Run the tests and confirm they fail.** `python3 -m pytest architect/tests/test_ops_training_repo.py -q`. Expected: every test fails with a non-zero tool exit (the script does not exist yet); the parity test is SKIPPED if kind is absent.
- [ ] **Step 3: Implement `training_apps.py`.** Use the signatures, constants (Global Constraints), error table, rules and scan algorithm above. Shebang `#!/usr/bin/env python3`, mode 0755. Use stdlib plus `yaml` only, with Python 3.12-compatible syntax. Run git through `subprocess.run([...], capture_output=True, text=True)` (no shell) and put `--` before pathspecs.
- [ ] **Step 4: Run the tests and confirm they pass.** `python3 -m pytest architect/tests/test_ops_training_repo.py -q`. Expected: all pass; parity is skipped only without kind.
- [ ] **Step 5: Commit.** `git add ops-training-repo/.github/scripts/training/training_apps.py architect/tests/ops_training_helpers.py architect/tests/test_ops_training_repo.py && git commit -m "ops-training-repo: training_apps.py validator (changed/validate/field/manifest) with tests"`

---

### Task 2: `deploy_app.sh` with a mock kubectl (code-executor)

**Files:**
- Create: `ops-training-repo/.github/scripts/training/deploy_app.sh` (mode 0755)
- Modify: `architect/tests/test_ops_training_repo.py` (append section `# ---- deploy_app.sh ----`)

**Interfaces:**
- Consumes: Task 1's CLI (`field DIR needs_secret|owner`, `manifest DIR --image IMAGE`), found at `"$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/training_apps.py"` and run with `python3`.
- Produces: `deploy_app.sh`, which reads env `APP`, `IMAGE`, `APP_DIR`, `OPENWEATHER_API_KEY` and `GITHUB_STEP_SUMMARY` (if unset, the summary goes to stdout). Test overrides: `KUBECTL` (default `kubectl`), `OPERATOR_TIMEOUT_S=120`, `ROLLOUT_TIMEOUT_S=300`, `READY_TIMEOUT_S=120`, `POLL_S=5`. Exit 0 means deployed; 1 means failed.

Contract, beyond spec 7.6 **(plan resolution where the spec is silent)**:
- Line 1 is `#!/usr/bin/env bash`. The first two statements are `set -euo pipefail`, then exactly `key="${OPENWEATHER_API_KEY-}"; unset OPENWEATHER_API_KEY`. Comments may sit between the shebang and `set`.
- Next, `APP` must fullmatch `app-[0-9a-f]{6}` and equal `basename "$APP_DIR"`. Otherwise print `ERROR: APP must be app-xxxxxx and match the folder name of APP_DIR` and exit 1 before any kubectl call.
- All kubectl calls go through `k() { "$KUBECTL" --context "$CTX" -n "$NS" "$@"; }`, with `CTX=vat-dev` and `NS=training`. The exact argv after that prefix (the mock depends on it):

| Phase | argv after `--context vat-dev -n training` |
|---|---|
| secret | `create secret generic $APP-openweather --from-file=OPENWEATHER_API_KEY=/dev/stdin --dry-run=client -o yaml`, piped to `apply --server-side --force-conflicts --field-manager=ops-training-deploy -f -` |
| apply | `apply -f -` (stdin = `manifest` output) |
| operator (poll) | `get deployment $APP -o jsonpath={.spec.template.spec.containers[*].image}` (non-zero exit = not yet; keep polling) |
| rollout | `rollout status deployment/$APP --timeout=${ROLLOUT_TIMEOUT_S}s` |
| selector | `get deployment $APP -o json` → `.spec.selector.matchLabels` as `k=v` pairs sorted by key, joined by `,` (parsed with `python3 -c`) |
| ready (poll) | `get pods -l $SELECTOR -o json` → ready if any pod has condition `Ready`=`True` and any `status.containerStatuses[].imageID` ends with `@$DIGEST` |
| diagnostics | `get application/$APP deployment/$APP -o wide` (failure ignored); then `get pods -l $SELECTOR -o json`, printing one line per pod: `pod <name> phase=<phase> waiting=<reasons joined by , or ->`. If there is no selector, print `no pods selected: deployment/$APP not found`. |

- Polling loops try first, then check the deadline (`SECONDS`), then `sleep "$POLL_S"`.
- Failure texts go to stderr, then diagnostics go to stdout, then `exit 1`:
  - `ERROR: $APP: the operator did not update deployment/$APP to the new image within ${OPERATOR_TIMEOUT_S}s`
  - `ERROR: $APP: rollout did not complete`
  - `ERROR: $APP: no ready pod runs the new image within ${READY_TIMEOUT_S}s`
- Empty key with `NEEDS_SECRET=yes`: print `ERROR: OPENWEATHER_API_KEY is not set for environment training-dev; ask an admin` to stderr and exit 1 before any kubectl call.
- Key trimming: remove every `\r`, then strip leading and trailing `[[:space:]]`.
- Success summary, appended to `${GITHUB_STEP_SUMMARY:-/dev/stdout}`:

```
## Deployed <APP>
- Owner: <owner>
- Image: <IMAGE>
- URL: https://<APP>-training.tools.fubotv.net/
- Seconds: secret <n>, apply <n>, operator <n>, rollout <n>, ready <n>, total <n>

The app is running. DNS for a new address can take a few minutes to appear. If the link does not open yet, wait 2 to 3 minutes and try again; opening it too early can make your computer remember the failure.
```

  `secret` is `0` when the phase is skipped.

The mock kubectl lives in the test file as the string `MOCK_KUBECTL`. Its shebang is `#!{sys.executable}`, and it is written to `<tmp>/bin/kubectl` with mode 0755. Behaviour:
- Append one JSON line `{"argv": argv[1:], "stdin": <text or null>, "env_has_key": "OPENWEATHER_API_KEY" in os.environ}` to `$MOCK_LOG`. Read stdin only when argv holds `-f` followed by `-`, or an arg ending in `=/dev/stdin`.
- Load `$MOCK_SCENARIO`, a JSON object with keys `images`, `rollout_rc`, `labels` and `pods`, then answer by the argv after the 4-item prefix:
  - `create secret generic …`: print `apiVersion: v1\nkind: Secret\nmetadata:\n  name: <name>\ndata:\n  OPENWEATHER_API_KEY: <base64 of stdin>\n`.
  - `apply --server-side …`: print `secret/<name> serverside-applied`.
  - `apply -f -`: write stdin to `$MOCK_DIR/applied.json` and print `configured`.
  - `get deployment <app> -o jsonpath=…`: print `images`.
  - `rollout status …`: exit `rollout_rc`.
  - `get deployment <app> -o json`: print `{"spec":{"selector":{"matchLabels": labels}}}`.
  - `get pods -l … -o json`: print `{"items": pods}`.
  - `get application/… deployment/… -o wide`: print `NAME READY`.
  - Anything else: exit 3 with `mock: unexpected` on stderr.

The test runner `run_deploy(tmp_path, scenario, key=SENTINEL, secret=True, **env)`:
- builds `make_app(tmp_path/"apps", secret=secret)`;
- sets env `APP=app-3f9a1c`, `IMAGE=IMAGE`, `APP_DIR=<abs path>`, `KUBECTL=<tmp>/bin/kubectl`, `PATH=<tmp>/bin:<dirname(sys.executable)>:$PATH`, `MOCK_LOG`, `MOCK_SCENARIO`, `MOCK_DIR`, `GITHUB_STEP_SUMMARY=<tmp>/summary.md`, `OPERATOR_TIMEOUT_S=2`, `ROLLOUT_TIMEOUT_S=5`, `READY_TIMEOUT_S=2`, `POLL_S=0`, and the key (omitted when `key is None`);
- runs `bash deploy_app.sh` with `stdin=DEVNULL` and `timeout=60`;
- returns `(proc, records, summary_text)`.

`OK` scenario: `images = "ghcr.io/fubotv/ops_training_repo/app-3f9a1c@" + DIGEST`, `rollout_rc = 0`, `labels = {"app": "app-3f9a1c"}`, and one pod `app-3f9a1c-abc` with phase `Running`, condition `Ready=True`, and `containerStatuses[0].imageID = "ghcr.io/...@" + DIGEST`.

- [ ] **Step 1: Write the failing tests.**

```python
def test_deploy_sh_happy_path(tmp_path):
    p, recs, summary = run_deploy(tmp_path, OK)
    assert p.returncode == 0
    assert all(r["argv"][:4] == ["--context", "vat-dev", "-n", "training"] for r in recs)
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
    assert DNS_NOTE in summary            # the exact spec 7.6 text
def test_deploy_sh_key_trimmed(tmp_path):                 # key = "  " + SENTINEL + "\r\n"
    assert creates[0]["stdin"] == SENTINEL
@pytest.mark.parametrize("key", [None, "", "  \r\n"])
def test_deploy_sh_empty_key_fails_before_any_kubectl(tmp_path, key):
    assert p.returncode == 1 and recs == []
    assert "OPENWEATHER_API_KEY is not set for environment training-dev; ask an admin" in p.stderr
def test_deploy_sh_no_secret_skips_secret_even_without_key(tmp_path):   # secret=False, key=None
    assert p.returncode == 0
    assert not any(r["argv"][4] == "create" or "--server-side" in r["argv"] for r in recs)
    assert "env" not in json.loads(applied)["spec"] and "- Seconds: secret 0," in summary
def test_deploy_sh_operator_timeout(tmp_path):            # images = "ghcr.io/...@sha256:" + "c"*64
    assert p.returncode == 1
    assert "did not update deployment/app-3f9a1c to the new image within 2s" in p.stderr
    assert any(r["argv"][4:] == ["get", "application/app-3f9a1c", "deployment/app-3f9a1c", "-o", "wide"] for r in recs)
    assert not any(r["argv"][4] == "rollout" for r in recs) and not any("logs" in r["argv"] for r in recs)
def test_deploy_sh_rollout_failure(tmp_path):             # rollout_rc = 1
    assert p.returncode == 1 and "rollout did not complete" in p.stderr
def test_deploy_sh_not_ready_pod(tmp_path):               # pod Ready=False
    assert p.returncode == 1 and "no ready pod runs the new image within 2s" in p.stderr
def test_deploy_sh_err_image_pull_in_diagnostics(tmp_path):  # pod phase Pending, waiting reason ErrImagePull, not ready
    assert "pod app-3f9a1c-abc phase=Pending waiting=ErrImagePull" in p.stdout
def test_deploy_sh_digest_on_second_container_counts(tmp_path):  # images "sidecar:1 ghcr...@DIGEST"; imageID on containerStatuses[1]
    assert p.returncode == 0
def test_deploy_sh_app_dir_mismatch(tmp_path):            # APP=app-000000
    assert p.returncode == 1 and recs == []
def test_deploy_sh_text_rules():
    text = open(DEPLOY_SH).read(); stmts = [l for l in text.splitlines()[1:] if l.strip() and not l.lstrip().startswith("#")]
    assert stmts[0] == "set -euo pipefail"
    assert stmts[1] == 'key="${OPENWEATHER_API_KEY-}"; unset OPENWEATHER_API_KEY'
    assert "set -x" not in text and not re.search(r"\b(logs|curl|wget|nslookup|dig|getent)\b", text)
    assert os.access(DEPLOY_SH, os.X_OK)
@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
def test_deploy_sh_shellcheck():
    assert subprocess.run(["shellcheck", DEPLOY_SH]).returncode == 0
```

- [ ] **Step 2: Run the tests and confirm they fail.** `python3 -m pytest architect/tests/test_ops_training_repo.py -q -k deploy_sh`. Expected: FAIL (file missing).
- [ ] **Step 3: Implement `deploy_app.sh`.** Follow spec 7.6 and the contract table above: phases timed with `SECONDS`, `key=""; unset key` after the secret phase in every branch, and no app host lookups.
- [ ] **Step 4: Run the tests and confirm they pass.** Same command. Expected: PASS; shellcheck is skipped only if absent.
- [ ] **Step 5: Commit.** `git add ops-training-repo/.github/scripts/training/deploy_app.sh architect/tests/test_ops_training_repo.py && git commit -m "ops-training-repo: deploy_app.sh (stdin secret, digest-checked rollout) with mock-kubectl tests"`

---

### Task 3: Workflows and hash-pinned requirements (code-executor)

**Files:**
- Create: `ops-training-repo/.github/workflows/training-app-check.yml`, `ops-training-repo/.github/workflows/training-app-deploy.yml`, `ops-training-repo/.github/scripts/training/requirements.txt`
- Modify: `architect/tests/test_ops_training_repo.py` (append section `# ---- workflows ----`)

**Interfaces:**
- Consumes: Task 1's CLI and Task 2's `deploy_app.sh` env contract.
- Produces:
  - workflow names `training-app-check` and `training-app-deploy`; job ids `check` / `detect`, `build`, `deploy`, `pull-check`;
  - step ids `scope` (check), `apps` (detect), `digest` (build), `image` and `guard` (deploy), `pods` and `pull-scan` (pull-check);
  - artifact `image-<app>` holding `image.txt` (one line, `$IMAGE@sha256:<64hex>`).

Action SHAs: for each of `actions/checkout`, `actions/setup-python`, `actions/upload-artifact`, `actions/download-artifact` and `aws-actions/configure-aws-credentials`:
- `tag=$(gh api repos/<o>/<r>/releases/latest --jq .tag_name)`;
- `gh api repos/<o>/<r>/git/ref/tags/$tag --jq '.object.type+" "+.object.sha'`. If the type is `tag`, dereference it with `gh api repos/<o>/<r>/git/tags/<sha> --jq .object.sha`.
- Write `uses: <o>/<r>@<40hex> # <tag>`. Record the five lines in `.claude/ops-repo-work/action-shas.txt`.

PyYAML hashes:
- From `https://pypi.org/pypi/PyYAML/6.0.2/json`, take `digests.sha256` of the file whose name contains `cp312-cp312-manylinux_2_17_x86_64` and of the sdist ending in `.tar.gz`.
- `requirements.txt` is exactly three lines: `pyyaml==6.0.2 \`, `    --hash=sha256:<wheel> \`, `    --hash=sha256:<sdist>`.
- Verify with `python3 -m pip download --require-hashes --no-deps --only-binary=:all: --platform manylinux_2_17_x86_64 --python-version 3.12 --implementation cp -r ops-training-repo/.github/scripts/training/requirements.txt -d .claude/ops-repo-work/pipdl`. Expected exit 0.

Common blocks:
- **Python setup** = `actions/setup-python` with `python-version: "3.12"`, then a run step `pip install --require-hashes -r <requirements path>`.
- **AWS** = `aws-actions/configure-aws-credentials` with `role-to-assume: ${{ vars.TRAINING_DEPLOY_ROLE_ARN }}` and `aws-region: us-east-1`, then a run step `aws eks update-kubeconfig --name vat-development-blue --region us-east-1 --alias vat-dev --kubeconfig "$RUNNER_TEMP/kubeconfig"` followed by `echo "KUBECONFIG=$RUNNER_TEMP/kubeconfig" >> "$GITHUB_ENV"`.

**`training-app-check.yml`**: `on: pull_request: branches: [main]`. Job `check`: `runs-on: ubuntu-24.04`, `permissions: {contents: read}`, `timeout-minutes: 15`, job `env: {BASE: ${{ github.event.pull_request.base.sha }}, HEAD: ${{ github.event.pull_request.head.sha }}, PR_AUTHOR: ${{ github.event.pull_request.user.login }}}`.

| Step | Content |
|---|---|
| checkout | `ref: ${{ github.event.pull_request.head.sha }}`, `fetch-depth: 0` |
| setup-python | 3.12 |
| tools | `git show "$BASE:.github/scripts/training/training_apps.py" > "$RUNNER_TEMP/training_apps.py"`, `git show "$BASE:.github/scripts/training/requirements.txt" > "$RUNNER_TEMP/requirements.txt"`, `pip install --require-hashes -r "$RUNNER_TEMP/requirements.txt"` |
| `scope` | `git diff --name-only -z --no-renames "$BASE...$HEAD" > "$RUNNER_TEMP/changed.z"`. Read it NUL-delimited. Every path must match `^apps/([^/]+)/.+$` with one captured name for all paths, and there must be at least one path. Otherwise `echo "Learner PRs may change files in exactly one apps/<app>/ folder and nothing else." >&2; exit 1`. On success `echo "app=<name>" >> "$GITHUB_OUTPUT"`. |
| validate | env `APP: ${{ steps.scope.outputs.app }}`; `python3 "$RUNNER_TEMP/training_apps.py" validate "apps/$APP" --base-ref "$BASE" --pr-author "$PR_AUTHOR"` |
| build | env `APP` as above; `docker build --platform linux/amd64 "apps/$APP"` |

**`training-app-deploy.yml`**:
- Triggers:
  - `push: {branches: [main], paths: ['apps/**']}`;
  - `workflow_dispatch: {inputs: {app: {description: "App folder name, for example app-3f9a1c", required: true, type: string}}}`;
  - `schedule: [{cron: '17 13 * * 1-5'}]`.
- `detect`: `if: github.event_name != 'schedule'`, `ubuntu-24.04`, `permissions: {contents: read}`, `timeout-minutes: 10` **(plan resolution)**, `outputs: {apps: ${{ steps.apps.outputs.apps }}}`.
  - Steps: checkout `fetch-depth: 0`; Python setup with `.github/scripts/training/requirements.txt`; then step `apps` with env `EVENT: ${{ github.event_name }}`, `BEFORE: ${{ github.event.before }}`, `INPUT_APP: ${{ inputs.app }}`.
  - Dispatch: `INPUT_APP` must match `^app-[0-9a-f]{6}$` and `apps/$INPUT_APP` must be a directory. Otherwise `echo "Input app must look like app-xxxxxx and apps/<app> must exist on main." >&2; exit 1` **(plan resolution: message)**. Then `apps=["$INPUT_APP"]`.
  - Push: if `BEFORE` is empty, all zeros, or fails `git cat-file -e "$BEFORE^{commit}"`, then `echo 'Cannot work out which apps changed. Re-run per app with "Run workflow" on main.' >&2; exit 1`. Otherwise `apps=$(python3 .github/scripts/training/training_apps.py changed --range "$BEFORE..$GITHUB_SHA")`.
  - Finally `echo "apps=$apps" >> "$GITHUB_OUTPUT"`.
- `build`: `needs: detect`, `if: needs.detect.outputs.apps != '[]'`, `strategy: {fail-fast: false, matrix: {app: ${{ fromJSON(needs.detect.outputs.apps) }}}}`, `ubuntu-24.04`, `permissions: {contents: read, packages: write}`, `timeout-minutes: 20`, job env `APP: ${{ matrix.app }}`.
  1. Checkout `ref: ${{ github.sha }}`, `fetch-depth: 0` **(plan resolution: the spec does not set a depth, but `--base-ref "$BEFORE"` needs the parent commit; with the default depth of 1 the validator fails closed)**.
  2. Python setup.
  3. Validate, with env `EVENT`, `BEFORE`: on `push`, `python3 .github/scripts/training/training_apps.py validate "apps/$APP" --base-ref "$BEFORE"`; otherwise without `--base-ref`.
  4. Login, with env `GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}` on this step only: `printf '%s' "$GH_TOKEN" | docker login ghcr.io -u "$GITHUB_ACTOR" --password-stdin`.
  5. Step `digest`:
     - `IMAGE="ghcr.io/fubotv/ops_training_repo/$APP:$GITHUB_SHA"`;
     - `docker buildx build --platform linux/amd64 --push --label org.opencontainers.image.source=https://github.com/fubotv/Ops_Training_Repo --metadata-file "$RUNNER_TEMP/meta.json" -t "$IMAGE" "apps/$APP"`;
     - read `containerimage.digest` with `python3 -c` and require `^sha256:[0-9a-f]{64}$` (else `echo "No image digest in buildx metadata." >&2; exit 1`);
     - `mkdir -p "$RUNNER_TEMP/image-ref" && printf '%s@%s\n' "$IMAGE" "$digest" > "$RUNNER_TEMP/image-ref/image.txt"`.
  6. `upload-artifact` with `name: image-${{ matrix.app }}`, `path: ${{ runner.temp }}/image-ref/image.txt`, `retention-days: 1`, `if-no-files-found: error`.
- `deploy`: `needs: [detect, build]`, `if: ${{ !cancelled() && needs.detect.result == 'success' && needs.detect.outputs.apps != '[]' }}`, the same matrix, `ubuntu-24.04`, `environment: training-dev`, `permissions: {contents: read, id-token: write}`, `concurrency: {group: training-deploy-${{ matrix.app }}, cancel-in-progress: false}`, `timeout-minutes: 15`, job env `APP: ${{ matrix.app }}`.
  1. `download-artifact` with `name: image-${{ matrix.app }}`, `path: ${{ runner.temp }}/image-ref`, `continue-on-error: true`.
  2. Step `image`: if `$RUNNER_TEMP/image-ref/image.txt` is missing or empty, `echo "Build failed for $APP; nothing to deploy." >&2; exit 1`. `IMAGE=$(<…)` must fullmatch `^ghcr\.io/fubotv/ops_training_repo/app-[0-9a-f]{6}:[0-9a-f]{40}@sha256:[0-9a-f]{64}$` (else the same message) **(plan resolution: this check runs before the value reaches `GITHUB_ENV`)**; then `echo "IMAGE=$IMAGE" >> "$GITHUB_ENV"`.
  3. Checkout `ref: ${{ github.sha }}`, `fetch-depth: 0`.
  4. Step `guard`: `git fetch origin +refs/heads/main:refs/remotes/origin/main` (explicit refspec for spec 7.3's `git fetch origin main`). If `git rev-list "$GITHUB_SHA..origin/main" -- "apps/$APP"` is non-empty, append `Skipped: a newer commit changes apps/$APP and will deploy it.` to `$GITHUB_STEP_SUMMARY` and write `skip=true`; otherwise write `skip=false` to `$GITHUB_OUTPUT`.
  5. Steps 5 to 10 all carry `if: steps.guard.outputs.skip != 'true'`:
     - Python setup;
     - `python3 .github/scripts/training/training_apps.py validate "apps/$APP"`;
     - AWS block (two steps);
     - deploy, with env `APP_DIR: apps/${{ matrix.app }}` and `OPENWEATHER_API_KEY: ${{ secrets.OPENWEATHER_API_KEY }}`; run `bash .github/scripts/training/deploy_app.sh`.
- `pull-check`: `if: github.event_name == 'schedule'`, `ubuntu-24.04`, `environment: training-dev`, `permissions: {id-token: write}`, `timeout-minutes: 10`. Steps:
  - AWS block;
  - step `pods`: `kubectl --context vat-dev -n training get pods -o json > "$RUNNER_TEMP/pods.json"`;
  - step `pull-scan`: `python3 - "$RUNNER_TEMP/pods.json" <<'PY' … PY`. For every pod, for every `status.containerStatuses[]` whose `image` starts with `ghcr.io/fubotv/ops_training_repo/` and whose `state.waiting.reason` is `ErrImagePull` or `ImagePullBackOff`, collect `<pod>: <reason>`. If any were found, print `Image pull failures for ghcr.io/fubotv/ops_training_repo images:` followed by the lines, and exit 1. Otherwise print `No image pull failures.`.

Test helpers (in this section):
- `load_wf(name) -> dict` (`yaml.safe_load`). The `on` key may load as `True`: read `doc.get("on", doc.get(True))`.
- `step(wf, job, step_id) -> dict`.
- `run_step(script, env, cwd) -> CompletedProcess`: write the script to a temp file and run `["bash", "--noprofile", "--norc", "-eo", "pipefail", file]`. The env is `PATH=<dirname(sys.executable)>:$PATH` (so `python3` has PyYAML) plus the test's values, with `GITHUB_OUTPUT`, `GITHUB_STEP_SUMMARY` and `RUNNER_TEMP` under tmp.
- `outputs(path) -> dict` parses `k=v` lines.

- [ ] **Step 1: Write the failing tests.**

```python
def test_workflow_names_and_jobs():
    assert check["name"] == "training-app-check" and set(check["jobs"]) == {"check"}
    assert deploy["name"] == "training-app-deploy" and set(deploy["jobs"]) == {"detect", "build", "deploy", "pull-check"}
def test_workflow_forbidden_triggers():
    for t in (CHECK_TEXT, DEPLOY_TEXT):
        for s in ("pull_request_target", "workflow_call", "workflow_run"):
            assert s not in t
def test_workflow_triggers():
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
    assert check["jobs"]["check"]["env"] == {"BASE": "${{ github.event.pull_request.base.sha }}",
        "HEAD": "${{ github.event.pull_request.head.sha }}", "PR_AUTHOR": "${{ github.event.pull_request.user.login }}"}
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
def test_actions_sha_pinned():
    uses = re.findall(r"^\s*(?:-\s*)?uses:\s*(.+)$", CHECK_TEXT + DEPLOY_TEXT, re.M)
    assert uses and all(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40} # v\S+", u.strip()) for u in uses)
    assert {u.split("@")[0] for u in uses} == {"actions/checkout", "actions/setup-python", "actions/upload-artifact",
        "actions/download-artifact", "aws-actions/configure-aws-credentials"}
def test_python_setup_and_hash_pins():
    # every setup-python step has python-version "3.12"; every "pip install" run contains "--require-hashes"
    lines = open(REQS).read().splitlines()
    assert lines[0] == "pyyaml==6.0.2 \\" and len(re.findall(r"--hash=sha256:[0-9a-f]{64}", "\n".join(lines))) == 2
def test_secrets_scoped_to_single_steps():
    assert DEPLOY_TEXT.count("secrets.OPENWEATHER_API_KEY") == 1 and DEPLOY_TEXT.count("secrets.GITHUB_TOKEN") == 1
    # the step holding secrets.OPENWEATHER_API_KEY in env runs "bash .github/scripts/training/deploy_app.sh";
    # the step holding secrets.GITHUB_TOKEN in env runs the docker login line
def test_build_and_deploy_commands_pinned():
    for s in ['printf \'%s\' "$GH_TOKEN" | docker login ghcr.io -u "$GITHUB_ACTOR" --password-stdin',
              'docker buildx build --platform linux/amd64 --push --label org.opencontainers.image.source=https://github.com/fubotv/Ops_Training_Repo --metadata-file "$RUNNER_TEMP/meta.json" -t "$IMAGE" "apps/$APP"',
              'aws eks update-kubeconfig --name vat-development-blue --region us-east-1 --alias vat-dev --kubeconfig "$RUNNER_TEMP/kubeconfig"',
              'validate "apps/$APP" --base-ref "$BEFORE"', "Build failed for $APP; nothing to deploy."]:
        assert s in DEPLOY_TEXT
    # upload step: retention-days == 1; configure-aws-credentials: role-to-assume == "${{ vars.TRAINING_DEPLOY_ROLE_ARN }}", aws-region == "us-east-1"
# step scripts executed for real against temp git repos
SCOPE_MSG = "Learner PRs may change files in exactly one apps/<app>/ folder and nothing else."
def test_scope_step_accepts_one_folder(tmp_path):          # head edits two files in apps/app-aaaaaa
    assert p.returncode == 0 and outputs(gh_out) == {"app": "app-aaaaaa"}
@pytest.mark.parametrize("case", ["two_folders", "github_file", "codeowners", "root_apps_file", "no_apps_paths"])
def test_scope_step_rejects(tmp_path, case):
    assert p.returncode == 1 and SCOPE_MSG in p.stderr
def test_scope_step_rejects_cross_folder_rename(tmp_path): # git mv apps/app-aaaaaa/src/a.js apps/app-bbbbbb/src/a.js
    assert p.returncode == 1 and SCOPE_MSG in p.stderr
def test_detect_step_push_lists_changed(tmp_path):         # temp repo with the tool copied to .github/scripts/training/
    assert outputs(gh_out) == {"apps": '["app-aaaaaa"]'}
def test_detect_step_rejects_zero_before(tmp_path):        # EVENT=push BEFORE="0"*40
    assert p.returncode == 1 and 'Cannot work out which apps changed. Re-run per app with "Run workflow" on main.' in p.stderr
@pytest.mark.parametrize("inp,ok", [("app-aaaaaa", True), ("app-ffffff", False), ("../x", False), ("app-AAAAAA", False)])
def test_detect_step_dispatch(tmp_path, inp, ok):          # only apps/app-aaaaaa exists
    assert (p.returncode == 0) is ok
    if ok: assert outputs(gh_out) == {"apps": '["app-aaaaaa"]'}
def test_guard_step_skips_when_newer_commit_touches_app(tmp_path):     # bare origin; X then Y both touch apps/app-aaaaaa; checkout X
    assert outputs(gh_out) == {"skip": "true"}
    assert "Skipped: a newer commit changes apps/app-aaaaaa and will deploy it." in summary
def test_guard_step_deploys_when_newer_commit_touches_other_app(tmp_path):  # Y touches only apps/app-bbbbbb
    assert outputs(gh_out) == {"skip": "false"}
def test_guard_step_deploys_newest(tmp_path):              # GITHUB_SHA = Y
    assert outputs(gh_out) == {"skip": "false"}
@pytest.mark.parametrize("pods,rc", [("ghcr_errimagepull", 1), ("ghcr_backoff", 1), ("other_registry_backoff", 0), ("healthy", 0)])
def test_pull_scan_step(tmp_path, pods, rc):               # writes $RUNNER_TEMP/pods.json then runs step pull-scan
    assert p.returncode == rc
    if rc: assert "app-aaaaaa-x: ErrImagePull" in p.stdout or "app-aaaaaa-x: ImagePullBackOff" in p.stdout
@pytest.mark.skipif(shutil.which("actionlint") is None, reason="actionlint not installed")
def test_actionlint():
    assert subprocess.run(["actionlint", CHECK_WF, DEPLOY_WF]).returncode == 0
```

- [ ] **Step 2: Run the tests and confirm they fail.** `python3 -m pytest architect/tests/test_ops_training_repo.py -q`. Expected: every test added in this task FAILS (files missing); the Task 1 and Task 2 tests still pass.
- [ ] **Step 3: Look up the five action SHAs and the two PyYAML hashes.** Use the procedures above, write `requirements.txt`, and run the `pip download` verification (expected exit 0).
- [ ] **Step 4: Write both workflow files** from the job and step tables above. Use step `name:` fields in sentence case. The workflow-level `defaults: {run: {shell: bash}}` goes in both files.
- [ ] **Step 5: Run the tests and confirm they pass.** The full file: `python3 -m pytest architect/tests/test_ops_training_repo.py -q`. Expected: all pass. With actionlint present, fix every finding (actionlint also runs shellcheck on `run:` blocks).
- [ ] **Step 6: Commit.** `git add ops-training-repo/.github/workflows/training-app-check.yml ops-training-repo/.github/workflows/training-app-deploy.yml ops-training-repo/.github/scripts/training/requirements.txt architect/tests/test_ops_training_repo.py && git commit -m "ops-training-repo: PR check and deploy workflows (OIDC, ghcr, digest, guard, pull-check) with tests"`

---

### Task 4: `architect/publish_kit.py` (code-executor)

**Files:**
- Create: `architect/publish_kit.py`, `architect/tests/test_publish_kit.py` (section `# ---- publish_kit ----`)

**Interfaces:**
- Consumes:
  - `deploy_kit.workspace_entries(workspace) -> list[tuple[str, str]]` (archive names start with `ws/`), `deploy_kit._zip_add(zf, arcname, data, mode)`, `deploy_kit._looks_like_credential(data: bytes) -> bool`, `deploy_kit.MAX_WORKSPACE_BYTES`;
  - `deployer.render_yaml(template_path, name, namespace, image, port, host, healthcheck_path, secret_env)`;
  - Task 1's CLI (cross-check test only), through `ops_training_helpers.TOOL`, `init_repo`, `run_tool`.
- Produces (spec 7.9):
  - constants `REPO_URL`, `IMAGE_PLACEHOLDER`, `LOGIN_RE`, `HEALTH_RE`, `EMAIL_RE` (compiled), `PORT_MIN = 1024`, `PORT_MAX = 65535`, `MAX_INPUT = 100`, `ALLOWED_SECRET_ENV = ("OPENWEATHER_API_KEY",)`, `HOST_SUFFIX = "-training.tools.fubotv.net"` **(plan resolution: shared with webapp)**, `TEMPLATE_PATH` (`architect/templates/deploy_template.yaml`, from `__file__`);
  - exceptions `PublishError(ValueError)`, `PublishTooLarge(PublishError)`, `InvalidLogin(PublishError)`, `InvalidEmail(PublishError)`. Each of the last two has a fixed message set in its `__init__`, and `str(e)` never contains the input;
  - `app_name_for_run(run_id: str) -> str`;
  - `normalize_login(raw) -> str`; `normalize_email(raw) -> str`;
  - `render_app_yaml(app_name: str, port: int, healthcheck_path: str, secret_env) -> str`;
  - `build_publish_zip(run_id: str, workspace: str, login: str, port: int, healthcheck_path: str, secret_env) -> bytes`.

Rules that the spec leaves open **(plan resolution)**:
- `render_app_yaml` checks, in order:
  - the port: `type(port) is int and 1024 <= port <= 65535`, else the spec port message with `<n>` = `port`;
  - the health path: `isinstance(str)` and `HEALTH_RE` fullmatch;
  - each secret name in the given order: the first one not in `ALLOWED_SECRET_ENV` raises the spec message naming it.
  - A non-empty `secret_env` is then passed as `["OPENWEATHER_API_KEY"]` (deduplicated); an empty one as `[]`.
- `build_publish_zip`:
  1. `login = normalize_login(login)`.
  2. Render `app.yaml` (all errors come before any file read).
  3. For each workspace entry: `rel = arc[len("ws/"):]`. If `rel` is `OWNER` or `app.yaml`, raise `PublishError(f"Cannot publish: the workspace already has a top-level {rel} file.")`.
  4. Read the bytes. If the content is UTF-8 and looks like a credential, raise `PublishError(f"Cannot publish: a file looks like it contains a credential: {rel}")`.
  5. Mode is `0o755 if os.stat(full).st_mode & 0o111 else 0o644`.
  6. The running byte total counts the workspace files plus the encoded `app.yaml` and `OWNER`. If it is over `MAX_WORKSPACE_BYTES`, raise `PublishTooLarge("Cannot publish: the app is larger than 5 MiB.")`. This keeps publish and the validator's size check in agreement.
  7. Member order: workspace entries, then `apps/<app>/app.yaml`, then `apps/<app>/OWNER` (`f"{login}\n"`), all 0644 except executables.

- [ ] **Step 1: Write the failing tests.** Fixture `pub_dir(tmp_path)` writes these files directly, with no `OWNER` and no `app.yaml`, because those would make the zip refuse:
  - `Dockerfile` = `FROM node:20-alpine\n`, `package.json` = `{}\n`, `.env.example` = `OPENWEATHER_API_KEY=\n`, `src/app-server.js` = `app.get('/healthz', h);\napp.listen(3000);\n`;
  - an executable `start.sh` (0755);
  - the files that must be excluded: `.env`, `_status.json`, `_package.yaml`, `src/__pycache__/x.pyc`. `RUN = "abc123def456"`, `APP = "app-abc123"`, `P = "apps/app-abc123/"`.

```python
LOGIN_MSG = "Enter your GitHub username (letters, numbers and single hyphens, up to 39 characters)"
EMAIL_MSG = "Enter your fubo email address (ending in @fubo.tv or @fubotv.net)"
def test_app_name_for_run():
    assert publish_kit.app_name_for_run(RUN) == "app-abc123"
@pytest.mark.parametrize("raw,out", [("octo-cat", "octo-cat"), ("Octo-Cat", "octo-cat"), ("  a1 ", "a1"), ("x" * 39, "x" * 39)])
def test_normalize_login_valid(raw, out):
    assert publish_kit.normalize_login(raw) == out
@pytest.mark.parametrize("raw", [None, 5, "", "-a", "a-", "a--b", "x" * 40, "a_b", "a.b", "é", "x" * 101, "<b>x</b>"])
def test_normalize_login_invalid(raw):
    with pytest.raises(publish_kit.InvalidLogin) as e: publish_kit.normalize_login(raw)
    assert str(e.value) == LOGIN_MSG
@pytest.mark.parametrize("raw,out", [("Alice@Fubo.TV", "alice@fubo.tv"), ("bob.smith+x@fubotv.net", "bob.smith+x@fubotv.net"), ("a" * 64 + "@fubo.tv", "a" * 64 + "@fubo.tv")])
def test_normalize_email_valid(raw, out): ...
@pytest.mark.parametrize("raw", [None, "", "a@gmail.com", "a@fubo.tv.evil.com", "a@sub.fubo.tv", ".a@fubo.tv", "a.@fubo.tv",
                                 "a" * 65 + "@fubo.tv", "x" * 93 + "@fubo.tv", "a b@fubo.tv"])
def test_normalize_email_invalid(raw):
    # raises InvalidEmail; str(e.value) == EMAIL_MSG
def test_render_app_yaml_matches_deploy_template():
    assert publish_kit.render_app_yaml("app-abc123", 3000, "/healthz", ["OPENWEATHER_API_KEY"]) == render_yaml(
        TEMPLATE, name="app-abc123", namespace="training", image="IMAGE_SET_BY_WORKFLOW", port=3000,
        host="app-abc123-training.tools.fubotv.net", healthcheck_path="/healthz", secret_env=["OPENWEATHER_API_KEY"])
def test_render_app_yaml_dedupes_secret():
    assert len(yaml.safe_load(publish_kit.render_app_yaml(APP, 3000, "/", ["OPENWEATHER_API_KEY"] * 2))["spec"]["env"]) == 1
@pytest.mark.parametrize("port", [0, 80, 1023, 65536])
def test_render_rejects_port(port):
    # PublishError, str == f"Cannot publish: the app's port {port} is outside 1024-65535."
@pytest.mark.parametrize("hp", ["PORT", "", "/a b", "/" + "a" * 256, "/x?y"])
def test_render_rejects_health(hp):
    # PublishError, str == "Cannot publish: could not find a usable health check route."
def test_render_rejects_secret():
    # ["MY_SERVICE_KEY"] -> "This app needs the secret MY_SERVICE_KEY, but the training repo only provides OPENWEATHER_API_KEY. Ask an instructor."
def test_zip_layout_and_exclusions(pub_dir):
    assert sorted(names) == sorted(P + n for n in [".env.example", "Dockerfile", "package.json", "src/app-server.js",
                                                   "start.sh", "app.yaml", "OWNER"])
def test_zip_modes(pub_dir):              # start.sh 0o755, all others 0o644
def test_zip_owner_is_lowercased_login(pub_dir):   # login "Octo-Cat"
    assert z.read(P + "OWNER") == b"octo-cat\n"
def test_zip_has_no_email_parameter():
    assert not any("mail" in p for p in inspect.signature(publish_kit.build_publish_zip).parameters)
def test_zip_rejects_top_level_owner_or_app_yaml(pub_dir):   # parametrize "OWNER", "app.yaml"; src/OWNER is allowed
def test_zip_size_counts_generated_files(pub_dir): # pad file so workspace total == MAX_WORKSPACE_BYTES - 10
    with pytest.raises(publish_kit.PublishTooLarge): ...
def test_zip_credential_scan_does_not_echo(pub_dir):          # src/config.js holds "ab12"*8
    # PublishError; "src/config.js" in str(e); "ab12" * 8 not in str(e)
def test_zip_skips_workspace_symlinks(pub_dir):              # src/evil -> /etc/passwd
    assert P + "src/evil" not in names
@pytest.mark.parametrize("secret", [[], ["OPENWEATHER_API_KEY"]], ids=["no-secret", "secret"])
def test_publish_zip_passes_validator(tmp_path, pub_dir, secret):
    repo = init_repo(tmp_path / "repo"); base = git(repo, "rev-parse", "HEAD").strip()
    zipfile.ZipFile(io.BytesIO(data)).extractall(repo)
    r = run_tool("validate", "apps/app-abc123", "--base-ref", base, "--pr-author", "octo-cat", cwd=repo)
    assert (r.returncode, r.stdout) == (0, "OK apps/app-abc123 owner=octo-cat\n")
    assert run_tool("field", "apps/app-abc123", "needs_secret", cwd=repo).stdout == ("yes\n" if secret else "no\n")
```

- [ ] **Step 2: Run the tests and confirm they fail.** `python3 -m pytest architect/tests/test_publish_kit.py -q`. Expected: FAIL (`ModuleNotFoundError: architect.publish_kit`).
- [ ] **Step 3: Implement `architect/publish_kit.py`** from the Interfaces and rules above. Module docstring: two lines saying what the publish zip is. It must not import `webapp`.
- [ ] **Step 4: Run the tests and confirm they pass.** Same command. Expected: PASS.
- [ ] **Step 5: Commit.** `git add architect/publish_kit.py architect/tests/test_publish_kit.py && git commit -m "architect: publish_kit builds the apps/<app>/ publish zip (OWNER, app.yaml, no secrets) with tests"`

---

### Task 5: `POST /deploy/publish` route and Deploy-page context (code-executor)

**Files:**
- Modify: `architect/webapp.py`. Add the import `from . import publish_kit as _publish_kit` next to line 39. Extend `deploy_page()` (lines 324-364): compute the publish values and add them to the `render_template` call; nothing else in the function changes. Insert `_build_succeeded` and `deploy_publish` directly after `deploy_kit_download` (after line 646).
- Modify: `architect/tests/test_publish_kit.py` (append section `# ---- route ----`)

**Interfaces:**
- Consumes: Task 4's `normalize_login`, `normalize_email`, `build_publish_zip`, `app_name_for_run`, `REPO_URL`, `HOST_SUFFIX`, `PublishError`, `PublishTooLarge`, `InvalidLogin`, `InvalidEmail`; existing `_resolve_deploy_fields(run_id) -> (dict | None, str | None)`, `_workspace_path`, `_deploy_kit.RUN_ID_RE`.
- Produces:
  - `render_template("deploy.html", ..., publish_name=<app>, publish_host=f"{<app>}{HOST_SUFFIX}", repo_url=REPO_URL)` (Task 6 uses these names);
  - `_build_succeeded(workspace: str) -> bool` (the kit route's rule: `_status.json` is a file holding a JSON dict with `complete is True`, a falsy `fatal`, and no `build:component:error` event; any read or parse error gives `False`);
  - `POST /deploy/publish`.

Route order and responses (spec 7.9):
1. `body = request.get_json(silent=True)`. If it is not a dict: 400 `{"error": "Expected a JSON object with run_id, github_login and email"}` **(plan resolution: text)**.
2. `run_id` is not a str or fails `RUN_ID_RE`: 400 `{"error": "Invalid run id: expected 12 lowercase hex characters"}`.
3. `login = _publish_kit.normalize_login(body.get("github_login"))`. `InvalidLogin`: 400 `{"error": str(e)}`.
4. `_publish_kit.normalize_email(body.get("email"))` is called **without binding its result**; that is how the email is discarded. `InvalidEmail`: 400 `{"error": str(e)}`.
5. `fields, err = _resolve_deploy_fields(run_id)`. If `err`: 404 `{"error": err}`. If there is no Dockerfile: 404 with the kit route's exact Dockerfile message.
6. `not _build_succeeded(workspace)`: 409 `{"error": "The build did not finish successfully; fix it and re-run the build before publishing"}`.
7. `build_publish_zip(run_id, workspace, login, fields["port"], fields["healthcheck_path"], fields["secret_env"])`. `PublishTooLarge`: 413 `{"error": str(e)}`. `PublishError`: 400 `{"error": str(e)}`.
8. Success: 200 `Response(data, mimetype="application/zip", headers={"Content-Disposition": f'attachment; filename="publish-{app}.zip"', "Cache-Control": "no-store"})`.

The route has no `print`, logging or `record_event` call.

- [ ] **Step 1: Write the failing tests.**
  - Fixture `pub_ws`: copy the `kit_ws` pattern from `test_deploy_kit.py:44-67`, including the `os.path.dirname` and `_bdcfg.load` monkeypatches.
  - `PKG` declares `"Secret env var: OPENWEATHER_API_KEY (read it)"`; `src/app-server.js` = `app.get('/healthz', h);\napp.listen(3000);\n`; `_status.json` = `{"events": [], "complete": true}`.
  - `_post(body, raw=None)` posts JSON, or raw data with `content_type="application/json"`.
  - `GOOD = {"run_id": RUN, "github_login": "Octo-Sentinel", "email": "Alice.Sentinel@Fubo.TV"}`.

```python
def test_publish_route_returns_zip(pub_ws):
    r = _post(GOOD)
    assert r.status_code == 200 and r.mimetype == "application/zip"
    assert r.headers["Content-Disposition"] == 'attachment; filename="publish-app-abc123.zip"'
    assert r.headers["Cache-Control"] == "no-store"
    assert all(n.startswith("apps/app-abc123/") for n in zipfile.ZipFile(io.BytesIO(r.data)).namelist())
def test_publish_route_email_absent_and_nothing_logged(pub_ws, capsys, caplog, monkeypatch):
    calls = []; monkeypatch.setattr("architect.webapp.record_event", lambda *a, **k: calls.append(a))
    r = _post(GOOD); z = zipfile.ZipFile(io.BytesIO(r.data))
    for n in z.namelist():
        assert b"alice.sentinel" not in z.read(n).lower()
    out = capsys.readouterr(); logs = out.out + out.err + caplog.text
    assert "sentinel" not in logs.lower() and calls == []
@pytest.mark.parametrize("raw", ["[]", '"x"', "null", "not json"])
def test_publish_route_400_not_object(pub_ws, raw):
    assert _post(None, raw=raw).get_json() == {"error": "Expected a JSON object with run_id, github_login and email"}
@pytest.mark.parametrize("rid", [None, "", "ABC123DEF456", "../../etc/pa", 123, "abc123def4567"])
def test_publish_route_400_bad_run_id(pub_ws, rid): ...  # 400 {"error": "Invalid run id: expected 12 lowercase hex characters"}
def test_publish_route_400_bad_login_not_echoed(pub_ws):  # github_login "Bad--Login<x>"
    assert r.status_code == 400 and r.get_json() == {"error": LOGIN_MSG} and "Bad--Login" not in r.get_data(as_text=True)
def test_publish_route_400_bad_email_not_echoed(pub_ws):  # email "mallory@gmail.com"
    assert r.status_code == 400 and r.get_json() == {"error": EMAIL_MSG} and "mallory" not in r.get_data(as_text=True)
def test_publish_route_check_order(pub_ws):              # bad run_id + bad login -> run id message; bad login + bad email -> login message
def test_publish_route_404s(pub_ws):                     # run 0123456789ab -> "Workspace not found: 0123456789ab";
                                                         # no _package.yaml -> "missing _package.yaml" in error; no Dockerfile -> "has no Dockerfile" in error
def test_publish_route_409_missing_status(pub_ws):       # _status.json removed
    assert r.status_code == 409 and r.get_json() == {"error": "The build did not finish successfully; fix it and re-run the build before publishing"}
@pytest.mark.parametrize("status", ['{"events": [], "complete": false}', '{"events": [], "complete": true, "fatal": "boom"}',
    '{"events": [{"event": "build:component:error"}], "complete": true}', "not json"])
def test_publish_route_409_bad_status(pub_ws, status): ...
def test_publish_route_413(pub_ws):                      # big.txt of 5 MiB + 1
    assert r.status_code == 413 and r.get_json() == {"error": "Cannot publish: the app is larger than 5 MiB."}
def test_publish_route_400_secret_not_allowed(pub_ws):   # PKG secret MY_SERVICE_KEY
    assert r.get_json()["error"].startswith("This app needs the secret MY_SERVICE_KEY")
def test_publish_route_400_junk_health(pub_ws):          # src only has "x = os.environ.get('PORT')\n" -> derive gives "PORT"
    assert r.get_json() == {"error": "Cannot publish: could not find a usable health check route."}
def test_deploy_page_passes_publish_context(pub_ws):     # flask.template_rendered signal records the context
    assert (ctx["publish_name"], ctx["publish_host"], ctx["repo_url"]) == (
        "app-abc123", "app-abc123-training.tools.fubotv.net", "https://github.com/fubotv/Ops_Training_Repo")
```

- [ ] **Step 2: Run the tests and confirm they fail.** `python3 -m pytest architect/tests/test_publish_kit.py -q -k "route or context"`. Expected: FAIL (404 from the unknown route, KeyError on the context).
- [ ] **Step 3: Implement** the import, the three `deploy_page` context values, `_build_succeeded`, and `deploy_publish`, exactly as listed above.
- [ ] **Step 4: Run the tests and confirm they pass.** `python3 -m pytest architect/tests/test_publish_kit.py architect/tests/test_deploy_kit.py architect/tests/test_build_deploy_routes.py architect/tests/test_deploy_jobs.py -q`. Expected: all pass; the kit tests are unchanged.
- [ ] **Step 5: Commit.** `git add architect/webapp.py architect/tests/test_publish_kit.py && git commit -m "architect: POST /deploy/publish (server-side login/email validation, 409 without a good build) with tests"`

---

### Task 6: "Publish to GitHub" panel and legacy section (code-executor)

**Files:**
- Modify: `architect/templates/deploy.html`, `architect/static/deploy.js` (append only)
- Modify: `architect/tests/test_publish_kit.py` (append section `# ---- page ----`); `architect/tests/test_deploy_kit.py:377` and `architect/tests/test_student_path.py:63` (only the string `20261208e` → `20261215b`)

**Interfaces:**
- Consumes: Task 5's template variables `publish_name`, `publish_host`, `repo_url`, and the route `POST /deploy/publish`.
- Produces:
  - DOM ids `#publish-panel`, `#publish-login`, `#publish-email`, `#publish-download`, `#publish-error`, `#publish-steps` (rendered with the `hidden` attribute), `#publish-commands` (readonly textarea), `#publish-copy`, `#publish-pr-link`, `#publish-actions-link`, `#legacy-deploy` **(plan resolution: the last five ids are added for JS and tests)**;
  - global `window.PUBLISH_NAME = {{ publish_name | tojson }};` in the existing inline script block **(plan resolution: deploy.js needs the app name)**.

`deploy.html` layout:
- The `<h1>Deploy Agent</h1>` stays. The paragraph under it becomes `Publish this app to GitHub. A merge to main builds and deploys it automatically. Run: <code>{{ run_id }}</code>` **(plan resolution: the h1 and run id stay)**.
- `#target-url-link` keeps its id. Its `href` and text become `https://{{ publish_host }}/`.
- Next comes `<div id="publish-panel">` with:
  - `<label for="publish-login">Your GitHub username (you must open the PR from this account)</label>` and its input;
  - `<label for="publish-email">Your fubo email (used only as your git commit email on your laptop; not stored or uploaded to GitHub by this page)</label>` and its input (`type="email"`);
  - `<button id="publish-download" class="btn btn-primary">Download publish zip</button>`, then `<p id="publish-error">`;
  - `<section id="publish-steps" hidden>` holding the textarea, `<button id="publish-copy" class="btn btn-ghost">Copy</button>`, three `<p>` lines `Replace "Your Name" first.` / `Without --global, git config only affects this clone.` / `The commit email is attribution only; signing in to GitHub is what authorises the push.`, the links `<a id="publish-pr-link" href="{{ repo_url }}/compare/main...add-{{ publish_name }}?expand=1" target="_blank" rel="noopener">Open the pull request</a>` and `<a id="publish-actions-link" href="{{ repo_url }}/actions/workflows/training-app-deploy.yml" target="_blank" rel="noopener">Watch the deploy</a>`, and `<p>Your app will be at https://{{ publish_host }}/ and keeps this address. To change it, edit files in apps/{{ publish_name }}/ on a new branch and open another PR.</p>`.
- Then `<details id="legacy-deploy"><summary>Older deploy method (being retired)</summary>` wraps, byte for byte unchanged, the current `#deploy-kit-note` div and the whole grid div (editor, three buttons, `#log`, `#live-link`, template card), closed by `</details>`.
- The script tag becomes `deploy.js?v=20261215b`. Inline styles follow the page's existing pattern (`var(--surface)`, `var(--border)`, `var(--text-dim)`).

`deploy.js`: append, after the current last line, a blank line and then a block starting with the exact line `// ---- Publish to GitHub ----`. It holds:
1. `document.getElementById("legacy-deploy").addEventListener("toggle", () => { window.EDITOR && window.EDITOR.layout(); });`
2. `function publishCommands(app, email)`. It returns the spec 7.9 nine lines joined by `"\n"`, built from template literals: `` `git config user.email "${email}"` ``, `` `git switch -c add-${app}` ``, `` `unzip ~/Downloads/publish-${app}.zip -d .` ``, `` `git add apps/${app}` ``, `` `git commit -m "Add ${app}"` ``, `` `git push -u origin add-${app}` ``, plus the fixed lines `git clone https://github.com/fubotv/Ops_Training_Repo.git`, `cd Ops_Training_Repo` and `git config user.name "Your Name"`.
3. The `#publish-download` click handler:
   - read `const github_login = loginEl.value.trim().toLowerCase();` and `const email = emailEl.value.trim().toLowerCase();`;
   - clear `#publish-error` and disable the button;
   - `fetch(`${window.PFX || ""}/deploy/publish`, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({run_id: window.RUN_ID, github_login, email})})`;
   - on a non-ok response, `errorEl.textContent = body.error || `HTTP ${r.status}``, where a JSON parse failure means `{}`; a network error shows `could not reach the server`;
   - on ok, `r.blob()`, then download through a temporary `<a download="publish-${window.PUBLISH_NAME}.zip">` and an object URL (revoked after the click); set `commandsEl.value = publishCommands(window.PUBLISH_NAME, email)`; `stepsEl.hidden = false`;
   - re-enable the button in every case.
4. `#publish-copy` copies `commandsEl.value` with `navigator.clipboard.writeText`. The block never uses `innerHTML`.

- [ ] **Step 1: Pin the original deploy.js.** Compute `python3 -c "import hashlib;print(hashlib.sha256(open('architect/static/deploy.js').read().rstrip('\n').encode()).hexdigest())"` before editing, and put the result into `ORIGINAL_DEPLOY_JS_SHA256` in the test.
- [ ] **Step 2: Write the failing tests.**

```python
MARK = "// ---- Publish to GitHub ----"
def test_deploy_html_publish_panel():
    html = _read("templates/deploy.html")
    for s in ['id="publish-panel"', 'id="publish-login"', 'id="publish-email"', 'id="publish-download"', 'id="publish-error"',
              'id="publish-commands"', 'id="publish-copy"',
              "Publish this app to GitHub. A merge to main builds and deploys it automatically.",
              "Your GitHub username (you must open the PR from this account)",
              "Your fubo email (used only as your git commit email on your laptop; not stored or uploaded to GitHub by this page)",
              ">Download publish zip</button>", 'Replace "Your Name" first.',
              "Without --global, git config only affects this clone.",
              "The commit email is attribution only; signing in to GitHub is what authorises the push.",
              'href="{{ repo_url }}/compare/main...add-{{ publish_name }}?expand=1"', ">Open the pull request</a>",
              'href="{{ repo_url }}/actions/workflows/training-app-deploy.yml"', ">Watch the deploy</a>",
              "Your app will be at https://{{ publish_host }}/ and keeps this address. To change it, edit files in apps/{{ publish_name }}/ on a new branch and open another PR.",
              '<section id="publish-steps" hidden>', "<summary>Older deploy method (being retired)</summary>",
              "window.PUBLISH_NAME = {{ publish_name | tojson }};", "deploy.js?v=20261215b"]:
        assert s in html, s
    assert "20261208e" not in html and 'href="https://{{ publish_host }}/"' in html
def test_legacy_controls_inside_details_unchanged():
    html = _read("templates/deploy.html"); a = html.index('<details id="legacy-deploy">'); b = html.index("</details>")
    for i in ['id="deploy-kit-note"', 'id="editor"', 'id="image-build"', 'id="image-push"', 'id="apply"', 'id="log"',
              'id="live-link"', 'id="template-file"', 'id="reset-template"']:
        assert a < html.index(i) < b, i
    assert html.index('id="publish-panel"') < a
def test_deploy_page_renders_publish_values(pub_ws):
    html = _get(f"/deploy?run={RUN}").get_data(as_text=True)
    assert 'href="https://app-abc123-training.tools.fubotv.net/"' in html
    assert "https://github.com/fubotv/Ops_Training_Repo/compare/main...add-app-abc123?expand=1" in html
    assert "https://github.com/fubotv/Ops_Training_Repo/actions/workflows/training-app-deploy.yml" in html
def test_deploy_js_existing_code_unchanged():
    js = _read("static/deploy.js")
    assert hashlib.sha256(js[:js.index(MARK)].rstrip("\n").encode()).hexdigest() == ORIGINAL_DEPLOY_JS_SHA256
def test_deploy_js_publish_block():
    block = _read("static/deploy.js").split(MARK, 1)[1]
    for s in ['getElementById("legacy-deploy").addEventListener("toggle"', "window.EDITOR && window.EDITOR.layout()",
              "/deploy/publish", ".value.trim().toLowerCase()", "{run_id: window.RUN_ID, github_login, email}",
              "body.error", "publish-${window.PUBLISH_NAME}.zip", ".hidden = false", "git clone https://github.com/fubotv/Ops_Training_Repo.git",
              "cd Ops_Training_Repo", 'git config user.email "${email}"', 'git config user.name "Your Name"', "git switch -c add-${app}",
              "unzip ~/Downloads/publish-${app}.zip -d .", "git add apps/${app}", 'git commit -m "Add ${app}"', "git push -u origin add-${app}"]:
        assert s in block, s
    assert block.count(".value.trim().toLowerCase()") == 2 and "innerHTML" not in block and ".textContent = " in block
@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_deploy_js_node_check():
    assert subprocess.run(["node", "--check", os.path.join(ARCH, "static", "deploy.js")]).returncode == 0
```

- [ ] **Step 3: Run the tests and confirm they fail.** `python3 -m pytest architect/tests/test_publish_kit.py -q -k "page or deploy_html or deploy_js or legacy"`. Expected: FAIL (ids missing; MARK not found).
- [ ] **Step 4: Edit `deploy.html` and append the `deploy.js` block** as specified, and update the two cache-bust assertions.
- [ ] **Step 5: Run the tests and confirm they pass.** `python3 -m pytest architect/tests -q 2>&1 | tail -3` and `node --check architect/static/deploy.js`. Expected: the only failures are the baseline's two; node exits 0.
- [ ] **Step 6: Manual render check (agent, local only).** `python3 -m architect --port 5099 --no-debug` against a copied fixture workspace under `architect/workspaces/` (gitignored, removed afterwards). Open `/deploy?run=<id>` with Playwright and check:
  - the panel is visible and the legacy section is collapsed;
  - expanding it shows the Monaco editor at full width;
  - a bad email shows the fixed message;
  - a good submit downloads `publish-app-<run6>.zip` and reveals the steps.
  Save one screenshot to `.claude/ops-repo-work/publish-panel.png`.
- [ ] **Step 7: Commit.** `git add architect/templates/deploy.html architect/static/deploy.js architect/tests/test_publish_kit.py architect/tests/test_deploy_kit.py architect/tests/test_student_path.py && git commit -m "architect: Publish to GitHub panel; old deploy controls moved unchanged into a collapsed section"`

---

### Task 7: Parent-repo README and CODEOWNERS (Part A, code-executor), then ship the course app (Part B, user-run)

**Files (Part A):**
- Create: `ops-training-repo/README.md`, `ops-training-repo/.github/CODEOWNERS`
- Modify: `architect/tests/test_ops_training_repo.py` (append section `# ---- admin files ----`)

**Interfaces:**
- Consumes: the names from Tasks 1 to 3: the workflow names, job `check`, environment `training-dev`, variable `TRAINING_DEPLOY_ROLE_ARN`, Secret `ghcr-pull`.
- Produces: the admin hand-off contents of `ops-training-repo/`, and the stage tarball `.claude/ops-repo-work/ops-repo-stage-<sha7>.tar.gz`.

README (at most 40 lines, spec 12; **plan resolution:** the spec section 8 checklist is included as five one-line items) has these sections in order:
- `# Ops_Training_Repo` with a two-line purpose.
- `## Layout`: `apps/app-xxxxxx/` holding OWNER, app.yaml, Dockerfile and source; `.github/` is instructor-owned.
- `## Changing an app`: branch, edit only your own `apps/<app>/`, open a PR from the GitHub account named in OWNER, the `check` status must pass, an instructor approves, squash-merge; the deploy runs on merge; "Run workflow" on main redeploys one app.
- `## Never put keys in files`: the key comes from the `training-dev` environment; the check rejects `.env` files and long hex strings.
- `## Known behaviours`: the spec 7.3 bullets (`[skip ci]`; "GitHub keeps only one pending run per group", so with three quick merges the middle one is cancelled and the newest deploys; scheduled workflows are disabled after 60 days without activity), plus "Re-running a run after a day fails because the image artifact has expired; use Run workflow on main" and "Deleting a folder does not remove its Application".
- `## Admin setup`: the five spec section 8 rows, one line each.

CODEOWNERS is exactly the three spec 7.2 lines, ending with a newline.

- [ ] **Step 1: Write the failing tests.**

```python
def test_codeowners_exact():
    assert open(CODEOWNERS).read() == ("*          @fubotv/ops-training-instructors\n"
        "/apps/     @fubotv/ops-training-instructors\n/.github/  @fubotv/ops-training-instructors\n")
def test_readme_content():
    t = open(README).read()
    assert len(t.splitlines()) <= 40
    for s in ["[skip ci]", "only one pending run", "60 days", "Never put keys in files", "Run workflow",
              "CODEOWNERS", "required status check `check`", "TRAINING_DEPLOY_ROLE_ARN", "ghcr-pull", "bypass", "OWNER"]:
        assert s in t, s
def test_staged_tree_is_exactly_the_parent_repo_files():
    assert sorted(<all files under ops-training-repo/, relative, skipping __pycache__ dirs>) == sorted([
        "README.md", ".github/CODEOWNERS", ".github/workflows/training-app-check.yml", ".github/workflows/training-app-deploy.yml",
        ".github/scripts/training/requirements.txt", ".github/scripts/training/training_apps.py", ".github/scripts/training/deploy_app.sh"])
```

- [ ] **Step 2: Run the tests and confirm they fail.** `python3 -m pytest architect/tests/test_ops_training_repo.py -q -k "codeowners or readme or staged_tree"`. Expected: FAIL.
- [ ] **Step 3: Write both files**, then run the same command. Expected: PASS. Then run the full suite: `python3 -m pytest architect/tests -q 2>&1 | tail -3`. Expected: only the baseline failures.
- [ ] **Step 4: Commit.** `git add ops-training-repo/README.md ops-training-repo/.github/CODEOWNERS architect/tests/test_ops_training_repo.py && git commit -m "ops-training-repo: admin README and CODEOWNERS"`
- [ ] **Step 5: Opus whole-branch review.**
  - Dispatch `design-reviewer` with this plan, the spec, and `git diff origin/main...HEAD`. The brief: spec conformance; anti-goals 4.1 to 4.4; the Review Focus list; the no-`${{`-in-`run` rule; secret paths.
  - Fix findings with `code-executor`, then re-review until it passes.
  - After that, with the user's go-ahead, push `ops-repo-impl` and open the PR. **The user merges it.**

**Part B: ship to the course instance (user-run; the agent writes nothing to the live instance)** **(plan resolution, corrected by the controller:** the stage procedure used for every earlier stage (6 to 12) is: a `files.txt` of changed files, a deterministic `arch.tgz` (`gzip -n`) plus its sha256, and a `ship-architect.py` that copies the tarball over SSM in chunks, verifies the sha256, runs `py_compile` on `.py` files, backs the originals up to `architect.bak<N>-<date>`, installs them, and does NOT restart. Then the agent verifies sha256 of each file on the instance read-only and idle state, and the user restarts with an SSM one-shot. Reuse that procedure; the latest script is `/private/tmp/claude-502/-Users-reubenpatterson-LLM-Presentation/d57645ed-3dcd-42c6-b4fa-d78f5ac9c3f6/scratchpad/arch-stage12/ship-architect.py` (copy it; if it no longer exists, rebuild it from this description)**)**.

- [ ] **Step 6: Build the stage tarball (agent).** After the merge:

```bash
git fetch origin && S=$(git rev-parse --short origin/main) && mkdir -p .claude/ops-repo-work && \
git archive --format=tar.gz -o ".claude/ops-repo-work/ops-repo-stage-$S.tar.gz" origin/main \
  architect/publish_kit.py architect/webapp.py architect/templates/deploy.html architect/static/deploy.js && \
tar -tzf ".claude/ops-repo-work/ops-repo-stage-$S.tar.gz" && shasum -a 256 ".claude/ops-repo-work/ops-repo-stage-$S.tar.gz"
```

Expected: exactly the four `architect/...` paths, then one SHA-256 line. Give the user the path and the hash.
- [ ] **Step 7: HUMAN GATE (user): ship and restart.**
  - On instance `i-0ce74e74a6d36f20b` (SSM, `AWS_PROFILE=fubo-tools`), run the stage's `ship-architect.py` (see the Part B note: chunked SSM copy, sha256 check, `py_compile`, backup, install, no restart).
  - Run the idle check from the SSO plan: no `_status.json` modified in the last 30 minutes without `"complete": true`, and 0 established connections on `:5001`.
  - Extract in the directory that contains `architect/` (`/var/www/llm-course` on the clone; confirm `test -f /var/www/llm-course/architect/webapp.py` first).
  - Run `sudo systemctl restart llm-architect.service && sleep 3 && systemctl is-active llm-architect.service`. Expected: `active`.
- [ ] **Step 8: HUMAN GATE (user): live smoke, browser on VPN.** Open `/architect/deploy?run=<a successful run>`:
  - the Publish panel shows `https://app-<run6>-training.tools.fubotv.net/`;
  - "Older deploy method (being retired)" expands with the editor laid out;
  - a `@gmail.com` email shows the fixed message;
  - a valid submit downloads `publish-app-<run6>.zip`, and `unzip -l` shows only `apps/app-<run6>/...` with `OWNER` and `app.yaml`.
  Record PASS/FAIL lines in `docs/superpowers/evidence/2026-12-15-ops-training-repo-evidence.md` (created on a follow-up branch with the Task 8 results).

---

### Task 8: Live end-to-end verification on dev (BLOCKED)

**Blocked until all of these are closed:**
- SMOCI-379: role `ops-training-deploy`, OIDC subject template, access entry, RBAC, and the `TRAINING_DEPLOY_ROLE_ARN` variable in `training-dev`.
- SMOCI-380: operator facts O4. If the operator does not copy `spec.image` verbatim including `:tag@sha256:`, or if it sets `imagePullSecrets` or a non-default `serviceAccountName` on the pod template, **stop**: that needs a spec revision, not a plan change.
- SMOCI-381: the `ghcr-pull` Secret attached to the `default` ServiceAccount, with the spec 7.8 checks passing.
- SMOCI-382 (done): the instructor team `ops-training-instructors` exists with Write on the repo and instructors only.
- SMOCI-383: CODEOWNERS and workflows committed by the platform admin, code-owner review on, and after the first check run, the required check `check` pinned to the GitHub Actions app.

**Files:** Create `docs/superpowers/evidence/2026-12-15-ops-training-repo-evidence.md` on a new branch `ops-repo-evidence`. Each line reads `- <S#|step> | PASS/FAIL | <timestamp> | <measurement>`. No secret values, ever.

**Interfaces:**
- Consumes: everything from Tasks 1 to 7, merged and shipped.
- Produces: the evidence file.

Who acts: the user (with admins where noted) runs every GitHub and AWS action. The agent prepares the exact commands and records results.

- [ ] **Step 1: Copy the staged files (user, bypass PR; spec section 8 row 2).** Copy `ops-training-repo/` from `origin/main` into the parent repo root and merge through the bypass. Parity: in a fresh clone, `diff -r <clone>/.github ops-training-repo/.github && diff <clone>/README.md ops-training-repo/README.md` prints nothing.
- [ ] **Step 2: OIDC claims, once (spec 10.4).** A temporary admin workflow on `main` with `environment: training-dev` and `id-token: write` prints only the decoded claims, never the token. Expected: `sub` = `repo:fubotv/Ops_Training_Repo:environment:training-dev:job_workflow_ref:fubotv/Ops_Training_Repo/.github/workflows/training-app-deploy.yml@refs/heads/main` for the deploy file. Delete the temporary workflow afterwards.
- [ ] **Step 3: Secret-exposure probes (spec 10.4).**
  - A branch-push workflow and a `pull_request` workflow, each declaring `environment: training-dev` and printing only `${#KEY}`, are both rejected before start with the environment protection message.
  - A branch workflow without the environment prints length `0`.
  - A branch workflow without the environment that calls configure-aws-credentials gets `Not authorized to perform sts:AssumeRoleWithWebIdentity`.
- [ ] **Step 4: Publish and merge a weather app (S1, S2, S4, S10).**
  - A learner account publishes from the course page and pushes. The check is green, an instructor approves, and the learner squash-merges.
  - S1: the run is green. `docker manifest inspect ghcr.io/fubotv/ops_training_repo/<app>:<merge sha>` succeeds. `kubectl --context vat-dev -n training get application <app> -o jsonpath='{.spec.image}'` ends with the run's digest. A ready pod's `.status.containerStatuses[*].imageID` ends with the same digest.
  - S2: from a laptop on VPN, after DNS appears, `curl -sS "https://<app>-training.tools.fubotv.net/<weather route from the build package API section>?city=London"` returns HTTP 200 with a numeric temperature.
  - S4: record the summary's per-phase seconds and the total.
- [ ] **Step 5: Temperature-unit change (S3).** Record the Secret `<app>-openweather` `.metadata.uid` and the host. Merge a hand-edited unit change. Expected: same host, same uid, a new digest on the ready pod.
- [ ] **Step 6: Scope and ownership (S6, spec 10.4).** Each of these PRs must fail `check`: a bad folder name; a second folder; a file under `.github/`; a CODEOWNERS edit; a cross-folder rename; a new folder whose OWNER is not the author; an existing folder changed by a non-owner; an OWNER change. Posting a commit status named `check` through the API must not unblock a PR. On push, an instructor-bypassed OWNER change fails the `build` job's validate step.
- [ ] **Step 7: Serialization (S8).** Three merges to one app within 30 seconds. Expected: deploy legs never overlap (compare start and end times in `gh run list --workflow training-app-deploy.yml --json`); the middle run is cancelled or skipped by the guard; the Application's image ends on the newest merge's digest.
- [ ] **Step 8: Log search (S7).** For each run of both workflows: `gh run view <id> --log > .claude/ops-repo-work/logs/<id>.txt`. The admin types the key into a hidden prompt: `read -rs K; grep -lF -- "$K" .claude/ops-repo-work/logs/*.txt | wc -l; unset K`. Expected: `0`. Then delete the logs directory.
- [ ] **Step 9: Daily pull-check.** After the next weekday 13:17 UTC run, the `pull-check` job is green. Expected log line: `No image pull failures.`.
- [ ] **Step 10: S5, S9, S11 from the repo.** S5: `test_check_workflow_has_no_secret_login_or_push` passes, and the live check log has no `login` or `push`. S9: Task 1's YAML and manifest tests plus the parity test pass (run it once on a machine with kind). S11: the full suite shows only the baseline failures. Record all three, commit the evidence file by explicit path, and hand it to the user.

**Success criteria (spec section 9):**

| # | Measured as |
|---|---|
| S1 | green run; `:<merge sha>` exists; `.spec.image` and a ready pod's `imageID` both end with the run digest |
| S2 | London weather route returns 200 with a numeric temperature from a VPN laptop |
| S3 | same host and same Secret uid after a second merge |
| S4 | summary shows per-phase and total seconds; first live value recorded |
| S5 | check workflow has no `secrets.`, no `environment:`, only `contents: read`; log has no push or login |
| S6 | all eight scope/ownership PRs fail `check`; push-time OWNER change fails `build` |
| S7 | zero key hits across all live run logs; the mock test proves no argv exposure |
| S8 | no overlapping deploy legs; the app ends on the newest commit |
| S9 | applied JSON equals `manifest` output; unsafe and mistyped `app.yaml` fixtures rejected |
| S10 | zip entries all under `apps/<app>/`, OWNER = login, email absent; 400 fixed messages; 409 without `_status.json` |
| S11 | every pre-existing `architect/tests` test passes (two cache-bust strings updated, see the file map) |

---

## Self-review (done at authoring time)

- **Spec coverage:**
  - 7.3 → Task 3; 7.5 → Task 1; 7.6 → Task 2; 7.7 → Tasks 1 and 4; 7.9 → Tasks 4 to 6; 7.2 CODEOWNERS and README → Task 7.
  - Section 8 → Task 7 README and Task 8 prerequisites. Section 9 → Task 8 table. Test plan 10.1 to 10.4 → Tasks 1 to 3 (actionlint/shellcheck as skip-if-absent tests), 4 to 6, and 8.
  - 7.4 and 7.8 are admin work under SMOCI-379/381, verified in Task 8.
  - Non-goals are respected: no deployer, template or kit-route edits; no deletion handling.
- **Interface consistency:**
  - `validate_dir`, `application` and the CLI names match between Tasks 1, 2 and 4.
  - The template variables `publish_name`/`publish_host`/`repo_url` match between Tasks 5 and 6.
  - Step ids `scope`/`apps`/`digest`/`image`/`guard`/`pods`/`pull-scan` are used only in Task 3.
- **Spec conflicts settled:**
  - The cache-bust bump (7.9) contradicts S11 "unchanged" for two assertions. The plan updates only those strings.
  - `pull-check` is a job inside `training-app-deploy.yml`, not a third workflow (spec 7.2/7.3).
- **Proportion:** the plan gives signatures, rules, test assertions and step tables, not function bodies. The only algorithm written out is the YAML event scan.
