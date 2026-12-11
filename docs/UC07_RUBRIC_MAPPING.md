# UC07 rubric mapping (70 marks)

For each criterion: **what** was built, **why**, **where** it lives, **how to demonstrate** it live, and **where the evidence** is.
Gaps and their status: [ESE_UC07_GAP_ANALYSIS.md](ESE_UC07_GAP_ANALYSIS.md). Evidence index: [evidence/README.md](evidence/README.md).

## A. Problem understanding and architecture design (8)

* **What:** the platform team's question "can we run containerised microservices on Kubernetes on AWS with self-healing, scaling and
  safe rollouts?", answered with a real 3-service application plus a model server on EKS.
* **Why this architecture:** managed control plane (no etcd to run), managed node group in private subnets over 2 AZs, one public
  entry point (ALB + WAF), and stateless services scaled by HPA.
* **Where:** [UC07_SUBMISSION.md §1-3](UC07_SUBMISSION.md), [architecture diagrams](evidence/01-architecture/architecture.md),
  [DEVELOPMENT_DECISIONS.md](DEVELOPMENT_DECISIONS.md).
* **Demonstrate:** walk the diagram: browser → WAF → ALB (public subnets) → frontend pods (private subnets) → backend → AI → Ollama.

**Well-Architected pillars**

| Pillar | How DustTrack addresses it |
| --- | --- |
| Operational excellence | Everything is code (Terraform + Kustomize); CI/CD with smoke test and auto-rollback; runbook; evidence scripts |
| Security | OIDC + IRSA (no keys), Cognito, WAF, TLS, KMS, Secrets Manager, default-deny NetworkPolicies, PSA, scanning |
| Reliability | 2 AZs, ≥ 2 replicas + PDBs + topology spread for stateless services, probes, self-healing, zero-downtime rollouts |
| Performance efficiency | HPA on CPU, right-sized requests, quantised 3B model (Q4_K_M), metrics-server |
| Cost optimisation | Free Tier node type, single NAT, Budget alerts, tags, 7-day log retention, destroy after the demo |
| Sustainability | small nodes run near full use; no idle GPU; environment exists only while needed |

## B. Correct implementation of AWS services (12)

* **What:** EKS 1.36, managed node group (EC2), VPC (public/private, NAT), IAM (roles, OIDC, IRSA, access entries), ECR, ALB via the
  AWS Load Balancer Controller, Container Insights, plus Cognito, WAF, EFS, EBS, Secrets Manager, KMS, SNS, CloudTrail.
* **Where:** `infra/eks/modules/*`, `k8s/`.
* **Demonstrate:** `scripts/eks/ese-demo.sh` (cluster, node group, add-ons, nodes per AZ, ECR images, workloads, Services all ClusterIP,
  Ingress); `scripts/eks/evidence.sh targets` (ALB, listeners, healthy targets = pod IPs, WAF association); sign in and assess a photo.
* **Evidence:** `evidence/02-aws-infrastructure/`, `evidence/14-live-redeployment/`.

## C. Infrastructure as Code and automation (10)

* **What:** 13 Terraform modules, 27 typed variables (13 with validation rules), dev/prod environment files (`infra/environments/`), a bootstrap config for state and a least-privilege Terraform role (`infra/bootstrap/`, not yet applied), S3 remote state (encrypted, versioned, S3-native locking), outputs consumed by
  scripts; one command to create (`up.sh`), one to destroy (`down.sh`, with a leftover check).
* **Why:** repeatable, reviewable infrastructure; create and destroy on demand to control cost.
* **Where:** `infra/eks/`, `scripts/eks/`.
* **Demonstrate:** `terraform -chdir=infra/eks state list | wc -l`; `terraform plan` shows no changes on the running stack.
* **Evidence:** `evidence/03-terraform/` (plan of 152 resources), `evidence/13-cleanup/` (152 destroyed).

## D. CI/CD pipeline and deployment strategy (10)

* **What:** GitHub Actions: test → security scan → build per service (Trivy image gate, CycloneDX SBOM) → push to ECR with immutable
  `sha-<commit>` tags → deploy (environment `eks-dev`) → rollout status → smoke test through the ALB → automatic `rollout undo` on
  failure → deployment report. Concurrency group prevents overlapping deploys; actions pinned to commit SHAs.
* **Rolling strategy:** `maxSurge 1`, `maxUnavailable 0`, ALB pod readiness gate, `preStop` drain, 30 s deregistration delay.
* **Where:** `.github/workflows/pipeline.yml`, `rollback.yml`, `infra.yml`; `k8s/*-deployment.yaml`.
* **Demonstrate:** `evidence.sh rollout` (update + undo, 0 failed requests), `evidence.sh failed-rollout` (bad tag; old pods keep serving; undo).
* **Evidence:** `evidence/05-cicd/`, `evidence/09-rolling-update/`, `evidence/10-rollback/`.

## E. Security and DevSecOps (8)

* **What:** no long-lived keys (OIDC for CI, IRSA for pods); least-privilege CI role (ECR push to 3 repos + `eks:DescribeCluster`, RBAC
  limited to the namespace); Cognito with group-based roles and verified JWTs; Secrets Manager + External Secrets; KMS for EKS secrets,
  Secrets Manager, EFS, logs, CloudTrail; TLS 1.2/1.3 at the ALB; WAF; private nodes; default-deny NetworkPolicies; non-root, read-only,
  capability-dropped containers; PSA; Trivy + Checkov + Dependabot; CloudTrail.
* **Where:** `infra/eks/modules/{cicd,cluster,kms,secrets,cognito,waf,governance}`, `k8s/networkpolicies.yaml`, `.github/workflows/`.
* **Demonstrate:** wrong password → 401, no/tampered token → 401, supervisor uploading → 403; `kubectl get networkpolicy`;
  `kubectl -n dusttrack get externalsecret`; WAF on the ALB (`evidence.sh targets`).
* **Evidence:** `evidence/06-security/`.

## F. Monitoring, logging and reliability (7)

* **What:** Container Insights (metrics + application logs), control-plane, VPC flow and WAF logs; dashboard (nodes, pods, restarts, HPA
  replicas, ALB traffic/errors/latency, AI inference latency, app errors); 8 alarms → SNS e-mail; probes on every workload; self-healing.
* **Where:** `infra/eks/modules/monitoring`, [OPERATIONS_RUNBOOK.md](OPERATIONS_RUNBOOK.md).
* **Demonstrate:** `evidence.sh self-heal`, `crash`, `failed-rollout`; open the dashboard; show the restart alarm.
* **Evidence:** `evidence/07-monitoring/`, `evidence/11-self-healing/`, `evidence/04-kubernetes/` (probes).

## G. Cost awareness and resource hygiene (3)

* **What:** estimate with Price List API prices, right-sizing, Budget alerts, tags on every resource, complete cleanup with a check.
* **Where:** [COST_ESTIMATE.md](COST_ESTIMATE.md), `modules/governance`, `scripts/eks/down.sh`.
* **Evidence:** `evidence/12-cost/`, `evidence/13-cleanup/`.

## H. Documentation and version control (5)

* **What:** README, architecture, decisions D1-D20, deployment guide, API docs, runbook, viva notes; conventional commits on the feature branch
  `dusttrack-eks-deployment` (direct commits; history linear). The final-audit work is on `feature/uc07-excellent-band` with a
  pull request into `main`; `main` still holds the earlier prototype until that pull request is reviewed and merged.
* **Where:** `README.md`, `docs/`.

## I. Demonstration and viva (7)

* **Demo script:** [UC07_SUBMISSION.md §5](UC07_SUBMISSION.md) and `scripts/eks/ese-demo.sh`.
* **Viva:** [VIVA_QUESTIONS.md](VIVA_QUESTIONS.md).
* **Demo script:** [ESE_DEMO_GUIDE.md](ESE_DEMO_GUIDE.md) (5–7 minutes, with fallback evidence per step).
* **Individual contribution:** Parth Pathak built the EKS platform (all commits on `dusttrack-eks-deployment`): application services,
  Dockerfiles, Kubernetes manifests, 13 Terraform modules, CI/CD, security controls, monitoring, scripts, live deployment and evidence.
  The retired serverless prototype on `main` had teammate commits (viva Q40).
