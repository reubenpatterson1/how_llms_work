# Request: let the course EC2 instance push images to ECR and deploy to `training`

Date: 2026-11-30, updated 2026-12-02. Requester: rpatterson@fubo.tv.

## What this is

The LLM course site now runs on EC2 instance `i-0ce74e74a6d36f20b` (account 650127479436, subnet `subnet-096ab2aacd7d6af6c`, VPC `vpc-046a0b673ec620363`, role `SSMInstanceProfile`) behind the `applications-internal` ALB. Its "architect" app builds a learner's app and then deploys it: it pushes the image to ECR repo `architect-builds/app`, then creates a Secret and an `Application` resource (`app.smo.tools.fubotv.net/v1alpha1`) in namespace `training` on cluster `vat-development-blue`; the platform operator then creates the Deployment, Service and Ingress (hostnames `<app>-training.tools.fubotv.net`, ACM certificate required in `spec.ingress.tls.certificateArn`). The deploy step currently hangs at the ECR step.

## What we found (read-only checks, 2026-11-30)

1. **ECR is unreachable from the instance.** `api.ecr.us-east-1.amazonaws.com` and `650127479436.dkr.ecr.us-east-1.amazonaws.com` resolve to the VPC interface endpoints (`vpce-0aa8501bcb345b95a`, `vpce-066b59820e5c4482e`, private IPs 192.168.18.160 and 192.168.13.232), then TCP 443 times out. Those endpoints use security group `sg-01a34a300073b4870` ("eks-smo-staging-endpoints"), whose only inbound rule is TCP 443 from five named security groups. The instance's groups (`sg-033520ad495e01e9b`, `sg-090ec5034333c7ff5`, `sg-073a4c9b87cb10716`) are not in that list. STS and S3 work.
2. **The EKS API is unreachable from the instance** (`C923C2AD2854C0B38BD3C4D59380A8D9.gr7.us-east-1.eks.amazonaws.com` resolves to 192.168.19.72, TCP 443 times out). Not yet diagnosed to a specific rule.
3. **`kubectl` is not installed** on the instance.
4. The role `SSMInstanceProfile` has no known ECR write permission and no EKS access entry (not checked beyond the above).

## Requested changes (smallest set)

A. Add an inbound rule, TCP 443, on `sg-01a34a300073b4870` from `sg-033520ad495e01e9b` (or whichever instance group you prefer). This covers both ECR endpoints if they share that group; the EKS endpoint may need the equivalent rule on the cluster security group.
B. Allow the instance's role to push to ECR repo `architect-builds/app` only (`ecr:GetAuthorizationToken`, `ecr:DescribeRepositories`, `ecr:CreateRepository` scoped to `architect-builds/*`, and the layer-upload and put-image actions on `architect-builds/app`).
C. Give the instance's role an EKS access entry limited to namespace `training`: create, get and patch `Application` resources and Secrets there (the operator creates the Deployments, Services and Ingresses), and install `kubectl` on the instance.

## Interim path (in place since 2026-12-02)

The course app now offers a "Download laptop deploy kit" link after each successful build. The learner's own machine builds the image, pushes to ECR and applies the Application using their own `fubo-tools` SSO role (VPN on). The OpenWeather key is typed locally and stored as a Secret named `<app>-<variable>`; it never passes through the course server. This was proven end to end on 2026-12-01 (`app-ec2bd7`). Learners need ECR push rights on `architect-builds/app` and create/patch rights on Secrets and Applications in `training`; please confirm their role has these. The requests above remove the laptop step.

## Alternative

If putting a course box on the cluster network is not acceptable, say so and we will keep the build on the instance and run the deploy step from a developer machine or a CI role instead. See `2026-11-30-training-deploy-role-request.md` for the narrower CI-role design.

## Risks to weigh

`training` is a shared namespace; anything with write access there can overwrite another learner's app or read its Secret by name. The instance also runs unrelated workloads (it is a clone of a general-purpose box), so scoping the role matters more than the network rule.
