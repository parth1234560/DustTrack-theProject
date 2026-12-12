# Live deployment report: DustTrack on Amazon EKS (redeployment from zero)

**Status: LIVE.** Deployed on **2026-12-11** between 17:33 and 18:25 UTC (23:03-23:55 IST), following
[LIVE_DEPLOYMENT_PLAN.md](LIVE_DEPLOYMENT_PLAN.md). The environment is kept running until cleanup is requested (`scripts/eks/down.sh`).

> **Two sets of evidence exist.** The *first build* (2026-12-11 morning, destroyed afterwards) is in files named `*-first-build-*`.
> Everything in this report was produced on the **redeployed** cluster and is in files named `*-redeploy-*` or in
> [evidence/14-live-redeployment/](evidence/14-live-redeployment/).

## 1. What is running

| Item | Value |
| --- | --- |
| Region | ap-south-1 (Mumbai), AZs ap-south-1a and ap-south-1b |
| Cluster | `dusttrack-dev`, Kubernetes **1.36** (`v1.36.7-eks`), status ACTIVE, secrets envelope-encrypted with KMS, control-plane logs api/audit/authenticator |
| Node group | `general`: **2 × m7i-flex.large** (AL2023, on-demand), min 2 / desired 2 / max 3, one node per AZ, private IPs only, IMDSv2 required |
| Add-ons | vpc-cni, coredns, kube-proxy, eks-pod-identity-agent, metrics-server, aws-ebs-csi-driver, aws-efs-csi-driver, amazon-cloudwatch-observability |
| Platform (Helm) | AWS Load Balancer Controller 3.7.1 (2 replicas), External Secrets 2.15.0 |
| **Application URL** | **https://dusttrack-dev-alb-760186584.ap-south-1.elb.amazonaws.com** (self-signed certificate: the browser warns; accept it to continue. Traffic is TLS 1.2/1.3.) |
| ALB | `dusttrack-dev-alb`, internet-facing, 2 AZs, HTTP 80 → HTTPS 443, WAF web ACL `dusttrack-dev-alb` attached, 2/2 targets healthy |
| Terraform | 152 resources created (`Apply complete! Resources: 152 added, 0 changed, 0 destroyed`, 13 min); afterwards `terraform plan` → **No changes** |

### Images in ECR (immutable tags)

| Repository | Tags | Digest | Notes |
| --- | --- | --- | --- |
| `dusttrack-frontend` | **1.4.0**, 1.4.1 | `sha256:7dd14a7f…` | deployed; 1.4.1 is the same build under a second tag, used only to create a new revision for the rolling-update demo |
| `dusttrack-frontend` | 1.3.0, 1.3.1 | `sha256:2f0352ad…` | **known bad** (startup stall, see §6); kept for history |
| `dusttrack-backend` | 1.3.0, **1.4.0** | `sha256:2963e0ff…` | deployed |
| `dusttrack-ai` | 1.3.0, **1.4.0** | `sha256:c20fbde5…` | deployed |
| Ollama | `ollama/ollama:0.40.21` (Docker Hub, pinned) | - | model `qwen2.5vl:3b-q4_K_M` downloaded to a 20 Gi EBS volume by the init container |

### Workloads (namespace `dusttrack`)

| Deployment | Replicas | Service (ClusterIP) | Storage |
| --- | --- | --- | --- |
| frontend (React + Nginx) | 2 (HPA 2-6), PDB minAvailable 1 | `frontend:80` (only target of the Ingress) | - |
| backend (FastAPI) | 1 | `backend:8000` | `dusttrack-db` 5 Gi gp3 EBS (RWO, SQLite) + `dusttrack-uploads` EFS (RWX) |
| ai-service (FastAPI) | 2 (HPA 2-4), PDB minAvailable 1 | `ai-service:8001` | reads `dusttrack-uploads` |
| ollama | 1 | `ollama-inference:11434` | `ollama-models` 20 Gi gp3 EBS (RWO) |

All four Services are ClusterIP; only the frontend is reachable from the internet. Secrets: `ExternalSecret dusttrack-secrets` →
`SecretSynced, Ready=True` from Secrets Manager `dusttrack/dev/app`.

## 2. End-to-end functional test: 22/22 passed

`tests/e2e/eks_cognito_e2e.py` against the ALB at 18:04-18:08 UTC ([output](evidence/14-live-redeployment/2026-12-11-e2e-cognito-upload-ai.txt)):

| Check | Result |
| --- | --- |
| Frontend through ALB (`/healthz`, `/`), Nginx → backend (`/api/health`: database ok, ai_service ok) | 200, 200, 200 |
| Cognito sign-in `inspector1` and `supervisor1` | 200; tokens are Cognito **RS256 ID tokens**, groups `inspector` / `supervisor`; `/api/auth/me` accepts them |
| Wrong password / no token / tampered token | **401** / **401** / **401** |
| Supervisor uploads (wrong role) / inspector reviews (wrong role) | **403** / **403** |
| Upload photo (83,880 bytes) → stored on EFS → read back | 201, 200, 200 (same size) |
| AI assessment by Ollama on EKS | **COMPLETED in 195 s**, severity HIGH, provider `ollama`, model `qwen2.5vl:3b-q4_K_M` |
| Deterministic priority | **score 75, category HIGH**, basis `ai_assessment` |
| Supervisor sees and reviews the inspection | 200, review stored, effective severity HIGH |

AI latency from the logs (CloudWatch Logs Insights): 2 assessments, average 185 s. This is CPU inference on Free Tier instance types (no GPU).

## 3. Reliability demonstrations (recorded with `scripts/eks/evidence.sh`)

A probe requested `https://<ALB>/healthz` every 0.5 s during each change.

| Scenario | Result | Evidence |
| --- | --- | --- |
| Probes (startup/readiness/liveness on all 4 Deployments; ALB readiness gate on frontend pods) | all pods Ready, gates True; `/healthz` and `/api/health` 200 | [04-kubernetes](evidence/04-kubernetes/2026-12-11-redeploy-probes.txt) |
| ALB target health | 2/2 frontend pod IPs `healthy` (one per AZ); listeners 80 and 443 (`ELBSecurityPolicy-TLS13-1-2-2021-06`); WAF attached | [02-aws-infrastructure](evidence/02-aws-infrastructure/2026-12-11-redeploy-alb-target-health.txt) |
| Rolling update frontend 1.4.0 → 1.4.1 | completed in ~23 s; **18/18 requests HTTP 200** | [09-rolling-update](evidence/09-rolling-update/2026-12-11-redeploy-rolling-update-rollback.txt) |
| Rollback (`kubectl rollout undo`) | image back to 1.4.0; **42/42 requests HTTP 200** | same file |
| Failed deployment (tag `0.0.0-does-not-exist`) | new pod `ImagePullBackOff`, rollout stalled, both old pods stayed Ready (`maxUnavailable 0`); `rollout undo` recovered. **66/68 requests HTTP 200**, 2 without a response (see below) | [10-rollback](evidence/10-rollback/2026-12-11-redeploy-failed-deploy-rollback.txt) |
| Self-healing (delete a frontend pod) | ReplicaSet created a replacement; **17/17 requests HTTP 200** | [11-self-healing](evidence/11-self-healing/2026-12-11-redeploy-self-healing.txt) |
| Container crash (kill PID 1 in ai-service) | kubelet restarted it in the same pod: restart count 0 → 1, Ready again | [11-self-healing](evidence/11-self-healing/2026-12-11-redeploy-crash-restart.txt) |
| HPA scale-out / scale-in (3 busybox load generators) | CPU 2 % → 105 % of request; **2 → 3 → 4 → 5 replicas in ~55 s**; after the load stopped, **5 → 4 → 3 → 2** in ~4 min (120 s stabilisation window) | [08-hpa](evidence/08-hpa/2026-12-11-redeploy-hpa-scaling.txt) |

**The 2 failed probe requests in the failed-deployment run** (18:10:20 and 18:10:30, status `000` = no HTTP response within 5 s):
the old pods were Ready throughout, and for that minute the ALB recorded **no** ELB 5xx, target 5xx, target connection errors or
rejected connections. The requests most likely did not reach the ALB (client-side network), but this is not proven, so the result is
reported as 66/68 rather than as zero downtime.

## 4. Monitoring verification

| Component | Status | How verified |
| --- | --- | --- |
| Container Insights metrics | **verified** | node CPU/memory, node count, pod CPU, running containers return data ([07-monitoring](evidence/07-monitoring/2026-12-11-redeploy-monitoring-check.txt)) |
| Dashboard `dusttrack-dev` (10 widgets) | **verified** | every metric widget returns data; ALB widgets fixed during the deployment (see §6); AI-latency Logs Insights widget returns the 2 assessments |
| App warnings/errors widget | query runs, **no data** | no WARNING/ERROR log lines occurred in the window; needs a real error to show data |
| 8 alarms → SNS | **verified after a fix** | restart alarm went OK → ALARM → OK at the crash test; notification path tested with `set-alarm-state`: SNS published 2, delivered 2, failed 0 |
| SNS e-mail subscription | **confirmed** | subscription has an ARN (no longer `PendingConfirmation`) |
| Control-plane, VPC flow, WAF logs | configured | log groups exist (Terraform); contents not inspected |
| AWS Budget | configured | `dusttrack-dev-monthly`; alerts cannot be tested without spending |

## 5. Security verification

| Control | Status | Evidence |
| --- | --- | --- |
| Cognito authentication, JWT validation, role-based authorization | **verified** | §2 |
| NetworkPolicies (default deny) | **verified**: 3 allowed paths connect, 5 denied paths blocked (frontend↛Ollama/AI, backend↛Ollama, AI↛backend, AI↛internet) | [networkpolicy test](evidence/06-security/2026-12-11-redeploy-networkpolicy-test.txt) |
| KMS: EKS secrets, Secrets Manager, EFS, CloudTrail; key rotation | **verified** (read back from AWS) | [aws-security-checks](evidence/06-security/2026-12-11-aws-security-checks.txt) |
| EBS encryption (node volumes; gp3 StorageClass `encrypted: "true"`) | **verified** | same file |
| Nodes private, IMDSv2 required | **verified** | same file |
| GitHub OIDC role: trust limited to the repository, 2 branches and environment `eks-dev`; ECR push + `eks:DescribeCluster` only | **verified**: pipeline run 48939842573 built, pushed and deployed to this cluster on 2026-12-12 (after the trust fix, problem 8) | same file |
| IRSA roles (LB controller, External Secrets, EBS/EFS CSI, CloudWatch) | **verified** (controllers working; ExternalSecret synced) | §1 |
| WAF (4 rules) on the ALB | **verified** (association and rules); blocking not load-tested | [alb-target-health](evidence/02-aws-infrastructure/2026-12-11-redeploy-alb-target-health.txt), aws-security-checks |
| TLS 1.2/1.3 at the ALB, HTTP → HTTPS | **verified** (listener policy); self-signed certificate | §1 |
| Trivy (image gate) | **verified**: 0 fixable HIGH/CRITICAL in all 3 deployed images, after fixes in §6 | [trivy](evidence/06-security/2026-12-11-trivy-images-1.3.0.txt) |
| ECR scan on push | **verified**: frontend 0 findings; backend and AI 5 HIGH each in Debian `util-linux` and `perl` with **no fixed version available yet** (accepted, re-scan on rebuild) | [ecr-scan](evidence/06-security/2026-12-11-redeploy-ecr-scan-on-push.txt) |
| Checkov | Terraform **130 passed, 0 failed**; Kubernetes 355 passed, 11 failed = the documented accepted findings | [checkov](evidence/06-security/2026-12-11-redeploy-checkov.txt) |

## 6. Problems found during the deployment and how they were fixed

| # | Problem | Root cause | Fix | Verified |
| --- | --- | --- | --- | --- |
| 1 | Trivy gate failed on the frontend image (1 CRITICAL, 70 HIGH); backend/AI had 14 fixable HIGH | outdated packages in the base images; pip (with vendored urllib3/msgpack) left in the runtime images | `apk upgrade` / `apt-get upgrade` in the runtime stages; pip removed from runtime images | 0 fixable HIGH/CRITICAL; full local test suite passed |
| 2 | First deploy (1.3.0): one frontend pod in CrashLoopBackOff, `deploy.sh` exit 1 | after `apk upgrade`, the Nginx image's IPv6 helper runs `apk manifest`, which tried the package mirror; the default-deny egress NetworkPolicy dropped the connection, startup stalled for 120 s and the liveness probe killed the container | removed the unneeded helper script; released as **1.4.0** | deploy exit 0, all pods Ready |
| 3 | Dashboard ALB widgets empty | `SEARCH` term was quoted, so it required the whole dimension value to equal the ALB name | unquoted name; `terraform apply` 0 added / 1 changed / 0 destroyed | all ALB widgets return data |
| 4 | **Alarm e-mails never delivered** (also on the first build) | SNS topic encrypted with the AWS-managed `alias/aws/sns` key, which CloudWatch alarms cannot use: *"CloudWatch Alarms does not have authorization to access the SNS topic encryption key"* | topic uses the customer-managed key; key policy grants `cloudwatch.amazonaws.com` (same account) Decrypt/GenerateDataKey; apply 0 / 2 / 0 | SNS delivered 2, failed 0 |
| 5 | Evidence files of the first build were overwritten by the redeploy run (same date in the file name) | file name had only the date | originals restored from git (byte-identical) as `*-first-build-*`; scripts now put the time in the file name | git shows pure renames |
| 6 | The CI/CD deploy job would have been rejected by Kubernetes | the CI group `dusttrack-deployers` has `edit` in the namespace, which may not modify ResourceQuota/LimitRange, but both were in `k8s/guardrails.yaml` (`kubectl auth can-i` → *no*) | moved both into Terraform (`modules/platform`) and adopted the live objects with an `import` block: plan *2 to import, 0 to add, 0 to change, 0 to destroy*; validator now checks that every manifest kind is CI-applicable | `terraform plan` = no changes; `kubectl apply --dry-run=server` of all 34 objects as the CI group accepted |
| 7 | Build and deploy jobs skipped on GitHub | variables set on the `eks-dev` environment only; a job's `if:` is evaluated before its environment is loaded | set them as repository variables | the build jobs then ran (and hit problem 8) |
| 8 | Build jobs failed: `AssumeRoleWithWebIdentity` denied | GitHub now puts owner and repository ids in the OIDC subject (`repo:owner@id/repo@id:...`, read from CloudTrail); the role trusted only `repo:owner/repo:...` | Terraform: trust only the id-pinned subjects (1 changed, 0 added, 0 destroyed; role not replaced) | re-run fully green, images `sha-33e87f2` live, E2E 23/23 |

## 7. Steps that remain manual

1. **GitHub repository variables** (Settings → Secrets and variables → Actions → Variables), needed before the CI/CD deploy job can run:

   | Variable | Value |
   | --- | --- |
   | `AWS_DEPLOY_ROLE_ARN` | `arn:aws:iam::862994312911:role/dusttrack-dev-github-actions` |
   | `EKS_CLUSTER_NAME` | `dusttrack-dev` |
   | `ACM_CERTIFICATE_ARN` | `arn:aws:acm:ap-south-1:862994312911:certificate/fe23fd44-056e-4525-97fc-297731c67df1` |
   | `WAF_ACL_ARN` | `arn:aws:wafv2:ap-south-1:862994312911:regional/webacl/dusttrack-dev-alb/f4561e4f-20cc-4238-ade6-16a5bbe60f3b` |
   | `EKS_DEPLOY_ENABLED` | `true` |

   as **repository** variables (not only on the environment), plus the environment `eks-dev` (optionally with a required reviewer). The ACM and WAF ARNs change on every rebuild.
2. **Browser screenshots** of the application and the CloudWatch dashboard (taken by a person).

## 8. Cost

Estimate (not a bill): **≈ USD 0.48/hour ≈ USD 11.5/day** while running ([COST_ESTIMATE.md](COST_ESTIMATE.md)). Running since 17:33 UTC on
2026-12-11. The AWS Budget e-mails at 50/80/100 %. Charges stop only after `scripts/eks/down.sh`.

## 9. Reproducing this deployment

```bash
cp infra/eks/terraform.tfvars.example infra/eks/terraform.tfvars   # region, alarm e-mail, optional demo passwords
scripts/eks/up.sh                                  # terraform init/plan/apply + kubeconfig            (~15 min)
IMAGE_TAG=1.4.0 scripts/eks/push-images.sh         # build + push frontend, backend, ai                (~5 min)
IMAGE_TAG=1.4.0 scripts/eks/deploy.sh              # apply manifests, wait for rollouts, print the URL (~10 min)
DUSTTRACK_INSPECTOR_PASSWORD=... DUSTTRACK_SUPERVISOR_PASSWORD=... \
  python tests/e2e/eks_cognito_e2e.py https://<alb-hostname> <photo.jpg>
ROLLOUT_TO_TAG=<second tag in ECR> scripts/eks/evidence.sh all
scripts/eks/ese-demo.sh                            # read-only snapshot for the examiner
scripts/eks/down.sh                                # destroy everything + leftover check
```

## 10. Outstanding limitations

* AI inference takes about 3 minutes per photo on CPU (2 vCPU nodes, no GPU allowed on this account).
* Backend is a single replica (SQLite on a RWO EBS volume); Ollama is a single replica.
* Self-signed certificate (no domain), so browsers show a warning.
* Backend/AI images carry 5 HIGH Debian findings with no fix available yet (util-linux, perl).
* The CI/CD pipeline has deployed to this cluster (run 48939842573, 2026-12-12); its automatic-rollback path has not been exercised in CI (verified by hand only).
* The model gives a visual assessment only; it does not measure PM2.5/PM10.
