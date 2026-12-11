# UC07 – Microservice Deployment on Amazon EKS: DustTrack

**Course:** IT317E DevOps Engineering · **Use case:** UC07 (Unit 4, CO4) · **Rubric:** 70 marks

> **Status (be precise in the viva):** DustTrack is **live on Amazon EKS** since 2026-12-11 17:33 UTC after a full redeployment from zero (cluster `dusttrack-dev`, ap-south-1, Kubernetes 1.36, 2 × m7i-flex.large, app `1.4.0` from ECR, Cognito sign-in, HTTPS ALB with AWS WAF): 152 resources created by Terraform, 22/22 end-to-end checks passed (Cognito, 401/403 cases, upload, Ollama assessment in ~3 min on CPU, priority score, supervisor review), and rolling update, rollback, failed-deploy recovery, self-healing, crash restart and HPA scale-out/in were recorded. Results, the five problems found and fixed during the redeployment (including alarm e-mails that had never been delivered), and what remains manual: [LIVE_DEPLOYMENT_REPORT.md](LIVE_DEPLOYMENT_REPORT.md). An earlier build of the same day was verified and destroyed; its evidence is kept as `*-first-build-*` files (§4a). It stays up until `scripts/eks/down.sh` is run.

## 1. Problem and requirements

City road-cleaning crews need to know which roads to clean first. Inspectors photograph a road; a self-hosted vision-language model (Qwen2.5-VL 3B via Ollama) assesses visible dust and debris; a transparent rule turns that into a 0–100 priority; supervisors review it.

The platform team wants to evaluate Kubernetes on AWS with **self-healing, scaling and rolling updates**.

| UC07 key task | Where it is done |
| --- | --- |
| 1. EKS cluster with a managed node group (Terraform) | [infra/eks/modules/cluster](../infra/eks/modules/cluster/main.tf), `scripts/eks/up.sh` |
| 2. Push images to ECR | `scripts/eks/push-images.sh` (verified with `1.0.0`–`1.2.0`, immutable tags); every commit: [pipeline.yml](../.github/workflows/pipeline.yml) `build` job (tag `sha-<git sha>`) |
| 3. Deployment, Service and Ingress manifests | [k8s/](../k8s/) (`*-deployment.yaml`, `ingress.yaml`) |
| 4. HPA and readiness/liveness probes | [k8s/hpa.yaml](../k8s/hpa.yaml); probes on every container |
| 5. Rolling update and rollback with kubectl | `scripts/eks/demo.sh rollout|rollback`, pipeline auto-rollback, [rollback.yml](../.github/workflows/rollback.yml) |

| Mandatory AWS service | How it is used |
| --- | --- |
| EKS | Kubernetes 1.36 control plane, private + restricted public endpoint, KMS-encrypted secrets, control-plane logs |
| ECR | 3 private repositories, immutable tags, scan on push, lifecycle policy |
| EC2 (node group) | Managed node group, 2× m7i-flex.large (Free Tier eligible) in private subnets, encrypted gp3 root volumes, IMDSv2 |
| VPC | 2 AZs, public + private subnets, NAT gateway, flow logs, locked-down default SG |
| IAM | IRSA role per controller, GitHub OIDC role for CI/CD, EKS access entries, namespace-scoped RBAC |
| Elastic Load Balancing | Internet-facing ALB from the Ingress (AWS Load Balancer Controller), HTTPS, HTTP→HTTPS redirect, AWS WAF attached |
| CloudWatch Container Insights | `amazon-cloudwatch-observability` add-on, dashboard, alarms → SNS e-mail |
| Amazon Cognito (additional) | User pool for sign-in: groups `inspector` / `supervisor` as roles, no self sign-up, strong password policy, optional TOTP MFA; the backend verifies Cognito ID tokens (RS256, JWKS) on every request |

## 2. Architecture

```mermaid
flowchart LR
  user([Inspector / Supervisor browser])
  dev([Developer]) -->|git push| gh[GitHub Actions<br/>test · scan · build]
  gh -->|OIDC role, push sha tag| ecr[(Amazon ECR<br/>3 repos, immutable)]
  gh -->|kubectl apply / rollout| api

  subgraph aws[AWS account · ap-south-1]
    subgraph vpc[VPC 10.40.0.0/16]
      subgraph aza[Availability Zone A]
        pubA[Public subnet 10.40.200.0/24<br/>ALB node · NAT gateway]
        privA[Private subnet 10.40.0.0/20<br/>worker node 1]
      end
      subgraph azb[Availability Zone B]
        pubB[Public subnet 10.40.201.0/24<br/>ALB node]
        privB[Private subnet 10.40.16.0/20<br/>worker node 2]
      end
    end
    api[EKS control plane<br/>AWS-managed, multi-AZ]
    efs[(EFS<br/>photos, RWX)]
    ebs[(EBS gp3<br/>SQLite · model)]
    sm[Secrets Manager]
    kms[KMS keys]
    cw[CloudWatch<br/>Container Insights · alarms]
    sns[SNS → e-mail]
    cog[Amazon Cognito<br/>user pool · groups]
    waf[AWS WAF]
    trail[CloudTrail → S3<br/>audit log]
    budget[AWS Budgets<br/>e-mail alerts]
  end

  user -->|HTTPS 443| waf --> pubA & pubB
  privA & privB -->|sign-in, JWKS| cog
  pubA & pubB -->|target-type ip| privA & privB
  privA & privB --- efs
  privA & privB --- ebs
  privA & privB -->|pull images via NAT| ecr
  sm -->|External Secrets, IRSA| privA
  kms -.encrypts.- sm & efs & api
  privA & privB -->|metrics, logs| cw --> sns
```

**Inside the cluster (namespace `dusttrack`):**

```
ALB+WAF ──► frontend (Nginx, HPA 2-6) ──/api──► backend (FastAPI, 1 replica) ──► ai-service (HPA 2-4) ──► ollama-inference:11434 (Ollama + Qwen2.5-VL)
                                             │  SQLite on EBS (RWO)             │ reads photos             │ model on EBS (RWO, 20 Gi)
                                             └─ photos on EFS (RWX) ────────────┘
NetworkPolicies: default deny · frontend ← anyone · backend ← frontend · ai-service ← backend · ollama ← ai-service
Egress to the internet (HTTPS only): ollama (model download), backend (Cognito)
PDBs: frontend, ai-service (minAvailable 1) · replicas spread over both nodes · ResourceQuota + LimitRange (Terraform-owned)
```

**Request data flow:** (1) browser → ALB (HTTPS) → frontend pod; (2) Nginx proxies `/api` → backend Service; (3) the photo is validated and written to EFS; (4) backend → ai-service with the photo reference; (5) ai-service reads the photo from EFS → Ollama `/api/chat` with a JSON schema; (6) validated assessment stored in SQLite on EBS; (7) priority computed; the browser polls for the result.

### Design decisions and trade-offs (HA / scalability)

| Decision | Why | Trade-off |
| --- | --- | --- |
| 2 AZs, nodes spread by the managed node group; frontend and ai-service replicas forced onto different nodes (topology spread) and protected by PodDisruptionBudgets | survives one AZ / node failure and node drains for stateless pods | EBS volumes are AZ-bound: backend and Ollama reschedule only within their volume's AZ |
| HPA on frontend and ai-service | stateless; scale with CPU | ai-service throughput is bounded by Ollama |
| backend 1 replica, `Recreate` | SQLite allows a single writer | not HA; the next step is RDS/DynamoDB (repository layer already abstracts storage) |
| Ollama 1 replica, model on a PVC | 3.2 GB model downloaded once, survives restarts | single inference pod; scale with more Ollama Deployments or GPU nodes |
| EFS for photos | backend writes, AI pods read on any node/AZ | slightly higher latency than EBS |
| Single NAT gateway | cost | NAT is a single-AZ dependency for image pulls (set `single_nat_gateway = false` for HA) |
| ALB `target-type: ip` | traffic goes straight to pods, no NodePort | requires the VPC CNI (default on EKS) |
| Self-signed certificate in ACM | no domain name available | browser warning; with a domain use an ACM-issued certificate |
| 2 × m7i-flex.large (1 physical core each) | the account allows Free Tier instance types only | CPU inference ~2 min per photo (measured, DEVELOPMENT_DECISIONS D20); a GPU node (`g4dn.xlarge`) would take seconds |
| Cognito sign-in through the backend (`InitiateAuth`) | same login form and API, CSP unchanged | password passes through the backend; the Hosted UI / SRP would avoid that |

## 3. AWS Well-Architected mapping

| Pillar | How DustTrack addresses it |
| --- | --- |
| Operational excellence | Everything as code (Terraform, manifests, pipeline); one-command create/deploy/destroy scripts; `scripts/eks/evidence.sh` reruns every demo and records the output; structured JSON logs; `kubernetes.io/change-cause` on every rollout; CloudTrail audit log |
| Security | No long-lived keys in CI (GitHub OIDC); IRSA per controller; namespace-scoped CI RBAC; KMS for EKS secrets, Secrets Manager, EFS, logs; TLS at the ALB; NetworkPolicies; Pod Security Admission; private nodes; IMDSv2; Trivy + Checkov scans |
| Reliability | Multi-AZ subnets; replicas spread across nodes; PodDisruptionBudgets; readiness/liveness/startup probes; ReplicaSets self-heal; zero-downtime RollingUpdate (`maxUnavailable: 0`); automatic rollback; failed AI calls stored as `FAILED` and retryable, never lost |
| Performance efficiency | HPA; right-sized requests/limits; quantized model (Q4_K_M) to run on CPU; model kept in memory (`keep_alive`) |
| Cost optimization | Free Tier-eligible nodes, single NAT, 7-day log retention, ECR lifecycle policy, everything tagged, AWS Budget with e-mail alerts, namespace ResourceQuota, destroy after the demo, cost estimate (§6) |
| Sustainability | Small quantized model on shared CPU nodes instead of a dedicated GPU; resources exist only during use |

## 4. Rubric evidence map

| # | Criterion (marks) | Evidence |
| --- | --- | --- |
| 1 | Architecture (8) | §2 diagram (AZs, subnets, data flow), §3 Well-Architected, trade-off table |
| 2 | AWS services (12) | §1 table; [infra/eks](../infra/eks/); live demo |
| 3 | IaC (10) | 13 Terraform modules `network, ecr, cicd, kms, cognito, secrets, cluster, storage, waf, tls, platform, monitoring, governance`; variables + `terraform.tfvars.example`; remote S3 state with locking; `up.sh` / `down.sh` (full create and destroy verified) |
| 4 | CI/CD (10) | [pipeline.yml](../.github/workflows/pipeline.yml): commit → tests → scans → image `sha-<commit>` in ECR → rolling deploy → smoke test → **automatic rollback**; manual [rollback.yml](../.github/workflows/rollback.yml) |
| 5 | Security (8) | §7; Cognito sign-in; no AWS keys in the repo or CI; Secrets Manager + External Secrets; KMS; TLS + WAF; NetworkPolicies; CloudTrail; scans in CI |
| 6 | Monitoring (7) | Container Insights add-on; dashboard + 8 alarms → SNS e-mail ([monitoring](../infra/eks/modules/monitoring/main.tf)); metrics-server feeding the HPAs; failure demos recorded in `docs/evidence/` |
| 7 | Cost (3) | §6 estimate; AWS Budget (50/80/100 % + forecast alerts); tags on every resource; ResourceQuota; `down.sh` writes clean-up evidence to `docs/evidence/` |
| 8 | Docs and Git (5) | README, this document, [EKS_DEPLOYMENT.md](EKS_DEPLOYMENT.md); §8 branching; small, descriptive commits |
| 9 | Demo and viva (7) | §5 runbook; recorded runs in `docs/evidence/`; §9 viva notes |

## 4a. Recorded evidence (first build, 2026-12-11 morning; redeployment results in LIVE_DEPLOYMENT_REPORT.md)

Recorded with `scripts/eks/evidence.sh`; the full output is in [docs/evidence/](evidence/). A probe requested `https://<ALB>/healthz` every 0.5 s during each change.

| Scenario | What happened | Requests during the change |
| --- | --- | --- |
| Rolling update `frontend` 1.2.0 → 1.1.0 (`maxSurge 1, maxUnavailable 0`) | new ReplicaSet rolled out pod by pod; ALB readiness gate held each old pod until the new one was healthy in the target group | 32 / 32 HTTP 200 |
| Rollback (`kubectl rollout undo`) | previous ReplicaSet scaled back up; image back to `1.2.0`; history shows revisions 13 (update) and 14 (rollback) | 23 / 23 HTTP 200 |
| Self-healing (delete a frontend pod) | ReplicaSet created a replacement; the other replica on the second node kept serving | 15 / 15 HTTP 200 |
| Crash (kill PID 1 in ai-service) | container restarted (restart count 0 → 1) and became Ready; alarm `dusttrack-dev-ai-service-restarts` watches this metric | n/a |
| HPA (3 load generators on the frontend) | CPU 2 % → 136 % of request; replicas 2 → 3 → 4 → 5 within ~2 min; after the load stopped, back to 2 within ~5 min (stabilisation window) | n/a |
| AI end to end (Cognito login → upload → Ollama on EKS) | `COMPLETED`, severity HIGH; supervisor sees the inspection; wrong password 401, tampered token 401, supervisor upload 403 | n/a |

What made the rollouts lossless (first recording dropped one request per change): ALB **pod readiness gate** (namespace label `elbv2.k8s.aws/pod-readiness-gate-inject`), a 15 s **`preStop` sleep** on the frontend, a 30 s **deregistration delay**, and **per-revision topology spread** so each revision keeps one replica on each node.

## 5. Demo runbook (about 45 minutes, plus about 20 minutes of `terraform apply` beforehand)

```bash
# 0. Before the session (billing starts):
cp infra/eks/terraform.tfvars.example infra/eks/terraform.tfvars   # set your IP /32 and e-mail
scripts/eks/up.sh                                   # Terraform: VPC, EKS, add-ons, ... (~20 min)
IMAGE_TAG=1.2.0 scripts/eks/push-images.sh         # ECR is empty after a rebuild (or push a commit: CI builds sha-<commit>)
IMAGE_TAG=1.2.0 scripts/eks/deploy.sh               # first deploy, Ollama pulls the model (~5-10 min)

# 1. Architecture + IaC: show infra/eks modules, terraform state list, the AWS console
terraform -chdir=infra/eks state list | head -40

# 2. App works end to end: open https://<ALB> (accept the certificate warning), upload a photo

# 3. Self-healing
scripts/eks/demo.sh self-heal backend               # pod deleted -> replaced
scripts/eks/demo.sh crash ai-service                # container killed -> restarted -> alarm e-mail

# 4. Scaling (HPA)
scripts/eks/demo.sh hpa-load 4                      # watch frontend replicas 2 -> 4..6
scripts/eks/demo.sh hpa-stop                        # scales back in after ~5 min (stabilisation window)

# 5. CI/CD rolling update: change something visible, commit, push
git commit -am "feat(frontend): ..." && git push    # watch Actions: test -> scan -> ECR -> rollout
scripts/eks/demo.sh history frontend

# 6. Rollback with kubectl
scripts/eks/demo.sh rollback frontend               # or Actions -> Rollback

# 7. Monitoring: CloudWatch dashboard (terraform output cloudwatch_dashboard_url), alarm history, SNS mail

# 8. Clean-up (same day)
scripts/eks/down.sh                                 # deletes ALB/volumes, terraform destroy, writes evidence
```

*Re-record at any time:* `ROLLOUT_TO_TAG=<second tag> scripts/eks/evidence.sh all` (about 25 minutes; output in rubric-numbered folders). *Also capture live:* screenshots of `kubectl get nodes,pods,hpa,ingress`, the HPA scaling, `rollout history` before/after rollback, a green pipeline run, the dashboard, an alarm e-mail and `docs/evidence/13-cleanup/cleanup-*.txt`.

## 6. Cost estimate (ap-south-1, on-demand, approximate)

Verify with the [AWS Pricing Calculator](https://calculator.aws/) before the demo; prices change.

| Item | Quantity | Approx. USD / hour |
| --- | --- | --- |
| EKS control plane | 1 cluster | 0.10 |
| EC2 m7i-flex.large (node group; Free Tier eligible, may be covered by credits) | 2 | ~0.20 |
| NAT gateway | 1 (+ data processed) | ~0.06 |
| Application Load Balancer | 1 (+ LCUs) | ~0.03 |
| EBS gp3 | 2×50 GB nodes + 25 GB PVCs | ~0.02 |
| AWS WAF (web ACL + 3 managed rule groups, prorated) | 1 | ~0.012 |
| Public IPv4 addresses (NAT, ALB) | ~3 | ~0.015 |
| CloudTrail (first management-event trail free) + S3 log storage, Cognito (free tier) | small | <0.01 |
| EFS, KMS, Secrets Manager, CloudWatch logs/metrics, ECR storage | small | ~0.03 |
| **Total while running** | | **≈ 0.48 / hour** (details: [COST_ESTIMATE.md](COST_ESTIMATE.md)) |

* One demo day (about 8 hours): **about USD 4**. Left running for a month: **about USD 350**, so destroy after use.
* Biggest one-off data cost: the first model download (3.2 GB) through the NAT gateway, about USD 0.20.
* Guardrail: AWS Budget `dusttrack-dev-monthly` (USD 50/month; e-mail at 50 %, 80 %, 100 % actual and 100 % forecast).
* Hygiene: every resource carries `Project`, `Environment`, `Owner`, `UseCase=UC07`, `ManagedBy` tags (Terraform `default_tags`; the ALB gets tags from the Ingress annotation). `down.sh` removes everything, including the ECR repositories, and records a check of what is left.

## 7. Security summary

| Control | Implementation |
| --- | --- |
| No hard-coded keys | CI uses GitHub OIDC → IAM role (`modules/cicd`), trusted only for this repository's deployment branches; Trivy secret scan fails the pipeline on any committed secret |
| Least privilege | CI role: ECR push to 3 repos + `eks:DescribeCluster`; inside Kubernetes the `edit` role in namespace `dusttrack` only. Each controller has its own IRSA role (EBS, EFS, LB controller, External Secrets limited to one secret, CloudWatch) |
| Identity | Amazon Cognito user pool (Terraform): no self sign-up, admin-only recovery, 14-char password policy, optional TOTP MFA, user-existence errors hidden; backend verifies signature, issuer, audience, `token_use` and expiry of every ID token; roles from Cognito groups |
| Secrets | AWS Secrets Manager, KMS-encrypted, synced by External Secrets; never in Git |
| Encryption at rest | KMS: EKS secrets (own key), Secrets Manager, EFS, Container Insights logs; EBS gp3 encrypted; ECR AES-256; S3 state encrypted |
| Encryption in transit | HTTPS at the ALB (TLS 1.2/1.3 policy), HTTP redirected |
| Edge protection | AWS WAF on the ALB: Amazon IP reputation list, known bad inputs, core rule set (photo-upload path exempted from its 8 KB body rule only), rate limit per IP; WAF logs KMS-encrypted with `Authorization`/`Cookie` redacted |
| Network | Nodes in private subnets; NetworkPolicies deny **ingress and egress** by default, each service may call only its next hop, only Ollama (model download) and the backend (Cognito) may reach the internet (HTTPS, private ranges and instance metadata excluded); only the frontend is exposed; VPC flow logs; Kubernetes API authenticated by IAM, optionally CIDR-restricted (see trade-off below) |
| Workloads | Pod Security Admission (`baseline` enforced, `restricted` warned); non-root app containers, dropped capabilities, read-only root FS (backend, AI) |
| Supply chain | GitHub Actions pinned to commit SHAs, checkout without persisted token, least `permissions:` per job, Dependabot for actions, images, pip, npm and Terraform; OIDC trust limited to the deployment branches and the `eks-dev` environment (add a required reviewer to gate deploys) |
| Scanning | Trivy (secrets, dependencies, images: CRITICAL blocks the push), Checkov on Terraform and on the rendered Kubernetes manifests, ECR scan on push |
| Audit and governance | CloudTrail: multi-region trail, log-file validation (tamper evidence), KMS-encrypted, private TLS-only bucket with 30-day expiry; AWS Budget alerts |
| Availability guardrails | PodDisruptionBudgets, hard per-node topology spread, ResourceQuota (no LoadBalancer/NodePort Services) and LimitRange defaults in the app namespace; quota and LimitRange are managed by Terraform so the CI role (namespace `edit`) cannot raise its own limits |

**Accepted findings (documented, not ignored):**
* *Terraform:* module sources pinned by exact version, not commit hash; ECR uses AES-256 instead of KMS (switching would recreate the repositories); 7-day log retention (cost); no automatic rotation of the internal API token; Cognito advanced security (threat protection) not enabled (needs the paid Plus plan); demo passwords are in the Terraform state (encrypted S3 bucket).
* *EKS API endpoint:* public but IAM-authenticated, because GitHub-hosted runners have too many IP ranges to allow-list (40-CIDR limit). Stricter option: your IP only and deploy with `scripts/eks/deploy.sh`, or a self-hosted runner inside the VPC with a private-only endpoint.
* *Not available on this account:* Amazon GuardDuty (EKS protection) and larger instance types, because the account is on the AWS Free Tier plan. Both are the first additions for production.
* *ECR scan on push* only reports images pushed as a single manifest (the pipeline builds with `--provenance=false`); images pushed by hand from Docker Desktop (OCI index) show no scan result. Trivy in CI scans every image either way.
* *IMDS hop limit 2* (required by the CloudWatch agent); app pods are blocked from the metadata service by NetworkPolicy.
* *Kubernetes:* the official Ollama image runs as root with a writable filesystem; the Nginx frontend renders its config at start (writable FS, UID 101); app secrets are read from environment variables; images are referenced by immutable tag rather than digest.

## 8. Version control and branching

* `main`: stable, demo-ready; changes arrive by pull request only.
* `dusttrack-eks-deployment`: integration branch for this phase; the pipeline deploys from it.
* `feature/<topic>` → pull request → CI (tests + scans) must pass → merge.
* Commit messages follow *Conventional Commits* (`feat(k8s): …`, `ci: …`, `docs: …`), one logical change per commit.
* Images are tagged with the commit (`sha-<7 chars>`), so every running pod traces back to a commit.

## 9. Viva notes (likely questions)

* **Why EKS and not ECS?** The use case is a Kubernetes evaluation. EKS gives portable manifests, HPA, rolling updates and a large ecosystem. ECS would be simpler to run but is AWS-specific.
* **How does self-healing work?** The Deployment controller keeps the desired replica count (a deleted pod is replaced). The kubelet restarts containers that fail their liveness probe. Readiness probes keep unready pods out of Service endpoints.
* **Rolling update vs blue/green vs canary?** RollingUpdate with `maxSurge 1, maxUnavailable 0` gives zero downtime at no extra cost. Blue/green needs double capacity; canary needs traffic splitting (ALB weighted target groups or a service mesh).
* **How does rollback work?** Each rollout creates a ReplicaSet revision (`revisionHistoryLimit: 5`). `kubectl rollout undo` scales the previous ReplicaSet back up. Immutable ECR tags guarantee that the old image still exists unchanged.
* **Why IRSA?** Pods get temporary credentials for their own IAM role through a projected service-account token, so there are no node-wide permissions and no keys.
* **Why are backend and Ollama not autoscaled?** Backend: SQLite has a single writer. Ollama: one RWO model volume per pod, and memory-heavy. These are documented limits with a clear next step.
* **Where is the state?** S3 (encrypted, versioned) with S3-native locking (`use_lockfile`).
* **How do you avoid surprise bills?** An AWS Budget with e-mail alerts, tags, the cost estimate, a namespace ResourceQuota, and `down.sh` with clean-up evidence.
* **How does sign-in work?** Cognito user pool; the backend calls `InitiateAuth`, returns the Cognito ID token, and verifies it on every request against the pool's JWKS (signature, issuer, audience, `token_use`, expiry). Roles are Cognito groups. Locally the same interface uses a dev adapter.
* **Why is analysis slow on EKS?** CPU-only inference on one physical core (Free Tier). Measured: ~80 s of the ~2 min is the vision encoder; Ollama gives every image the same token budget, so image size does not help. A GPU node would bring it to seconds.
* **What happens if a node dies?** frontend and ai-service have a replica on each node (hard spread) and PDBs; the managed node group replaces the node; backend and Ollama reschedule in their volume's AZ.
* **Who did what in AWS?** CloudTrail records every API call (multi-region, validated log files).
