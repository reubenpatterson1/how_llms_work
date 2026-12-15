# Module 5: publish generated apps to Ops_Training_Repo and deploy them with GitHub Actions. Design

Date: 2026-12-15, revised the same day after a design review. Status: design only. Branch: `ops-repo-design`.

How to read this document:
- **User's decision** means the course owner chose it. Do not change it.
- **Claude's call** means the author chose it. All of these are listed in section 14, so the user can check them.
- Anything not yet decided is in section 11.
- Paths starting with `apps/` or `.github/` are inside the parent repo `fubotv/Ops_Training_Repo`. All other paths are relative to this repository.

---

## 1. Intent and why

Module 5 of the LLM Engineering Course teaches a real pull request (PR) to deploy flow. The learner:
1. puts the app the Architecture Agent generated into GitHub;
2. makes a change and opens a PR;
3. merges it to `main`.

A GitHub Actions workflow then builds the container image and deploys it to the dev cluster.

This replaces today's manual loop. Today every change means a rebuild in the course app, every run gets a new app name and URL, and the OpenWeather key has to be typed again each time. It also replaces the ECR push path.

## 2. Goals

1. A learner can get their generated app into the parent repo from the course app's Deploy page: one zip download plus copy-paste git commands. They need no AWS, kubectl or Docker on their laptop.
2. Merging a PR that changes `apps/<app>/` builds an image, pushes it to ghcr.io and deploys it to namespace `training`, with no human step after the merge.
3. Later changes (for example the temperature unit) are hand edits through a PR to the same folder. App name, URL and Secret stay the same.
4. Learners never need to handle the OpenWeather key: it comes from a GitHub Environment secret.
   - An approved app could still print the key. The key-shaped-text scan only catches mistakes; it is not a control.
   - Learners can also read the key from the cluster (see A1).
5. Every PR gets a check that validates the folder and builds the image. The check uses no secret, does not push, and has no cluster access.

## 3. Non-goals

- A GitOps controller (Argo CD, Flux).
- Production, or any environment other than dev / `training`.
- Image scanning or signing.
- Retiring the old ECR / laptop-kit path. That is a separate change, made after this path is verified end to end.
- Changing the generated app, the builder, or `architect/templates/deploy_template.yaml`.
- Publish updating an existing folder. Every new course run is a new app; updates are hand edits through a PR.
- Deleting cluster resources when a folder is deleted.
- Rotating the key automatically. Re-running the deploy for the same commit does not restart pods, so a rotated key reaches an app only at its next deploy with a new commit.

## 4. Anti-goals (must never happen)

1. The OpenWeather key or the ghcr pull token appears in a workflow log, a process argument list (argv), an image, the zip, the repo, or the course server's storage or logs.
2. A workflow applies bytes a learner wrote to the cluster, or deploys anywhere except namespace `training` under the folder's own name.
3. A learner changes another learner's app folder. This is enforced by the "PR author must equal OWNER" check plus required review (section 7.3).
4. The learner's email is written anywhere other than their local git config, or is used for any permission decision.

## 5. Constraints and measured facts (as of 2026-12-15)

**Cluster**
- EKS `vat-development-blue`, kube context `vat-dev`, namespace `training`, region us-east-1, account 650127479436.
- Apps are deployed through the platform's `Application` resource (`app.smo.tools.fubotv.net/v1alpha1`). The platform operator then creates the Deployment, Service and Ingress, all with the Application's name.
- The cluster API endpoint is both public (`publicAccessCidrs` 0.0.0.0/0) and private. This was measured with `aws eks describe-cluster`, and it settles the conflict between the two 2026-11-30 documents. A GitHub-hosted runner can therefore reach it.
- Cluster auth mode is `API_AND_CONFIG_MAP` (from `docs/superpowers/specs/2026-11-30-training-deploy-role-request.md`).
- The account already has the GitHub OIDC provider `arn:aws:iam::650127479436:oidc-provider/token.actions.githubusercontent.com` (same document).
- The app load balancer is assumed to be internal, so a hosted runner cannot call the app over HTTP (open item O5). The workflow therefore checks health through Kubernetes only.

**App names, URL and certificate**
- Host: `app-<run6>-training.tools.fubotv.net`. TLS certificate: `arn:aws:acm:us-east-1:650127479436:certificate/18d4217b-cfa1-4420-8710-269e7cf37f36`, copied from `architect/templates/deploy_template.yaml`.
- DNS lesson: looking up a brand-new host name too early makes resolvers cache the failure for about 15 minutes. Nothing in the workflow looks up the app's host name.
- The course app's current code names apps `<spec_slug>-<run6>`. The Publish path overrides this with `app-<run6>`.

**Learner rights in namespace `training`** (measured with `kubectl auth can-i` from the course instance role, which the user says has the same rights as learners):
- Learners can get, list, create, patch and delete Secrets and ServiceAccounts.
- So any learner can read the OpenWeather key and the ghcr pull token with kubectl. The GitHub Environment does not protect against this. It is accepted risk A1.

**Repo setup already done** (by the user and admins):
- Repo `fubotv/Ops_Training_Repo`: internal, default branch `main`, forking disabled. Default workflow permissions are read; "Actions can approve PRs" is off.
- Ruleset `protect-main` on the default branch:
  - deletion and force-push blocked;
  - a PR is required, with 1 approval;
  - stale approvals are dismissed and the last push must be approved;
  - squash merge only;
  - code-owner review is OFF until the instructor team and CODEOWNERS exist;
  - bypass is allowed for enterprise owners, one enterprise role, and the user.
- Ruleset `no-tags` blocks all tags.
- Environment `training-dev`: deployment branches limited to `main`, holding the Environment secret `OPENWEATHER_API_KEY`. The repo-level copy has been deleted.
- Team `ops-training-learners` has Write on the repo and five learners as members. The org default permission is read; learners needed this team to push.

## 6. Approaches considered

| Approach | Verdict |
|---|---|
| **A. GHCR plus GitHub-hosted runners**, authenticating to EKS with GitHub OIDC | **Chosen** (user's decision). |
| B. Keep ECR, push from the workflow | Rejected: the user chose no ECR. |
| C. Build inside the cluster | Rejected: it still needs a registry and adds a privileged build workload. |
| D. Pull-based GitOps controller | Rejected for now: one more tool to run and teach. Kept as a future option. |
| E. Self-hosted runner inside the network | Dropped: the endpoint is public (measured), so hosted runners work and nothing needs hosting. |

## 7. The design

### 7.1 User's decisions

- **U1.** The parent repo is `fubotv/Ops_Training_Repo`. Each app lives in its own folder `apps/app-<run6>/`; the user's "sub-repo" is read as one folder per app.
- **U2.** `OPENWEATHER_API_KEY` is an Environment secret of `training-dev` (done).
  - Only the deploy job declares `environment: training-dev`.
  - The PR check job declares no environment and gets no secret.
- **U3.** The workflow builds and deploys. There is no ECR; the registry is ghcr.io.
- **U4.** The target is the dev cluster, namespace `training`, through an `Application`, with the host and certificate in section 5.
- **U5.** Every job runs on a GitHub-hosted runner. There is no self-hosted runner.
- **U6.** Ownership is by GitHub login.
  - `apps/<app>/OWNER` holds one login.
  - CODEOWNERS has no per-learner lines; instructors own `/apps/` and `/.github/`.
  - Learner PRs never touch `.github/`.
- **U7.** The learner's fubo email is collected only for commit identity (repository-local `git config user.email`).
- **U8.** The org allows a classic personal access token on a service account for pulling images. Lifetime and SSO authorization are checked when the token is created.
- **U9.** Updates are hand edits through a PR to the same folder. Publish never targets an existing folder.

### 7.2 Parent repo layout

```
Ops_Training_Repo/
├── README.md                              # admin-written, short
├── .github/
│   ├── CODEOWNERS
│   ├── workflows/
│   │   ├── training-app-check.yml         # name: training-app-check; job id: check
│   │   └── training-app-deploy.yml        # name: training-app-deploy; jobs: detect, build, deploy, pull-check
│   └── scripts/training/
│       ├── requirements.txt               # pyyaml==6.0.2 with --hash lines
│       ├── training_apps.py               # Python 3.12 + PyYAML: changed | validate | field | manifest
│       └── deploy_app.sh                  # bash: Secret, apply, wait, diagnostics, summary
└── apps/
    └── app-3f9a1c/
        ├── OWNER                          # one GitHub login, lowercased
        ├── app.yaml                       # for reading and validation only; never applied
        ├── Dockerfile
        ├── package.json | requirements.txt
        ├── .env.example
        └── src/...
```

`.github/CODEOWNERS`, written once by an admin. The team name is open item O1. The team must be visible, not secret, for GitHub to accept it as a code owner.
```
*          @fubotv/ops-training-instructors
/apps/     @fubotv/ops-training-instructors
/.github/  @fubotv/ops-training-instructors
```

All files above except `apps/` are written and tested in this repo under `ops-training-repo/`, which mirrors the parent repo's layout. An admin copies them over in one PR.

### 7.3 Workflows

Rules for both workflow files:
- `permissions: {}` at the top; each job grants its own permissions.
- Every action is pinned to a full commit SHA, with the release in a comment.
- `defaults.run.shell: bash`. Scripts start with `set -euo pipefail`. Never `set -x`.
- The triggers `pull_request_target`, `workflow_call` and `workflow_run` must not appear (a test pins this).
- Python setup is `actions/setup-python` with `3.12`, then `pip install --require-hashes -r <requirements.txt>`.

**`training-app-check.yml`**
- Trigger: `pull_request`, `branches: [main]`, no `paths` filter, so the required check always reports.
- Job `check`: `ubuntu-24.04`, `permissions: {contents: read}`, no environment, no `secrets.` reference, 15 minutes.

Steps:
1. Checkout the PR head with `fetch-depth: 0`. Set `BASE=github.event.pull_request.base.sha`, `HEAD=...head.sha`, and `PR_AUTHOR=github.event.pull_request.user.login`, all passed via `env:`, never interpolated into the script text.
2. Load the trusted tools from the base commit, never from the PR:
   - `git show "$BASE:.github/scripts/training/training_apps.py" > "$RUNNER_TEMP/training_apps.py"`;
   - the same for `requirements.txt`;
   - then install.
3. Scope check: `git diff --name-only -z --no-renames "$BASE...$HEAD"`. Every path must be `apps/<one name>/<something>`, with the same name for all paths. Otherwise the check fails with `Learner PRs may change files in exactly one apps/<app>/ folder and nothing else.`
   - Because renames are off, a move between folders counts as two apps.
   - A PR with no paths under `apps/` also fails.
   - Admin or instructor PRs (for example to `.github/`) fail this check and are merged through the ruleset bypass.
4. `python3 "$RUNNER_TEMP/training_apps.py" validate apps/<app> --base-ref "$BASE" --pr-author "$PR_AUTHOR"`.
5. `docker build --platform linux/amd64 apps/<app>`. No tag, no login, no push.

**`training-app-deploy.yml`**

Triggers:
- `push` to `branches: [main]` with `paths: ['apps/**']`;
- `workflow_dispatch` with input `app`. Only a run from `main` can deploy, because the environment rejects other branches;
- `schedule` with `cron: '17 13 * * 1-5'`, which runs `pull-check` only.

Job `detect`:
- `ubuntu-24.04`, `contents: read`, skipped on `schedule`.
- On push:
  - If `github.event.before` is all zeros or unknown, fail with `Cannot work out which apps changed. Re-run per app with "Run workflow" on main.`
  - Otherwise `apps=$(training_apps.py changed --range "$BEFORE..$GITHUB_SHA")`.
- On dispatch: the input must match `^app-[0-9a-f]{6}$` and the folder must exist; then `apps=["<app>"]`.
- Output: `apps` (a JSON array).

Job `build`:
- `needs: detect`, `if: needs.detect.outputs.apps != '[]'`.
- Matrix over `apps`, `fail-fast: false`.
- `ubuntu-24.04`, `permissions: {contents: read, packages: write}`, no environment, 20 minutes.

Steps:
1. Checkout `github.sha`, then set up Python.
2. Validate: `training_apps.py validate apps/$APP`, plus `--base-ref "$BEFORE"` on push events. This keeps owner-change protection at push time.
3. Log in to ghcr.io: `printf '%s' "$GH_TOKEN" | docker login ghcr.io -u "$GITHUB_ACTOR" --password-stdin`, with `GH_TOKEN` set from `secrets.GITHUB_TOKEN` on this step only.
4. Build and push: `IMAGE=ghcr.io/fubotv/ops_training_repo/$APP:$GITHUB_SHA`, then `docker buildx build --platform linux/amd64 --push --label org.opencontainers.image.source=https://github.com/fubotv/Ops_Training_Repo --metadata-file "$RUNNER_TEMP/meta.json" -t "$IMAGE" apps/$APP`.
5. Read `containerimage.digest` from `meta.json`. It must match `^sha256:[0-9a-f]{64}$`.
6. Upload `$IMAGE@<digest>` as artifact `image-$APP` with `retention-days: 1`.
   - Re-running this run after a day fails; use "Run workflow" on main instead.

Job `deploy`:
- `needs: [detect, build]`.
- `if: ${{ !cancelled() && needs.detect.result == 'success' && needs.detect.outputs.apps != '[]' }}`.
- Matrix as for `build`.
- `ubuntu-24.04`, `environment: training-dev`, `permissions: {contents: read, id-token: write}`.
- `concurrency: {group: training-deploy-${{ matrix.app }}, cancel-in-progress: false}`, 15 minutes.

Steps:
1. Download `image-$APP`. If it is missing, fail with `Build failed for <app>; nothing to deploy.`
2. Checkout `github.sha` with `fetch-depth: 0`. Newest-commit guard: `git fetch origin main`. If `git rev-list "$GITHUB_SHA..origin/main" -- apps/$APP` is not empty, write `Skipped: a newer commit changes apps/<app> and will deploy it.` to the summary and stop successfully.
3. Set up Python, then run `training_apps.py validate apps/$APP`.
4. Get AWS credentials: `aws-actions/configure-aws-credentials` with `role-to-assume: ${{ vars.TRAINING_DEPLOY_ROLE_ARN }}`, `aws-region: us-east-1`.
5. Write a job-local kubeconfig: `aws eks update-kubeconfig --name vat-development-blue --region us-east-1 --alias vat-dev --kubeconfig "$RUNNER_TEMP/kubeconfig"`, and export `KUBECONFIG`.
6. Run `deploy_app.sh` with env `APP`, `IMAGE`, `APP_DIR`, and `OPENWEATHER_API_KEY: ${{ secrets.OPENWEATHER_API_KEY }}` (this step only).

Job `pull-check`:
- Runs on `schedule` only. `ubuntu-24.04`, `environment: training-dev`, `id-token: write`.
- Steps 4 and 5 as in `deploy`, then `kubectl --context vat-dev -n training get pods -o json`.
- Fails, listing pod names and reasons, if any container whose image starts with `ghcr.io/fubotv/ops_training_repo/` is waiting with `ErrImagePull` or `ImagePullBackOff`.

Known behaviours to document in the parent repo's README:
- `[skip ci]` in a squash commit message silently skips the deploy.
- With `cancel-in-progress: false`, GitHub keeps only one pending run per group. With three quick merges, the middle run is cancelled, and the newest one deploys.
- GitHub disables scheduled workflows after 60 days without repo activity.

### 7.4 AWS role and which events can deploy

- **Role:** a new dedicated role, `ops-training-deploy`. Do not extend `llm-course-training-deploy`, because its `repo:fubotv/llm-wx-*` trust must not carry over.
- **Subject template:** customise the repo's OIDC subject template with `PUT /repos/fubotv/Ops_Training_Repo/actions/oidc/customization/sub` and body `{"use_default": false, "include_claim_keys": ["repo", "context", "job_workflow_ref"]}`. First confirm no org-level template overrides it (`GET` on the same path, and on the org).
- **Trust policy:**

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": { "Federated": "arn:aws:iam::650127479436:oidc-provider/token.actions.githubusercontent.com" },
    "Action": "sts:AssumeRoleWithWebIdentity",
    "Condition": { "StringEquals": {
      "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
      "token.actions.githubusercontent.com:sub": "repo:fubotv/Ops_Training_Repo:environment:training-dev:job_workflow_ref:fubotv/Ops_Training_Repo/.github/workflows/training-app-deploy.yml@refs/heads/main"
    } }
  }]
}
```

- **Permissions policy:** only `eks:DescribeCluster` on `arn:aws:eks:us-east-1:650127479436:cluster/vat-development-blue`.
- **EKS access entry:** type STANDARD, Kubernetes group `ops-training-deployers`, no access-policy association.
- **RBAC:** a Role and RoleBinding in `training`. Nothing cluster-scoped, no `delete`, no `pods/log`.

| apiGroup | resource | verbs |
|---|---|---|
| `app.smo.tools.fubotv.net` | applications | get, create, patch |
| `""` | secrets | get, create, patch |
| `apps` | deployments, replicasets | get, list, watch |
| `""` | pods | get, list, watch |

Which events can deploy:
- **Passes:** a push to `main`, and `workflow_dispatch` or `schedule` run from `main`. These are the only cases where the environment admits the job and the subject equals the trusted string.
- **Rejected by the environment before the job starts:** a push or dispatch on any other branch, or a `pull_request` run (ref `refs/pull/N/merge`), when the job declares `environment: training-dev`.
- **Refused by AWS:** the same jobs without the environment. Their subject lacks `environment:training-dev`, so `AssumeRoleWithWebIdentity` is refused.
- **Also refused:** any other workflow file on `main`, because `job_workflow_ref` differs. A reusable workflow called from elsewhere is refused for the same reason: the role binds the calling workflow's `job_workflow_ref`.

### 7.5 `training_apps.py` contract

Constants:
- `APP_RE = ^app-[0-9a-f]{6}$`
- `LOGIN_RE = ^[a-z0-9](?:[a-z0-9]|-(?=[a-z0-9])){0,38}$`, matched after lowercasing
- `NAMESPACE`, `HOST_SUFFIX = -training.tools.fubotv.net`
- `CERT_ARN` as in section 5
- `IMAGE_PLACEHOLDER = IMAGE_SET_BY_WORKFLOW`
- `HEALTH_RE = ^/[A-Za-z0-9._~/-]{0,255}$`
- port range 1024 to 65535

Errors: one stderr line per problem, `ERROR: apps/<app>: <text>`, then exit 1. Never print matched secret-shaped text.

**`changed --range R`**
- Runs `git diff --name-only -z --no-renames R -- apps/`.
- These make it exit 1, listing every bad path: a path with no third segment, or a second segment that fails `APP_RE`.
- Folders missing from the working tree are reported as `NOTICE: apps/<app> was deleted; its Application is not removed automatically.` and left out.
- Prints the sorted names as compact JSON.

**`validate DIR [--base-ref SHA] [--pr-author LOGIN]`** reports every failing check, not just the first:
1. The folder name matches `APP_RE`.
2. No symlinks. Total size is at most 5 MiB, checked before anything is parsed.
3. None of these files exist: `.env`, `.env.*` except `.env.example`, `.npmrc`, `.netrc`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `id_rsa*`.
4. No UTF-8 file has a hex run of 32 or more characters, other than runs of exactly 64. This is the same rule as `deploy_kit._looks_like_credential`, and it only catches mistakes.
5. `Dockerfile` exists.
6. `OWNER` is exactly one line holding a login that matches `LOGIN_RE`. Otherwise: `OWNER file is missing or invalid: it must hold the owner's GitHub username on one line`.
7. `app.yaml` safety: scan the PyYAML event stream (`yaml.parse`) and reject any of these:
   - an alias, or a node with an anchor;
   - a node with an explicit tag;
   - a mapping key `<<`;
   - a non-scalar mapping key;
   - a duplicate key in a mapping;
   - more than one document.
8. `app.yaml` shape: after `yaml.safe_load`, the document must equal the 7.7 shape exactly.
   - Every value is compared with its exact type (`type(v) is int`, so `True` and `1.0` fail).
   - `metadata.name` is the folder name, `namespace` is `training`, the host is `<folder>-training.tools.fubotv.net`, and `image` is `IMAGE_SET_BY_WORKFLOW`.
   - `containerPort` is in range and the health path matches `HEALTH_RE`.
   - `env` is either absent or the one exact `OPENWEATHER_API_KEY` item.
9. With `--base-ref`, if `SHA:<DIR>/OWNER` exists:
   - the current OWNER must equal it (case-insensitive), otherwise: `OWNER cannot change in a PR; ask an instructor.`;
   - with `--pr-author`, the author must equal the base OWNER, otherwise: `Only the owner (<login>) can change this app; an instructor can merge it instead.`

   With `--pr-author` and no base OWNER (a new folder), the author must equal the new OWNER, otherwise: `The PR author must be the GitHub user named in OWNER.`

On success it prints `OK apps/<app> owner=<login>`.

**`field DIR NAME`** runs `validate DIR` without `--base-ref`, then prints one value. `NAME` is one of:
- `port`
- `healthcheck_path`
- `needs_secret` (`yes` or `no`)
- `owner`

**`manifest DIR --image IMAGE`**
- Runs `validate DIR` first.
- `IMAGE` must match `^ghcr\.io/fubotv/ops_training_repo/<folder>:[0-9a-f]{40}@sha256:[0-9a-f]{64}$`.
- Prints the Application as JSON, built from the constants plus only these validated values: port, health path, needs_secret, and the image.
- No byte of `app.yaml` is copied into the output.

### 7.6 `deploy_app.sh` contract

Inputs:
- env `APP`, `IMAGE`, `APP_DIR`, `OPENWEATHER_API_KEY`;
- test-only overrides `KUBECTL` (default `kubectl`), `OPERATOR_TIMEOUT_S=120`, `ROLLOUT_TIMEOUT_S=300`, `READY_TIMEOUT_S=120`, `POLL_S=5`;
- fixed in the script: `CTX=vat-dev`, `NS=training`.

Every kubectl call is `"$KUBECTL" --context "$CTX" -n "$NS" ...`. Phases are timed with `SECONDS`.

1. The first statement after `set -euo pipefail` is `key="${OPENWEATHER_API_KEY-}"; unset OPENWEATHER_API_KEY`.
2. Read `NEEDS_SECRET` and `OWNER` with `field`. `DIGEST=${IMAGE##*@}`.
3. Secret, only when `NEEDS_SECRET=yes`:
   - Trim blanks and CR from `key`. If it is empty, fail with `OPENWEATHER_API_KEY is not set for environment training-dev; ask an admin`, and leave any existing Secret untouched.
   - Otherwise: `printf '%s' "$key" | kubectl create secret generic "$APP-openweather" --from-file=OPENWEATHER_API_KEY=/dev/stdin --dry-run=client -o yaml | kubectl apply --server-side --force-conflicts --field-manager=ops-training-deploy -f -`.
   - Then `key=""; unset key` in every case.
4. Apply the Application: `training_apps.py manifest "$APP_DIR" --image "$IMAGE" | kubectl apply -f -`.
5. Operator wait: poll the Deployment until ANY container in `.spec.template.spec.containers[*].image` ends with `@$DIGEST`, up to `OPERATOR_TIMEOUT_S`.
6. `kubectl rollout status deployment/$APP --timeout=${ROLLOUT_TIMEOUT_S}s`.
7. Ready pod check: build a selector from the Deployment's `.spec.selector.matchLabels`. Poll until at least one pod has condition `Ready=True` and ANY `containerStatuses[*].imageID` ends with `@$DIGEST`, up to `READY_TIMEOUT_S`.
8. On failure after step 4, print diagnostics, then exit 1. Never run `kubectl logs`, because app logs may contain the key.
   - `kubectl get application/$APP deployment/$APP -o wide`;
   - each selected pod's name, phase and container waiting reasons (so `ErrImagePull`, `ImagePullBackOff` and `CrashLoopBackOff` show up).
9. Write the job summary:
   - app, owner login, image, `https://$APP-training.tools.fubotv.net/`, seconds per phase and in total;
   - the DNS note: `The app is running. DNS for a new address can take a few minutes to appear. If the link does not open yet, wait 2 to 3 minutes and try again; opening it too early can make your computer remember the failure.`
   - The script never looks up or calls the app's host name.

### 7.7 The Application

`app.yaml` in the zip is rendered by the existing `deployer.render_yaml` with `deploy_template.yaml` unchanged, and its image is `IMAGE_SET_BY_WORKFLOW`. `training_apps.py manifest` builds the same structure from constants. Example for `app-3f9a1c`:

```yaml
apiVersion: app.smo.tools.fubotv.net/v1alpha1
kind: Application
metadata: { name: app-3f9a1c, namespace: training }
spec:
  image: IMAGE_SET_BY_WORKFLOW        # workflow: ghcr.io/fubotv/ops_training_repo/app-3f9a1c:<sha>@sha256:<digest>
  replicas: 1
  resources: { requests: { cpu: 50m, memory: 64Mi }, limits: { memory: 128Mi } }
  ports: [ { name: http, containerPort: 3000 } ]          # validated value
  healthcheck: { path: /healthz, portName: http }         # validated value
  env:                                                    # only if needs_secret
    - name: OPENWEATHER_API_KEY
      valueFrom: { secretKeyRef: { name: app-3f9a1c-openweather, key: OPENWEATHER_API_KEY, optional: true } }
  ingress:
    enabled: true
    host: app-3f9a1c-training.tools.fubotv.net
    path: /
    portName: http
    tls: { certificateArn: arn:aws:acm:us-east-1:650127479436:certificate/18d4217b-cfa1-4420-8710-269e7cf37f36 }
```

### 7.8 Image pull from ghcr.io

**Pull path:**
- A Secret `ghcr-pull` of type `kubernetes.io/dockerconfigjson` in `training`, attached to the `default` ServiceAccount's `imagePullSecrets`.
- It holds a classic token with `read:packages` only, from a service account that can read only these packages.
- The manifest has no pull field.

**Verify before the first deploy:**
- `kubectl -n training get sa default -o jsonpath='{.imagePullSecrets}'` lists `ghcr-pull`.
- `kubectl -n training get deploy <any operator-made app> -o jsonpath='{.spec.template.spec.serviceAccountName}|{.spec.template.spec.imagePullSecrets}'` should print an empty or `default` service account and no pull secrets.
- After the first deploy, `kubectl -n training get pod <pod> -o jsonpath='{.spec.imagePullSecrets}'` shows `ghcr-pull`.

**Failure modes:**
- If the operator sets `imagePullSecrets` on the pod template, the ServiceAccount's list is silently ignored.
- Something that reconciles the `default` ServiceAccount can remove the attachment.
- When the token expires or loses SSO authorization, new pods get `ErrImagePull`. Running pods keep working until they are rescheduled.
- A learner can squat a package name (`ghcr.io/fubotv/ops_training_repo/app-xxxxxx` created outside this repo). The workflow's `GITHUB_TOKEN` then gets 403 on push; an instructor deletes the squatted package.
- The daily `pull-check` job and the deploy diagnostics surface pull failures.

### 7.9 Course-app changes

**New file `architect/publish_kit.py`** (next to `deploy_kit.py`).

Constants:
- `REPO_URL = "https://github.com/fubotv/Ops_Training_Repo"`
- `IMAGE_PLACEHOLDER`, `LOGIN_RE`, `HEALTH_RE` and the port range, the same as in 7.5
- `EMAIL_RE = ^[a-z0-9](?:[a-z0-9._+-]{0,62}[a-z0-9])?@(?:fubo\.tv|fubotv\.net)$`
- `MAX_INPUT = 100`
- `ALLOWED_SECRET_ENV = ("OPENWEATHER_API_KEY",)`

Exceptions:
- `PublishError(ValueError)`
- `PublishTooLarge(PublishError)`
- `InvalidLogin(PublishError)`, with the fixed message `Enter your GitHub username (letters, numbers and single hyphens, up to 39 characters)`
- `InvalidEmail(PublishError)`, with the fixed message `Enter your fubo email address (ending in @fubo.tv or @fubotv.net)`
- Neither of the last two ever includes the input in its message.

Functions:
- `app_name_for_run(run_id)` returns `"app-" + run_id[:6]`.
- `normalize_login(raw)` and `normalize_email(raw)`:
  - a non-string input, or one longer than `MAX_INPUT`, is rejected;
  - otherwise `strip().lower()`, then fullmatch against the pattern.
- `render_app_yaml(app_name, port, healthcheck_path, secret_env)`:
  - raises `PublishError` if the port is outside 1024 to 65535, if the health path fails `HEALTH_RE`, or if a secret name is not allowed;
  - otherwise calls `deployer.render_yaml(..., namespace="training", image=IMAGE_PLACEHOLDER, host=f"{app_name}-training.tools.fubotv.net", ...)`.
  - The error messages:
    - port: `Cannot publish: the app's port <n> is outside 1024-65535.`
    - health path: `Cannot publish: could not find a usable health check route.`
    - secret: `This app needs the secret <NAME>, but the training repo only provides OPENWEATHER_API_KEY. Ask an instructor.`
- `build_publish_zip(run_id, workspace, login, port, healthcheck_path, secret_env) -> bytes`:
  - Every entry is under `apps/<app>/`.
  - Workspace files come from `deploy_kit.workspace_entries`, with `ws/` replaced by `apps/<app>/`. They keep 0755 if the source file is executable, otherwise 0644.
  - It applies the 5 MiB cap (`PublishTooLarge`) and the credential scan.
  - A workspace file named `OWNER` or `app.yaml` at the top level raises `PublishError`.
  - It adds `app.yaml` and `OWNER` (`"<login>\n"`). The email is never passed in.

**`architect/webapp.py`**
- `deploy_page()` additionally passes `publish_name`, `publish_host` and `repo_url`.
- New helper `_build_succeeded(workspace)`, using the same rule as the kit route. The kit route is not edited.
- New route `POST /deploy/publish`. JSON body: `{run_id, github_login, email}`. It checks, in this order:
  - not a JSON object: 400;
  - bad `run_id`: 400;
  - bad login: 400 with the fixed message;
  - bad email: 400 with the fixed message;
  - workspace or `_package.yaml` missing, or no Dockerfile: 404 with the existing messages;
  - `_status.json` missing or the build unsuccessful: 409 `The build did not finish successfully; fix it and re-run the build before publishing`;
  - port, health path and secret_env are derived as in `_resolve_deploy_fields`. `PublishTooLarge` returns 413 and any other `PublishError` returns 400;
  - success: 200, `application/zip`, `Content-Disposition: attachment; filename="publish-app-<run6>.zip"`, `Cache-Control: no-store`.
  - The email is validated and then discarded. Neither the email nor the login is logged, stored or sent to analytics.

**Known gap:**
- `derive_port` only recognises `.listen(<n>)`, so Python apps silently get port 3000.
- `derive_healthcheck_path` can return junk such as `PORT` (from `os.environ.get('PORT')`). Junk now fails `HEALTH_RE`, so publishing stops with a clear error.
- A wrong but in-range port is published as is. The learner fixes it with a PR that edits `containerPort`.

**`architect/templates/deploy.html`**
- Header: `Publish this app to GitHub. A merge to main builds and deploys it automatically.`
- The URL card shows `https://{{ publish_host }}/`.
- A new `#publish-panel` under the header contains:
  - `#publish-login`, labelled `Your GitHub username (you must open the PR from this account)`;
  - `#publish-email`, labelled `Your fubo email (used only as your git commit email on your laptop; not stored or uploaded to GitHub by this page)`;
  - a `#publish-download` button, `Download publish zip`, and an `#publish-error` line;
  - a hidden `#publish-steps` section with the git commands textarea and a Copy button, an `Open the pull request` link to `{{ repo_url }}/compare/main...add-{{ publish_name }}?expand=1`, a `Watch the deploy` link to `{{ repo_url }}/actions/workflows/training-app-deploy.yml`, and the text `Your app will be at https://{{ publish_host }}/ and keeps this address. To change it, edit files in apps/{{ publish_name }}/ on a new branch and open another PR.`
- All current content (the kit note, editor, three buttons, log, live link and template card) moves unchanged, with the same ids, into `<details id="legacy-deploy">`, summary `Older deploy method (being retired)`.
- Cache-bust: `deploy.js?v=20261215b`.

**`architect/static/deploy.js`**: existing code unchanged.
- On the `#legacy-deploy` `toggle` event, call `window.EDITOR && window.EDITOR.layout()`.
- A block marked `// ---- Publish to GitHub ----`:
  - POST `{run_id, github_login, email}` (both trimmed and lowercased) to `/deploy/publish`;
  - on an error response, show `body.error` with `textContent`;
  - on success, download the blob as `publish-<app>.zip`, then fill and reveal the steps using `.value`.

The git commands:
```
git clone https://github.com/fubotv/Ops_Training_Repo.git
cd Ops_Training_Repo
git config user.email "<email>"
git config user.name "Your Name"
git switch -c add-<app>
unzip ~/Downloads/publish-<app>.zip -d .
git add apps/<app>
git commit -m "Add <app>"
git push -u origin add-<app>
```
Under the commands, the page says:
- `Replace "Your Name" first.`
- Without `--global`, git config only affects this clone.
- The commit email is attribution only; signing in to GitHub is what authorises the push.

**`architect/deployer.py`**: no change.

**New staging files**, under `ops-training-repo/`: the README, CODEOWNERS, the two workflows and the three files in `scripts/training/`.

## 8. Remaining admin setup

| # | Action | Who | Why |
|---|---|---|---|
| 1 | Create the instructor team (visible, Write on the repo), commit CODEOWNERS, then turn on code-owner review in `protect-main` | org admin and user | instructors must review every app change and `.github/` |
| 2 | Commit the `ops-training-repo/` files to the parent repo through a bypass PR | repo admin | |
| 3 | After the first check run, add the required status check `check`, pinned to the GitHub Actions app | repo admin | a status posted by anything else cannot satisfy it |
| 4 | Customise the OIDC subject template (7.4), create the role `ops-training-deploy`, the access entry and the RBAC, and set the environment variable `TRAINING_DEPLOY_ROLE_ARN` in `training-dev` | AWS/platform admin and repo admin | cluster access only for the deploy workflow on main |
| 5 | Create the ghcr service account and its classic `read:packages` token, create the `ghcr-pull` Secret, attach it to the `default` ServiceAccount, and run the 7.8 checks | user and platform admin | the cluster must pull the images |

## 9. Success criteria

| # | Check | How measured |
|---|---|---|
| S1 | A merge deploys | Merging a one-line change to `apps/<app>/` produces a green run. The image `...:<merge sha>` exists. The Application's `.spec.image` ends with that run's digest. A ready pod's `imageID` ends with the same digest. |
| S2 | The app serves with the key | From a laptop on VPN, after DNS appears: the app's weather route (from its build package's API section) for city `London` returns HTTP 200 with a numeric temperature, not the 500 "API key not configured". |
| S3 | URL and Secret are stable across updates | After a second merge, the host is the same and the Secret `<app>-openweather` has the same `.metadata.uid`. |
| S4 | Time is recorded | The job summary shows seconds per phase and in total. The first live value is recorded here. |
| S5 | The PR check is clean | The check workflow has no `secrets.`, no `environment:` and only `contents: read`. Its log has no push or login. |
| S6 | Scope and ownership hold | Each of these fails `check`: a bad folder name; a second folder; any file outside `apps/<app>/`; a cross-folder rename; a new folder whose OWNER is not the PR author; an existing folder changed by a non-owner; an OWNER change. On push, the build fails on an OWNER change. |
| S7 | No secret leaks | An admin searches the logs of every live run locally for the key: zero hits. The mock test proves the key never appears in argv. |
| S8 | Runs serialize and the newest wins | Three merges to one app within 30 seconds: deploy legs never overlap, and the app ends on the newest commit. |
| S9 | Learner bytes are never applied | The applied JSON equals the output of `manifest` (see the test plan). `app.yaml` fixtures with aliases, merge keys, tags, duplicate keys or wrong types are rejected. |
| S10 | Publish works | The zip has every entry under `apps/<app>/`, `OWNER` holds the login, and the email appears nowhere in it. A bad login or email returns 400 with the fixed message. A missing `_status.json` returns 409. |
| S11 | The old path still works | All pre-existing tests in `architect/tests` pass unchanged. |

## 10. Test plan

1. `actionlint` on both workflows and `shellcheck` on `deploy_app.sh`. Run by the builder and recorded in the PR.
2. **`architect/tests/test_publish_kit.py`**:
   - zip layout, modes and OWNER content; the email is absent from every entry;
   - `app.yaml` rendering;
   - login and email validation (valid: `Alice@Fubo.TV`, `octo-cat`; invalid: other domains, `-a`, `a--b`, 40 characters, empty, `None`, longer than 100);
   - port, health path and secret rejections;
   - route status codes (400, 404, 409, 413, 200), with no input echoed back;
   - captured route output contains neither the email nor the login;
   - page pins: `#publish-panel`, `#legacy-deploy`, the cache-bust, `/deploy/publish`, and the `layout()` hook.
   - Cross-check: a generated zip, unpacked into a temporary git repo, passes `ops-training-repo/.github/scripts/training/training_apps.py validate`.
3. **`architect/tests/test_ops_training_repo.py`**:
   - `changed`: valid, invalid, deleted and root-file cases; a rename across two folders yields both names.
   - `validate`: one test per check in 7.5. YAML fixtures cover merge keys, duplicate keys, escape sequences (`"\x41pp"`), aliases, anchors, explicit tags, `replicas: true`, `containerPort: 3000.0`, and an oversized file rejected before parsing.
   - Author and owner rules: a new folder by a non-owner, an existing folder by a non-owner, and an OWNER change all fail. Owner matching is case-insensitive.
   - `manifest`: the output ignores extra bytes in `app.yaml` (for example a comment or a key in a quoted variant).
   - Parity: every accepted fixture, run through `kubectl apply --dry-run=client -o json`, equals Python's parsed view. This needs a kind cluster with a stub CRD for `applications.app.smo.tools.fubotv.net` that preserves unknown fields; the test is skipped when kind is missing.
   - `deploy_app.sh` with a mock `kubectl` on `PATH` that logs argv and stdin. Asserts:
     - the sentinel key `SENTINEL_NOT_A_REAL_KEY_000` appears only in the stdin of `create secret`;
     - every call carries `--context vat-dev -n training`;
     - an empty key fails before any apply;
     - an operator timeout and a not-ready pod each exit 1 without `kubectl logs`;
     - a scripted `ErrImagePull` appears in the diagnostics;
     - a digest on the second container counts;
     - the summary has the owner and the DNS note.
   - Workflow text pins:
     - the job ids `check`, `detect`, `build`, `deploy`, `pull-check` and the unique workflow names;
     - no `pull_request_target`, `workflow_call` or `workflow_run`;
     - the check workflow loads its script via `git show "$BASE:`;
     - only the deploy and `pull-check` jobs declare `environment: training-dev`;
     - the deploy `if:` includes `needs.detect.result == 'success'`;
     - every action is SHA-pinned.
4. **Live on dev**, after section 8:
   - Publish and merge a weather app (S1, S2, S4). Merge the temperature change (S3). Three quick merges (S8). Log search (S7).
   - **Secret exposure:**
     - A branch-push workflow and a `pull_request` workflow, each declaring `environment: training-dev` and printing only the length of `secrets.OPENWEATHER_API_KEY`, are both rejected before start with the environment protection message.
     - A branch workflow without the environment sees length 0, which proves the repo-level secret is gone.
     - A branch workflow without the environment that tries the role gets `Not authorized to perform sts:AssumeRoleWithWebIdentity`.
   - **Spoofed check:** posting a commit status named `check` with the API does not unblock a PR.
   - **Scope:** PRs that edit `.github/`, edit CODEOWNERS, touch a second folder, or come from an author other than OWNER for a new folder all fail `check`.
   - **OIDC claims, once:** a temporary admin workflow on `main` with `environment: training-dev` and `id-token: write` decodes and prints only the token's claims (never the token). Confirm the `sub` format, then delete the workflow.

## 11. Open items and accepted risks

Open items:

| # | Item | Who | Why |
|---|---|---|---|
| O1 | Instructor team name (placeholder `@fubotv/ops-training-instructors`; must be visible) | user / org admin | CODEOWNERS and code-owner review |
| O2 | ghcr service account and token: lifetime, SSO authorization, package visibility policy, who rotates it, expiry reminder | user | cluster pull (7.8) |
| O3 | Create the AWS role, subject template, access entry and RBAC | AWS/platform admin | deploy access (7.4) |
| O4 | Operator pod template facts: `serviceAccountName`, `imagePullSecrets`, container order, whether `spec.image` is copied verbatim including `:tag@sha256:` | platform team | pull path and digest checks; if the image is not copied verbatim, drop the tag and use `name@sha256:` |
| O5 | Is the training-apps load balancer internal? (assumed yes) | platform team | if it is public, an HTTP health check could be added later |
| O6 | Are Windows learners in scope? | user | the git steps assume a Unix shell (`unzip`, `~/Downloads`) |

Accepted risks:
- **A1.** Learners can read and change Secrets and ServiceAccounts in `training` (measured), so they can read the OpenWeather key and the pull token, and could detach `ghcr-pull`. Mitigations:
  - the OpenWeather key is a free key, to be rotated after the course;
  - the pull token is `read:packages` only, on a dedicated account;
  - follow-up: narrow learner RBAC when the laptop path is retired.
- **A2.** The deploy role can get and patch any Secret in `training` by name, because RBAC cannot limit `create` by name. Its reach is limited to the reviewed deploy workflow on `main`.
- **A3.** Instructors approve every learner PR, which can be a bottleneck in class.
- **A4.** Two runs can share a `run6` prefix: 24 bits. The owner and author rules stop a second learner from taking over the folder; they would publish from a new run instead.
- **A5.** If the newest commit's build fails, the older deploy has already been skipped. The app stays on its previous version until the next good merge or a manual run.

## 12. What is left to the builder

- The commit SHAs of the latest releases of `actions/checkout`, `actions/setup-python`, `actions/upload-artifact`, `actions/download-artifact` and `aws-actions/configure-aws-credentials`.
- The PyYAML 6.0.2 hashes in `requirements.txt`.
- Inline CSS matching `deploy.html`.
- The parent repo's README (at most 40 lines: the layout, the PR flow, the known behaviours in 7.3, "never put keys in files").
- Internal structure of the scripts, within the contracts in 7.5 and 7.6.

## 13. Review findings and how they were addressed

| Finding | Resolution |
|---|---|
| B2: learner bytes reach the cluster | `manifest` builds the JSON from constants plus validated values. `app.yaml` is never applied. Unsafe YAML features and wrong types are rejected, the size cap comes before parsing, and the kubectl parity test is added. |
| S1: the check can be spoofed or self-modified | The required check `check` is pinned to the GitHub Actions app. The script and requirements are read from the base commit. The workflow name is unique. |
| S2/S3: PR scope | Only one `apps/<app>/` folder per PR, using `-z --no-renames`. Learner PRs never touch `.github/` or CODEOWNERS. |
| S5: role trust | A new `ops-training-deploy` role, trusting the environment plus `job_workflow_ref` through a customised subject. The event pass/fail list is spelled out. Forbidden triggers are pinned. Minimal RBAC, with no `pods/log`. |
| Health check vs internal load balancer | Rollout status plus a ready pod whose `imageID` has the digest (any container). No HTTP call from the runner. S2 is measured from a laptop. |
| S7: ghcr pull failure modes | Section 7.8 lists the failure modes, the verification commands, and the daily `pull-check`. |
| S8: owner change at push time | The build job runs `validate --base-ref "$BEFORE"` on push events. |
| S9: wording and live-test text | Anti-goals now match the OWNER design. The live test describes environment rejection versus AWS refusal correctly. |
| Measured RBAC exposure | Recorded as accepted risk A1, and Goal 4 is restated. |
| Minor items | Folded in: 409 for a missing `_status.json`; `-z --no-renames`; `field` without base-ref; port and health checks at publish; 0755 modes; buildx metadata digest; `detect.result` in `if:`; hashed PyYAML; key captured on line one; the `[skip ci]`, artifact-retention, three-merge and re-dispatch notes. |

## 14. Claude's calls

1. The image is `ghcr.io/fubotv/ops_training_repo/<app>:<sha>`, deployed pinned by digest: image names must be lowercase, and a digest cannot be overwritten.
2. The workflow builds the Application from constants plus validated values: learners can edit `app.yaml`, so its bytes are never trusted.
3. A strict YAML event scan and exact-type comparison: what the learner reads must mean exactly what deploys.
4. One app folder per PR, no `.github/` changes by learners, renames counted as two apps: this keeps ownership checks meaningful.
5. A new folder requires PR author = OWNER. An existing folder requires author = existing OWNER, otherwise an instructor merges via bypass. OWNER never changes in a PR. Logins are compared case-insensitively and stored lowercased.
6. Email domains `fubo.tv` and `fubotv.net`, lowercased, capped at 100 characters, validated on the server, then discarded: the repo's addresses use `fubo.tv` and hosts use `fubotv.net`.
7. Names are always `app-<run6>`, overriding today's `<spec_slug>-<run6>`, per the user's instruction to use the generated name.
8. A per-app concurrency group plus a newest-commit guard: concurrency serializes runs but does not order them.
9. The Secret is written through stdin with server-side apply: no value in argv, and no last-applied copy.
10. Health is ready pods plus the digest, with no runner HTTP call: the load balancer is assumed internal.
11. A daily `pull-check` job: pull failures otherwise show up only when a pod restarts.
12. The old path is folded into a collapsed section rather than removed: it stays working until the new path is verified.
13. The parent-repo files are staged and tested in this repo under `ops-training-repo/`: they are versioned and tested next to the course app.
14. Shell steps are tested against a mock `kubectl`, and parity against kind with a stub CRD: the real CRD and operator are not available locally.
15. 409 for a missing `_status.json`. `field` runs without base-ref. Publish rejects a junk health path or an out-of-range port. Executable files keep 0755. The digest comes from buildx metadata. PyYAML is hash-pinned.
