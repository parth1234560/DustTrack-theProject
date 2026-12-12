# UC07 final audit (2026-12-12)

An audit of DustTrack against the UC07 brief "Microservice Deployment on Amazon EKS" (70 marks). Each claim is marked with what
was actually checked:

* **VERIFIED**: run or read back on the live system or in CI, with an evidence file.
* **PARTIALLY VERIFIED**: part was run; the rest is only configured or documented.
* **NOT VERIFIED**: configured but never run end to end.
* **MISSING**: not present.

The marks below are estimates against the rubric wording, not a prediction of the examiners' decision. Demonstration and viva marks
depend on the day and are kept separate.

## 1. What is deployed (read back 2026-12-12)

| Layer | Actual state | Status |
| --- | --- | --- |
| Account / region | 862994312911, ap-south-1 | VERIFIED |
| Network | VPC 10.40.0.0/16, 2 public + 2 private subnets in 1a/1b, 1 NAT gateway, flow logs | VERIFIED |
| Cluster | EKS `dusttrack-dev` 1.36, private + public endpoint (IAM-authenticated), audit logs, KMS secrets encryption | VERIFIED |
| Nodes | managed node group, 2 × m7i-flex.large, private subnets, one per AZ, min/desired/max 2/2/3 | VERIFIED |
| Add-ons | 8 EKS add-ons, versions pinned in Terraform | VERIFIED |
| Images | ECR `dusttrack-frontend/backend/ai`, immutable tags, scan on push, tag 1.4.0 live | VERIFIED |
| Workloads | frontend (HPA 2–6), ai-service (HPA 2–4), backend (1, Recreate, SQLite on EBS), ollama (1, Recreate, model on EBS) | VERIFIED |
| Entry | Ingress → ALB (HTTPS, ACM) + WAF; all Services ClusterIP | VERIFIED |
| Identity | Cognito user pool, 2 demo users (inspector, supervisor) | VERIFIED |
| Observability | Container Insights, dashboard `dusttrack-dev`, 8 alarms → SNS (CMK) → e-mail | VERIFIED |
| State | S3 bucket, versioned, encrypted, S3-native lock; dev plan: no changes | VERIFIED |
| Cost | about USD 0.48/hour while running | estimate ([COST_ESTIMATE.md](COST_ESTIMATE.md)) |

## 2. Mandatory requirements

| UC07 requirement | Implementation | Status | Evidence |
| --- | --- | --- | --- |
| Containerise microservices | 3 services + Ollama, multi-stage Dockerfiles, non-root | VERIFIED | Trivy reports, `run-tests.sh` |
| Push to ECR | 3 repositories, immutable tags, scan on push | VERIFIED | `06-security/*-ecr-scan-on-push.txt` |
| EKS cluster with managed nodes | Terraform `cluster` module | VERIFIED | `14-live-redeployment/`, snapshot |
| Deployments and Services | 4 Deployments, 4 ClusterIP Services | VERIFIED | snapshot |
| Load balancer exposure | Ingress + AWS Load Balancer Controller → ALB | VERIFIED | `02-aws-infrastructure/` |
| Autoscaling | HPA on CPU, metrics-server | VERIFIED | `08-hpa/` (2→5→2) |
| Rolling update and rollback | maxSurge 1 / maxUnavailable 0, readiness gate; `rollout undo` | VERIFIED | `09-rolling-update/` (42/42 × 200), `10-rollback/` |
| Self-healing | probes, ReplicaSet replacement, container restart | VERIFIED (pod, container); NOT VERIFIED (node loss) | `11-self-healing/` |
| Monitoring and logging | Container Insights, dashboard, alarms | VERIFIED | `07-monitoring/` |
| IaC | Terraform, 13 modules, remote state | VERIFIED (dev) | `03-terraform/` |
| CI/CD | GitHub Actions: test, scan, build, push, deploy, smoke test, auto-rollback | VERIFIED: full run green on GitHub (build, Trivy, push, rolling deploy, smoke test); automatic rollback not exercised in CI | `05-cicd/` |
| Cleanup | `down.sh` with a leftover check | VERIFIED on the first cluster | `13-cleanup/` |

## 3. Rubric scorecard

| Criterion | Max | Current status | Evidence | Remaining work | Estimate |
| --- | --- | --- | --- | --- | --- |
| A. Problem and architecture | 8 | VERIFIED: diagram (png + Mermaid), request/upload flows, EKS vs EC2, Well-Architected, 20 design decisions with trade-offs | [ARCHITECTURE.md](ARCHITECTURE.md), [DESIGN_DECISIONS.md](DESIGN_DECISIONS.md) | none | 7–8 |
| B. AWS services | 12 | VERIFIED live: EKS, EC2, VPC, IAM/OIDC/IRSA, ECR, ALB, WAF, ACM, Cognito, EBS, EFS, KMS, Secrets Manager, CloudWatch, SNS, CloudTrail | `02-`, `14-live-redeployment/` | none | 11–12 |
| C. IaC and automation | 10 | VERIFIED for dev (apply, no-change plan, destroy on first build); prod PLANNED only (160 to add); bootstrap and Terraform role PLANNED only | `03-terraform/`, `13-cleanup/`, `06-security/*-terraform-role-policy-validation.txt` | optional: apply bootstrap and switch to the role (approval) | 9–10 |
| D. CI/CD and deployment strategy | 10 | VERIFIED: run 48939842573 green end to end (OIDC sign-in, build, Trivy, SBOM, immutable `sha-` tag, ECR push, rolling deploy, rollout wait, smoke test), E2E 23/23 afterwards; OIDC trust fixed for GitHub's id-pinned subjects. Rolling update and rollback VERIFIED by script; CI auto-rollback not exercised | `05-cicd/`, `09-`, `10-` | optional: show the CI auto-rollback with a deliberately failing commit | 9–10 |
| E. Security and DevSecOps | 8 | VERIFIED: OIDC/IRSA, private nodes, NetworkPolicies, KMS, WAF, TLS, Secrets Manager, scanners incl. git-history scan. MFA enabled on the Terraform IAM user (2026-12-12). Open: that user still has AdministratorAccess and one long-lived access key; unused SSH-open SG in the default VPC | [SECURITY.md](SECURITY.md), `06-security/` | rotate key after the exam; delete `launch-wizard-1` (approval) | 6–7 |
| F. Monitoring, logging, reliability | 7 | VERIFIED: dashboard, 8 alarms with SNS delivery test, probes, pod/container self-healing. NOT VERIFIED: node failure. Single-replica backend/Ollama documented | [MONITORING_RUNBOOK.md](MONITORING_RUNBOOK.md), `07-`, `11-` | none required | 6–7 |
| G. Cost and hygiene | 3 | PARTIALLY VERIFIED: estimate from Price List API, budgets, tags, cleanup tested. AWS Pricing Calculator estimate **not created**. Legacy prototype still deployed (small cost) | [COST_ESTIMATE.md](COST_ESTIMATE.md), [RESOURCE_CLEANUP.md](RESOURCE_CLEANUP.md) | create the calculator estimate and save its link; decide on legacy deletion | 2–3 |
| H. Documentation and version control | 5 | VERIFIED: README, 20+ docs, evidence index, conventional commits. PR into `main` prepared, not merged | `docs/`, git log | review and merge the PR (resolve divergence with `main`) | 4–5 |
| **Implementation subtotal** | **63** | | | | **54–62** |
| I. Demonstration and viva | 7 | depends on the day; script and 59 answered questions ready | [ESE_DEMO_GUIDE.md](ESE_DEMO_GUIDE.md), [VIVA_QUESTIONS.md](VIVA_QUESTIONS.md) | rehearse twice with a timer | not estimated |

70/70 is not guaranteed. The remaining recoverable gaps are small: the Pricing Calculator link (G) and the open account-security items (E).

## 4. Evidence: present and missing

Present: listed in [evidence/README.md](evidence/README.md) (folders 01–14).

Missing:

* An AWS Pricing Calculator link (G).
* Screenshot of an alarm e-mail (F). Optional; the SNS delivery test is in `07-monitoring/`.

Screenshots added 2026-12-12: [CloudWatch dashboard](screenshots/07-cloudwatch-dashboard.png) (8 alarms OK, 0 restarts) and the
[green Actions run](screenshots/08-github-actions-run.png) (F, D).

## 5. Security findings

| # | Finding | Risk | Status |
| --- | --- | --- | --- |
| S1 | IAM user `parth-terraform` has AdministratorAccess | account takeover if the key leaks | partly fixed: MFA enabled 2026-12-12 (console); bootstrap role defined to replace admin use |
| S2 | One long-lived access key (in use) | leak risk | open: rotate with the safe procedure in [SECURITY.md](SECURITY.md); never deactivate before the new key works |
| S3 | `launch-wizard-1` security group, SSH from 0.0.0.0/0, unattached, default VPC | none today; risky if reused | open: delete after approval |
| S4 | EKS public endpoint open to 0.0.0.0/0 (IAM-authenticated) | brute force not possible without credentials; wider surface | accepted: GitHub-hosted runners have no fixed IPs |
| S5 | Pod-to-pod HTTP, EFS without TLS in transit | traffic visible inside the VPC | accepted for dev; documented |
| S6 | Two Bedrock API-key IAM users, not DustTrack | outside scope | reported only |
| S7 | Git history | 0 real secrets (pattern scan + gitleaks, 3 documented false positives) | VERIFIED |

## 6. Cost risks

* Running cluster: about USD 0.48/hour (about USD 345/month if left on). Budget alarm at USD 50 for dev.
* Legacy serverless prototype: about USD 2/month (alarms, secrets, storage).
* Pending-deletion KMS keys stop charging on 2026-12-18.
* Risk: forgetting `scripts/eks/down.sh` after the exam.

## 7. Infrastructure risks

* Backend and Ollama: one replica each on AZ-bound EBS volumes. A node or AZ loss stops them until the volume's AZ has a node again.
* Single NAT gateway: an AZ 1a outage cuts outbound traffic from both AZs.
* Terraform runs from one laptop with admin credentials (role defined, not applied).
* `main` has 11 commits (the retired prototype) not on the EKS branch; the PR into `main` needs a merge decision.

## 8. Prioritised plan

| Priority | Action | Who | Criterion |
| --- | --- | --- | --- |
| 1 | ~~Repository variables + one real pipeline deploy~~ done 2026-12-12 (run 48939842573) | – | D |
| 2 | Create the AWS Pricing Calculator estimate from [COST_ESTIMATE.md §A](COST_ESTIMATE.md) and paste the link | you | G |
| 3 | ~~Enable MFA on `parth-terraform`~~ done 2026-12-12 | – | E |
| 4 | Rehearse [ESE_DEMO_GUIDE.md](ESE_DEMO_GUIDE.md) twice | you | I |
| 5 | Approve deleting `launch-wizard-1` | you | E |
| 6 | Optional: apply `infra/bootstrap`, switch to the role, rotate the key | you + Claude | C, E |
| 7 | After the exam: `scripts/eks/down.sh`; decide on the legacy prototype ([RESOURCE_CLEANUP.md](RESOURCE_CLEANUP.md)) | you | G |
