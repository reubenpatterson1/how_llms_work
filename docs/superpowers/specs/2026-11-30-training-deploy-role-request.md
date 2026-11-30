# Request: dedicated GitHub Actions deploy role for the LLM course training apps

**Account / region:** 650127479436 / us-east-1. **Cluster:** `vat-development-blue` (kube context `vat-dev`), namespace `training`.
**What we need back:** one role ARN (see section 7).

## Context

Learners in an internal LLM course each create a repo `fubotv/llm-wx-<github-login>` (lowercase) from a starter kit. A PR into `staging` runs tests only. A merge to `staging` runs a deploy job that:

1. assumes an AWS role via GitHub OIDC and runs `aws eks update-kubeconfig`;
2. builds an image and pushes it to `650127479436.dkr.ecr.us-east-1.amazonaws.com/architect-builds/app` with tag `<app-name>-<short-sha>`;
3. creates/updates the Secret `<app-name>-openweather` in `training` from a repo secret (`kubectl apply`);
4. applies an `Application` custom resource (`applications.app.smo.tools.fubotv.net`) in `training`; the existing operator turns it into a Deployment/Service/Ingress at `<app-name>-training.tools.fubotv.net`;
5. gets/watches the resulting Deployment to wait for the operator and assert the deployed image tag.

## 1. Why a dedicated role

The existing shared role `arn:aws:iam::650127479436:role/Github-Actions-OIDC-Policy` does not fit:
- Its trust policy is an allowlist of 27 `sub` patterns (`repo:fubotv/smo-*`, `vat-*`, `skynet-*`, `smo-ai-*`, plus named repos). It is not org-wide, so `llm-wx-*` repos cannot assume it.
- It is far broader than this use needs (`github-actions-deploy-policy`, `AWSCodeArtifactAdminAccess`, ECR push, `LambdaInvokePolicy`, `SecretsManager-EnsureEnvSecret`). Adding learner repos to it would hand a training audience production-grade permissions. We do not want the course added to it.

A small role scoped to one ECR repo, one cluster and one namespace keeps the blast radius to the training namespace.

## 2. Trust policy

Prerequisite: the GitHub OIDC provider `token.actions.githubusercontent.com` already exists in the account (the shared role uses it). No new provider is needed.

Suggested role name: `llm-course-training-deploy`.

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": { "Federated": "arn:aws:iam::650127479436:oidc-provider/token.actions.githubusercontent.com" },
    "Action": "sts:AssumeRoleWithWebIdentity",
    "Condition": {
      "StringEquals": { "token.actions.githubusercontent.com:aud": "sts.amazonaws.com" },
      "StringLike":   { "token.actions.githubusercontent.com:sub": "repo:fubotv/llm-wx-*:ref:refs/heads/staging" }
    }
  }]
}
```

- **Why `:ref:refs/heads/staging` and not `:*`:** `repo:fubotv/llm-wx-*:*` would also match `...:pull_request` (PR runs, including PRs from branches that have not been reviewed) and pushes to any other branch. Only a push/merge to `staging` should ever deploy; PR runs need no AWS access at all. Narrowing the `sub` enforces that in IAM rather than relying on the workflow file, which the learner controls.
- **Residual trust risk:** any org member who can create a repo named `llm-wx-*` and push to its `staging` branch can assume this role. Recommended mitigation, in order of preference: (a) restrict repo creation with the `llm-wx-` prefix (org ruleset / repo-creation policy limited to course participants), or (b) accept the risk for the duration of the class, given the permissions below are confined to one ECR repo and one shared training namespace. Please tell us which you choose.

## 3. Permissions policy (the only policy attached)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Sid": "EcrAuth", "Effect": "Allow", "Action": "ecr:GetAuthorizationToken", "Resource": "*" },
    { "Sid": "EcrPushArchitectBuildsApp", "Effect": "Allow",
      "Action": [
        "ecr:BatchCheckLayerAvailability", "ecr:InitiateLayerUpload", "ecr:UploadLayerPart",
        "ecr:CompleteLayerUpload", "ecr:PutImage", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"
      ],
      "Resource": "arn:aws:ecr:us-east-1:650127479436:repository/architect-builds/app" },
    { "Sid": "EksKubeconfig", "Effect": "Allow", "Action": "eks:DescribeCluster",
      "Resource": "arn:aws:eks:us-east-1:650127479436:cluster/vat-development-blue" }
  ]
}
```

`ecr:GetAuthorizationToken` does not support resource-level scoping, hence `*`. Nothing else is granted.

## 4. EKS side

The cluster endpoint is public and auth mode is `API_AND_CONFIG_MAP`, so an access entry works (no `aws-auth` edit needed).

- **Access entry:** principal = the new role ARN, type `STANDARD`, Kubernetes groups = `["llm-course-training-deployers"]`. **No EKS access policy association.** The stock `AmazonEKSEditPolicy` / `edit` ClusterRole does not include the `applications.app.smo.tools.fubotv.net` CRD, so it would be both insufficient (Application apply fails) and broader than needed. Use the custom Role below instead.
- **RBAC (namespace `training` only):**

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata: { name: llm-course-training-deployer, namespace: training }
rules:
  - apiGroups: ["app.smo.tools.fubotv.net"]
    resources: ["applications"]
    verbs: ["get", "list", "watch", "create", "update", "patch"]
  - apiGroups: ["apps"]
    resources: ["deployments"]
    verbs: ["get", "list", "watch"]
  - apiGroups: [""]
    resources: ["pods", "pods/log"]
    verbs: ["get", "list", "watch"]
  - apiGroups: [""]
    resources: ["secrets"]
    verbs: ["get", "create", "update", "patch"]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata: { name: llm-course-training-deployer, namespace: training }
roleRef: { apiGroup: rbac.authorization.k8s.io, kind: Role, name: llm-course-training-deployer }
subjects:
  - { apiGroup: rbac.authorization.k8s.io, kind: Group, name: llm-course-training-deployers }
```

Secrets: `kubectl apply` of `<app-name>-openweather` needs get/create/patch. RBAC cannot restrict `create` by `resourceNames`, and the names are per-learner, so this is namespace-wide; `list`/`watch` are deliberately omitted so secrets cannot be enumerated.

**Explicitly NOT granted:** no cluster-scoped access (no ClusterRole/ClusterRoleBinding), no namespace other than `training`, no `delete` on any resource, no Deployments/Services/Ingresses writes (the operator owns those), no IAM, no ECR repository other than `architect-builds/app`, no other EKS API calls beyond `DescribeCluster`.

## 5. Known residual risks (accepted by the course owner)

- **Shared namespace:** `training` is shared by all learners, so one learner's workflow can overwrite another learner's `Application` or `<app-name>-openweather` Secret (and read a Secret by name). Impact is limited to training apps and their OpenWeather free-tier keys.
- **Learner-controlled workflow:** learners can edit their own workflow file, so anything the role permits on a `staging` push is reachable by them; the controls that matter are the IAM and RBAC scopes above, not the workflow.
- **Shared ECR repo:** any learner can push any tag to `architect-builds/app`, including overwriting another learner's tag (unless tag immutability is on).

## 6. Acceptance tests

Use a throwaway repo `fubotv/llm-wx-platform-test` with a workflow that runs `aws-actions/configure-aws-credentials` (role-to-assume = new ARN, `permissions: id-token: write`) followed by the step under test.

| # | Test | Expected result |
|---|------|-----------------|
| 1 | Push to `staging`; `aws sts get-caller-identity` | Succeeds; ARN is `assumed-role/<new role>/...` |
| 2 | Open a PR into `staging`; same step on the `pull_request` run | Fails: `Not authorized to perform sts:AssumeRoleWithWebIdentity` |
| 3 | Push to a branch `feature-x`; same step | Fails as in #2 |
| 4 | From #1: `docker push` a tiny image to `architect-builds/app:platform-test-1` | Succeeds |
| 5 | From #1: push the same image to any other ECR repo in the account | `AccessDenied` (`ecr:InitiateLayerUpload` / `PutImage`) |
| 6 | From #1: `aws eks update-kubeconfig --name vat-development-blue --region us-east-1` | Succeeds |
| 7 | From #1: `kubectl apply -n training -f` a minimal `Application` named `platform-test` | Created; operator produces Deployment `platform-test` in `training`; `kubectl get deploy platform-test -n training` succeeds |
| 8 | From #1: `kubectl get pods -n default` (and any other namespace) | `Forbidden` |
| 9 | From #1: `kubectl delete deployment <any> -n <any namespace other than training>` | `Forbidden` |
| 10 | From #1: `kubectl get secrets -n training` (list) | `Forbidden` |

Clean up afterwards (as an admin): delete the `platform-test` Application, the test ECR tag, and the test repo.

## 7. What we need back

The role ARN, e.g. `arn:aws:iam::650127479436:role/llm-course-training-deploy`. We will set it as the GitHub variable `TRAINING_ROLE_ARN` (org-level variable visible to `llm-wx-*` repos, or per-repo). Please also confirm the repo-creation mitigation choice from section 2.
