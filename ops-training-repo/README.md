# Ops_Training_Repo
Learners publish training apps here by pull request; merging to main deploys the app.
Instructors own everything outside their own app folder.

## Layout
- `apps/app-xxxxxx/` holds OWNER, app.yaml, Dockerfile and the source for one app.
- `.github/` (workflows, scripts, CODEOWNERS) is instructor-owned.

## Changing an app
Branch, edit only your own `apps/<app>/`, and open a PR from the GitHub account named in OWNER.
The required status check `check` must pass, an instructor approves, then squash-merge.
The deploy runs on merge. "Run workflow" on main redeploys one app.

## Never put keys in files
The key comes from the `training-dev` environment secret. The check rejects `.env` files and long hex strings.

## Known behaviours
- `[skip ci]` in a squash commit message silently skips the deploy.
- GitHub keeps only one pending run per group: with three quick merges the middle one is cancelled and the newest deploys.
- Scheduled workflows are disabled after 60 days without activity.
- Re-running a run after a day fails because the image artifact has expired; use Run workflow on main.
- Deleting a folder does not remove its Application.

## Admin setup
1. Create the instructor team, commit CODEOWNERS, then turn on code-owner review in `protect-main`.
2. Commit these files to the parent repo through a bypass PR.
3. After the first check run, add the required status check `check`, pinned to the GitHub Actions app.
4. Customise the OIDC subject template, create the role `ops-training-deploy`, the access entry and RBAC, and set `TRAINING_DEPLOY_ROLE_ARN` in `training-dev`.
5. Create the ghcr service account and `read:packages` token, create the `ghcr-pull` Secret, attach it to the `default` ServiceAccount, and run the checks.
