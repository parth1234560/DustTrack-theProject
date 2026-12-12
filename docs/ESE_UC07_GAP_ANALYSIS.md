# UC07 ESE gap analysis

**Audit date:** 2026-12-11, branch `dusttrack-eks-deployment`. **Scope:** the whole repository against the UC07 brief and its 70-mark rubric.
**State of AWS at audit time:** the EKS stack had been destroyed (Terraform state: 0 resources). Everything marked "verified" below
was verified **live on 2026-12-11 on the previous build** (recorded in `docs/evidence/`) or **locally on this commit** (tests, linters,
scanners); items that need the cluster are re-verified in the live redeployment ([LIVE_DEPLOYMENT_REPORT.md](LIVE_DEPLOYMENT_REPORT.md)).

**Status legend:** ✅ IMPLEMENTED AND VERIFIED · 🟡 IMPLEMENTED BUT NOT VERIFIED · 🟠 PARTIALLY IMPLEMENTED · ❌ MISSING

**Checks run for this audit:** `sh scripts/run-tests.sh` (backend + AI unit tests, integration tests, frontend build, Compose and
manifest validation: 102 manifest checks passed); kubeconform; ShellCheck (`-S warning`, clean); actionlint (clean); Checkov on the
changed Terraform module (17 passed, 0 failed); `terraform fmt -check`, `terraform validate`; `terraform plan` (152 to add).

## Update after the live redeployment (2026-12-11, 17:33-18:25 UTC)

The tables below are the audit as written **before** the redeployment. Items they mark 🟡 or "added" were then checked on the live
cluster ([LIVE_DEPLOYMENT_REPORT.md](LIVE_DEPLOYMENT_REPORT.md)):

| Item | Result on the live cluster |
| --- | --- |
| End-to-end on EKS (B) | ✅ 22/22 checks: Cognito RS256 tokens, 401 × 3, 403 × 2, upload to EFS, AI COMPLETED, priority 75, supervisor review |
| Fixed ALB name, ALB target health (B) | ✅ `dusttrack-dev-alb`, 2/2 targets healthy, WAF attached, TLS 1.2/1.3 listener |
| Failed-deploy scenario (D, F) | ✅ recorded: stalled rollout, old pods Ready, `rollout undo` recovered (66/68 probe requests answered; the 2 others never reached the ALB per its metrics) |
| Rolling update / rollback / self-heal / crash / HPA (tasks 4-5, F) | ✅ 18/18, 42/42, 17/17, restart 0 → 1, HPA 2 → 5 → 2 |
| Dashboard ALB / AI-latency widgets (F) | ✅ after a fix (quoted SEARCH term matched nothing); app-error widget runs but had no errors to show |
| Alarms → SNS e-mail (F) | ❌ → ✅ **new finding:** notifications had never been delivered (SNS topic used the AWS-managed key, which CloudWatch cannot use). Fixed with the customer-managed key; delivery verified |
| Image scanning (E) | ✅ after fixes: Trivy 0 fixable HIGH/CRITICAL (base-image upgrades, pip removed from runtime images); ECR scan lists 5 unfixable Debian HIGH per Python image |
| NetworkPolicies (E) | ✅ 3 allowed paths connect, 5 denied paths blocked |
| Repeatable create (C) | ✅ 152 created in 13 min; `terraform plan` afterwards: no changes |
| CI/CD deploy job against the live cluster (D) | 🟡 **new finding fixed:** the CI role could not apply the ResourceQuota/LimitRange (now Terraform-owned; dry-run as the CI identity accepts every object). Test and scan jobs green on GitHub. **2026-12-12: ✅ full pipeline deploy green** (run 48939842573) after fixing the OIDC trust (GitHub id-pinned subjects) |

## Mandatory UC07 tasks

| # | Requirement | Implementation | Status |
| --- | --- | --- | --- |
| 1 | EKS + managed node group with Terraform | `infra/eks/modules/cluster` (terraform-aws-modules/eks, node group `general`) | ✅ (live 2026-12-11) |
| 2 | Images pushed to ECR | `infra/eks/modules/ecr`, `scripts/eks/push-images.sh`, CI `build` job | ✅ |
| 3 | Deployment, Service, Ingress manifests | `k8s/*.yaml` (Kustomize) | ✅ |
| 4 | HPA + readiness/liveness probes | `k8s/hpa.yaml`; startup/readiness/liveness in every Deployment | ✅ HPA 2 → 5 → 2 recorded |
| 5 | Rolling update and rollback with kubectl | `scripts/eks/evidence.sh rollout`, `scripts/eks/demo.sh` | ✅ 32/32 and 23/23 requests OK |

Mandatory services (EKS, ECR, EC2 node group, VPC, IAM, ELB, Container Insights): all provisioned by Terraform and used ✅.
Deliverables (manifests, setup script `scripts/eks/up.sh`, HPA evidence, rollout/rollback demo, README): present ✅.

## A. Problem understanding and architecture (8)

| Item | Existing | Where | Gap | Improvement | Priority | Verify by | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Problem statement, requirements | §1 of the submission | `docs/UC07_SUBMISSION.md` | none | none | - | review | ✅ |
| Diagram with AZs, subnets, data flow | Mermaid in submission + README | `docs/UC07_SUBMISSION.md §2`, `README.md` | README diagram had no AZs/subnets; no single diagram with every component (OIDC, SNS, Secrets Manager, CloudWatch) | full diagram with 2 AZs, public/private subnets, CIDRs and all services | High | renders on GitHub | ✅ added: [evidence/01-architecture](evidence/01-architecture/architecture.md) |
| Well-Architected mapping | 6 pillars | `docs/UC07_SUBMISSION.md §3` | none | repeated in the rubric map | Low | review | ✅ |
| HA / scaling justified | decisions table D1-D20 | `docs/DEVELOPMENT_DECISIONS.md` | none | none | - | review | ✅ |

## B. Correct implementation of AWS services (12)

| Item | Existing | Where | Gap | Improvement | Priority | Verify by | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| VPC, 2 AZs, public/private subnets, NAT | terraform-aws-modules/vpc | `modules/network` | single NAT (cost trade-off, documented) | none | - | plan + `ese-demo.sh` | ✅ |
| Nodes in private subnets, SGs | EKS module SGs + metrics-server 10251 rule; EFS SG allows NFS from node SG only | `modules/cluster`, `modules/storage` | none | none | - | plan | ✅ |
| ALB Ingress, HTTPS, WAF | LB controller (Helm), Ingress annotations | `modules/platform`, `k8s/ingress.yaml` | ALB name random (`k8s-…`), so CloudWatch could not show ALB metrics | fixed name `<cluster>-alb` | Medium | `evidence.sh targets` | 🟡 → re-verify live |
| ALB target health evidence | none recorded | - | ❌ no recorded target health | `evidence.sh targets` (AWS API target health + WAF association) | High | live run | ❌ → added |
| End-to-end app on EKS | Cognito login → upload → AI → review | live test 2026-12-11 | must be re-run on the rebuild | live E2E | Critical | live run | ✅ previous / 🟡 rebuild |
| EFS / EBS storage | EFS CSI (RWX uploads), EBS CSI gp3 (RWO) | `k8s/backend-pvc.yaml`, `k8s/ollama-pvc.yaml` | none | none | - | PVC Bound + upload works | ✅ previous |

## C. Infrastructure as Code and automation (10)

| Item | Existing | Where | Gap | Improvement | Priority | Verify by | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Terraform, 13 modules | network … governance | `infra/eks/` | none | none | - | `terraform validate` | ✅ |
| Parameterised | 24 root variables | `infra/eks/variables.tf` | only 1 validation (`az_count`) | validation on environment, region, CIDRs, K8s version, node sizes (cost guard-rail ≤ 6), disk, WAF limit, e-mail, budget | Medium | `terraform validate` | ✅ added |
| Remote state + locking | S3 backend, `encrypt = true`, `use_lockfile = true`; bucket versioning Enabled | `infra/eks/versions.tf` | none | none | - | `get-bucket-versioning` | ✅ |
| Repeatable create/destroy | `up.sh`, `down.sh` (deletes app first, then destroy, leftover check) | `scripts/eks/` | `down.sh` looked only for `k8s-*` ALB names | also matches the fixed name; evidence into `13-cleanup/` | Medium | destroyed 152 → planned 152 | ✅ |
| Environment parity | same images and manifests locally (Compose) and on EKS; `environment` variable | `docker-compose.yml`, `k8s/` | single environment only | documented | Low | - | 🟠 (one env by design) |

## D. CI/CD and deployment strategy (10)

| Item | Existing | Where | Gap | Improvement | Priority | Verify by | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Build → test → scan → push → deploy → smoke → auto-rollback | 4 jobs, OIDC, SHAs pinned, concurrency group, environment `eks-dev` | `.github/workflows/pipeline.yml` | no SBOM; no deployment summary | CycloneDX SBOM per image (Trivy, artifact 90 days); image digest + deployment report in the job summary | Medium | actionlint clean; next CI run | 🟡 (deploy job needs repo variables) |
| Artifact versioning | `sha-<7>` tags, ECR immutable | pipeline, `modules/ecr` | none | none | - | ECR | ✅ |
| Rolling strategy | maxSurge 1 / maxUnavailable 0, readiness gate, preStop, deregistration delay | `k8s/*-deployment.yaml`, `k8s/ingress.yaml` | none | none | - | 0 failed requests | ✅ |
| Rollback demonstrated | `rollout undo` recorded; pipeline undo on failure | evidence 09 | failed-deploy scenario not recorded | `evidence.sh failed-rollout` (bad tag → stalled rollout, service unaffected → undo) | High | live run | ❌ → added |
| Terraform / manifest validation workflows | `infra.yml` (fmt, validate, Checkov); manifests in `test` job | `.github/workflows/` | none | none | - | CI | ✅ |

## E. Security and DevSecOps (8)

| Item | Existing | Where | Gap | Priority | Status |
| --- | --- | --- | --- | --- | --- |
| Least-privilege IAM | CI role: ECR push to 3 repos + `eks:DescribeCluster`; K8s RBAC limited to the app namespace; IRSA per controller | `modules/cicd`, `modules/cluster`, `modules/platform` | Terraform runs as an admin IAM user (not root) | Low (documented) | ✅ |
| No root / hardcoded keys | OIDC + IRSA; secret scan in CI (Trivy) | pipeline `security` job | the old access-key CSV was deleted locally; **the key must still be deactivated in IAM** (user action) | High | 🟠 |
| Secrets Manager | External Secrets syncs `dusttrack/dev/app` | `modules/secrets`, `k8s/external-secrets.yaml` | none | - | ✅ |
| KMS + TLS | CMK (rotation on) for secrets/EFS/logs/CloudTrail; EKS envelope encryption; TLS 1.2/1.3 policy | `modules/kms`, `modules/cluster`, `k8s/ingress.yaml` | self-signed certificate (no domain) | Low (documented) | ✅ |
| Scanning | Trivy (secrets, deps, images: fail on fixable CRITICAL), Checkov (Terraform + rendered manifests), Dependabot | `.github/` | no SBOM | Medium | ✅ SBOM added |
| Network | default-deny ingress + egress NetworkPolicies; private nodes; WAF | `k8s/networkpolicies.yaml`, `modules/waf` | none | - | ✅ |
| Pod hardening | non-root, drop ALL, no privilege escalation, read-only root FS (except Nginx), PSA baseline enforced / restricted audited | `k8s/` | none | - | ✅ |
| Image signing (Cosign) | none | - | not added: it would need key management or keyless OIDC plus an admission controller to be meaningful; out of scope for a single-account demo | Low | ❌ (deliberate) |

## F. Monitoring, logging and reliability (7)

| Item | Existing | Where | Gap | Improvement | Priority | Status |
| --- | --- | --- | --- | --- | --- | --- |
| Logs and metrics | Container Insights add-on, control-plane logs, flow logs, WAF logs | `modules/cluster`, `modules/monitoring` | none | - | - | ✅ |
| Dashboard | nodes, pod CPU, running pods, restarts, alarms | `modules/monitoring` | no ALB traffic/errors/latency, no application latency or errors | ALB requests, 4xx/5xx, p95 latency, healthy targets (SEARCH on the fixed ALB name); AI inference latency and app warnings/errors (Logs Insights on the JSON logs) | High | 🟡 added, verify live |
| Alarms + SNS | 8 alarms → SNS e-mail | `modules/monitoring` | e-mail delivery depends on confirming the subscription | runbook step | Medium | ✅ configured, 🟡 delivery |
| Failure simulation | pod delete, crash, HPA | `scripts/eks/evidence.sh` | no failed-deployment scenario, no probe evidence | `failed-rollout`, `probes` | High | ❌ → added |
| Runbook | demo runbook only | `docs/UC07_SUBMISSION.md §5` | no operations runbook | [OPERATIONS_RUNBOOK.md](OPERATIONS_RUNBOOK.md) | Medium | ✅ added |

## G. Cost awareness and hygiene (3)

| Item | Existing | Gap | Improvement | Status |
| --- | --- | --- | --- | --- |
| Pricing estimate | table in submission §6 | no calculator assumptions, no idle-cost analysis | [COST_ESTIMATE.md](COST_ESTIMATE.md) with Price List API prices | ✅ added |
| Right-sizing, tags, budget, cleanup | `default_tags`, Budget, quotas, `down.sh` | none | - | ✅ |

## H. Documentation and version control (5)

| Item | Existing | Gap | Improvement | Status |
| --- | --- | --- | --- | --- |
| README | rewritten 2026-12-11 | link to the new docs | updated | ✅ |
| Commit history, branching | conventional commits on `dusttrack-eks-deployment`; `main` as release branch | PR into `main` not opened yet; branch protection is a GitHub setting | user action | 🟠 |
| Rubric mapping | §4 of the submission | no per-criterion "how to demonstrate / evidence location" | [UC07_RUBRIC_MAPPING.md](UC07_RUBRIC_MAPPING.md) | ✅ added |
| Evidence organisation | flat `docs/evidence/` | rubric-ordered folders | `docs/evidence/01-…14-` + index | ✅ added |

## I. Demonstration and viva (7)

| Item | Existing | Gap | Improvement | Status |
| --- | --- | --- | --- | --- |
| Live demo | environment destroyed | must be rebuilt | [LIVE_DEPLOYMENT_PLAN.md](LIVE_DEPLOYMENT_PLAN.md) | 🟡 |
| Read-only snapshot for the examiner | `demo.sh status` | one-shot full snapshot | `scripts/eks/ese-demo.sh` | ✅ added |
| Viva | §9 notes | 30-40 questions | [VIVA_QUESTIONS.md](VIVA_QUESTIONS.md) | ✅ added |

## Known limitations (unchanged, stated honestly)

* AI inference on CPU takes about 2 minutes per photo (Free Tier instance types only; no GPU).
* Backend uses SQLite on a RWO volume: single replica, single writer.
* Ollama runs as a single replica (one model volume).
* Self-signed certificate (no domain), so browsers warn.
* The model gives a visual assessment only; it does not measure PM2.5/PM10.
