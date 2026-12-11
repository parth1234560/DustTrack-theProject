# DustTrack

**Photo-based road-dust inspection, deployed as microservices on Amazon EKS.**

Inspectors photograph a road. A self-hosted vision model (Qwen2.5-VL-3B on Ollama) describes the visible dust and debris. A transparent rule turns that into a 0–100 cleaning priority, and a supervisor reviews it.

Built for the UC07 brief *Microservice Deployment on Amazon EKS*: everything from VPC to pods is code. It was deployed, load-tested and torn down with recorded evidence.

> A photo cannot measure PM2.5 or air quality. The model gives a *visual* assessment only, and every result needs a supervisor's review.

| Inspector | Supervisor |
| --- | --- |
| ![Inspector view](docs/screenshots/02-inspector-result.png) | ![Supervisor dashboard](docs/screenshots/04-supervisor-dashboard.png) |

---

## At a glance

| | |
| --- | --- |
| **App** | 3 microservices (React + Nginx, FastAPI backend, FastAPI AI service) + Ollama serving Qwen2.5-VL (Q4_K_M) |
| **Platform** | Amazon EKS 1.36 over 2 AZs, managed node group, ALB Ingress, HPA, Cognito sign-in |
| **IaC** | Terraform: 13 modules, remote S3 state with locking, one command to create, one to destroy |
| **CI/CD** | GitHub Actions with OIDC (no AWS keys): test → scan → build → ECR → rolling deploy → smoke test → auto-rollback |
| **Security** | WAF, TLS, KMS everywhere, Secrets Manager, IRSA, default-deny NetworkPolicies, CloudTrail, Trivy + Checkov |
| **Observability** | CloudWatch Container Insights, dashboard, 8 alarms → e-mail, AWS Budget alerts |
| **Proven live** | Rebuilt from zero and verified twice: rolling update, rollback and self-healing with no failed requests at the ALB; HPA 2 → 5 → 2; 22/22 end-to-end checks ([report](docs/LIVE_DEPLOYMENT_REPORT.md)) |

## Architecture

```mermaid
flowchart LR
  user([Browser]) -->|HTTPS| waf[AWS WAF] --> alb[Application Load Balancer]
  dev([git push]) --> gha[GitHub Actions] -->|OIDC| ecr[(Amazon ECR)]
  gha -->|kubectl rollout| eks

  subgraph eks[Amazon EKS · namespace dusttrack · 2 AZs]
    fe[frontend<br/>React + Nginx<br/>HPA 2-6] -->|/api| be[backend<br/>FastAPI]
    be --> ai[ai-service<br/>FastAPI<br/>HPA 2-4] --> ol[Ollama<br/>Qwen2.5-VL-3B]
  end

  alb --> fe
  be -->|sign-in, JWKS| cog[Amazon Cognito]
  be --- efs[(EFS · photos)]
  be --- ebs[(EBS · SQLite)]
  ol --- ebs2[(EBS · model)]
  sm[Secrets Manager] -->|External Secrets| be
  eks -->|metrics, logs| cw[CloudWatch] --> sns[SNS e-mail]
```

**How a photo flows:** browser → ALB (WAF, HTTPS) → Nginx → backend validates the image and stores it on EFS → ai-service reads it → Ollama returns a JSON assessment → backend validates it, computes the priority and stores it → the browser polls for the result.

**Each service has one job.** Only the frontend is reachable from outside. Only the AI service may call Ollama. NetworkPolicies enforce both.

More: [architecture](docs/ARCHITECTURE.md) · [design decisions](docs/DEVELOPMENT_DECISIONS.md) · [AI integration](docs/AI_INTEGRATION.md)

## Tools used, and what each one does here

### Application

| Tool | What it does in DustTrack | Where |
| --- | --- | --- |
| **React 19 + Vite 8** | The web app the inspector and supervisor use (login, upload, results, dashboard). Vite compiles it to static files. | `services/frontend/src` |
| **Nginx** (unprivileged image) | Serves the static app on port 8080 and forwards `/api/*` to the backend, so the browser talks to one address only. Adds security headers. | `services/frontend/nginx` |
| **Python 3.13 + FastAPI** | The two APIs: the **backend** (login, uploads, inspections, reviews, priority score) and the **AI service** (turns a photo into a structured assessment). | `services/backend`, `services/ai-service` |
| **Uvicorn** | The web server that runs each FastAPI app; shuts down gracefully on SIGTERM during rollouts. | Dockerfile `CMD` |
| **Pydantic v2** | Validates every request and the AI's JSON answer against a schema; bad data is rejected, not stored. | `schemas/` |
| **SQLite** | The backend's database (users, inspections, reviews), stored on an EBS volume. Simple, but allows only one backend replica. | `repositories/sqlite.py` |
| **Pillow** | Checks that an upload is a real image and resizes photos before inference. | `image_validation.py`, `ollama.py` |
| **PyJWT** | Verifies Amazon Cognito login tokens (RS256 signature from the JWKS keys, issuer, audience, expiry). | `services/cognito_auth.py` |
| **httpx** | HTTP client: backend → AI service, AI service → Ollama, backend → Cognito. | `ai_client.py`, `ollama.py` |
| **Ollama** (`ollama/ollama:0.40.21`) | Runs the vision model inside the cluster; no external AI API is called. | `k8s/ollama-deployment.yaml` |
| **Qwen2.5-VL-3B-Instruct** (GGUF Q4_K_M, 3.2 GB) | The vision-language model that describes visible dust and debris in the photo. It gives a *visual* assessment only. | downloaded by `k8s/ollama/ensure-model.sh` |

### Containers

| Tool | What it does in DustTrack | Where |
| --- | --- | --- |
| **Docker** (multi-stage builds) | Packages each service into a small image: a builder stage installs dependencies, a slim runtime stage runs as non-root without build tools. A separate `test` stage (`docker build --target test`, used by `scripts/run-tests.sh` and CI) runs pytest inside the same environment. | `services/*/Dockerfile` |
| **Docker Buildx** | Builds `linux/amd64` images for the EKS nodes, also from a Windows/ARM laptop. | `scripts/eks/push-images.sh` |
| **Docker Compose** | Runs the whole app locally (frontend, backend, AI service, Ollama) with one command and no AWS. | `docker-compose.yml` |

### AWS services

| Service | What it does in DustTrack |
| --- | --- |
| **Amazon EKS** | Managed Kubernetes control plane (API server, etcd, scheduler) run by AWS across AZs. Version 1.36. |
| **Amazon EC2** (managed node group) | The worker nodes that run the pods: 2 × m7i-flex.large, one per AZ, in private subnets. |
| **Amazon VPC** | Private network over 2 AZs: public subnets (load balancer, NAT gateway) and private subnets (nodes), internet gateway, route tables, flow logs. |
| **NAT gateway** | Lets the private nodes reach the internet outbound (image pulls, model download, Cognito) without being reachable from it. |
| **Amazon ECR** | Stores the 3 application images; tags are immutable and every push is scanned for vulnerabilities. |
| **Elastic Load Balancing (ALB)** | The only public entry point: HTTPS on 443, HTTP redirected to HTTPS, sends traffic straight to the frontend pods. |
| **AWS WAF** | Firewall in front of the ALB: blocks known-bad IPs, common exploits and bad inputs, and rate-limits each IP (2000 requests / 5 min). |
| **AWS Certificate Manager (ACM)** | Holds the TLS certificate used by the ALB (self-signed, because the project has no domain). |
| **Amazon Cognito** | User sign-in: user pool with the `inspector` and `supervisor` groups; issues the tokens the backend verifies. |
| **AWS Secrets Manager** | Stores the app's secrets (JWT secret, Cognito IDs); never in Git or in images. |
| **AWS KMS** | Customer-managed encryption keys for Kubernetes secrets, Secrets Manager, EFS, logs, CloudTrail and the SNS alarm topic. |
| **Amazon EFS** | Shared file storage for the photos: the backend writes them, the AI service reads them (ReadWriteMany). |
| **Amazon EBS** (gp3) | Block disks: the SQLite database (5 GiB), the AI model (20 GiB), and the node root volumes. Encrypted. |
| **AWS IAM** | Roles and least-privilege policies: node role, **IRSA** roles for each controller, and the **OIDC** role GitHub Actions uses (no stored keys). |
| **Amazon CloudWatch** | Container Insights metrics and logs, a dashboard (nodes, pods, ALB traffic and errors, AI latency), and 8 alarms. |
| **Amazon SNS** | Sends alarm notifications by e-mail. |
| **AWS CloudTrail** | Audit log of every AWS API call (who did what), stored encrypted in S3. |
| **AWS Budgets** | E-mails at 50 %, 80 % and 100 % of a USD 50/month budget. |
| **Amazon S3** | Holds the Terraform state (encrypted, versioned, with locking) and the CloudTrail logs. |

### Kubernetes

| Tool / object | What it does in DustTrack | Where |
| --- | --- | --- |
| **kubectl** | Command-line tool used to deploy, inspect, roll out and roll back. | `scripts/eks/*.sh` |
| **Kustomize** | Combines all manifests and sets the ECR image names and tags for each deployment. | `k8s/kustomization.yaml` |
| **Deployment / ReplicaSet / Pod** | Run the 4 workloads; a Deployment does rolling updates (`maxSurge 1`, `maxUnavailable 0`) and `kubectl rollout undo` rolls back. | `k8s/*-deployment.yaml` |
| **Service** (ClusterIP) | Stable internal names (`backend`, `ai-service`, `ollama-inference`) so pods find each other; none is public. | same files |
| **Ingress** | Tells the AWS Load Balancer Controller to build the ALB, HTTPS listener and WAF link for the frontend. | `k8s/ingress.yaml` |
| **HorizontalPodAutoscaler** | Adds frontend (2-6) and AI service (2-4) replicas when CPU passes 60 %, removes them when load drops. | `k8s/hpa.yaml` |
| **Probes** (startup / readiness / liveness) | Readiness keeps traffic away from pods that are not ready; liveness restarts stuck containers; startup gives Ollama time to load the model. | every Deployment |
| **PodDisruptionBudget** | Keeps at least 1 frontend and 1 AI pod during node maintenance. | `k8s/guardrails.yaml` |
| **NetworkPolicy** | Firewall between pods: deny everything, then allow only frontend → backend → AI service → Ollama (+ DNS, Cognito, model download). | `k8s/networkpolicies.yaml` |
| **ResourceQuota / LimitRange** | Caps how much CPU, memory and storage the namespace can use, and sets defaults. | `k8s/guardrails.yaml` |
| **PersistentVolumeClaim / StorageClass** | Ask for EBS (gp3) and EFS storage; the CSI drivers create the actual volumes. | `k8s/*-pvc.yaml` |
| **Pod Security Admission** | Namespace rule that rejects privileged pods (`baseline` enforced, `restricted` audited). | Terraform `platform` module |
| **Helm** | Installs the two controllers below, from Terraform. | `infra/eks/modules/platform` |
| **AWS Load Balancer Controller** | Watches the Ingress and creates/updates the ALB and its target group; the pod readiness gate makes rollouts lossless. | Helm chart 3.7.1 |
| **External Secrets Operator** | Copies the secret from AWS Secrets Manager into a Kubernetes Secret, using its own IRSA role. | Helm chart 2.15.0, `k8s/external-secrets.yaml` |
| **EKS add-ons** | VPC CNI (pod IPs from the VPC), CoreDNS, kube-proxy, Pod Identity agent, **metrics-server** (CPU numbers for the HPA), EBS and EFS CSI drivers, CloudWatch Observability (Container Insights agent + Fluent Bit logs). | Terraform `cluster` module |

### Infrastructure as Code

| Tool | What it does in DustTrack | Where |
| --- | --- | --- |
| **Terraform** (≥ 1.10, AWS provider 5.x) | Creates and destroys the whole AWS platform (152 resources) from code, in 13 modules. | `infra/eks/` |
| **terraform-aws-modules** (vpc 5.21, eks 20.37, iam 5.60) | Well-tested community modules for the VPC, the EKS cluster and the IRSA roles. | `modules/network`, `modules/cluster` |
| **Helm, Kubernetes, TLS, Random providers** | Let Terraform install Helm charts, create namespaces/RBAC, generate the self-signed certificate and passwords. | `infra/eks/versions.tf` |
| **S3 backend with lock file** | Keeps Terraform state remote, encrypted, versioned and locked against parallel runs. | `infra/eks/versions.tf` |
| **Bash scripts** | One command each: `up.sh` (create), `push-images.sh`, `deploy.sh`, `evidence.sh` (record demos), `ese-demo.sh` (snapshot), `down.sh` (destroy + check). | `scripts/eks/` |
| **AWS CLI** | Used by the scripts for kubeconfig, ECR login and the evidence and clean-up checks. | `scripts/eks/` |

### CI/CD, testing and security scanning

| Tool | What it does in DustTrack | Where |
| --- | --- | --- |
| **GitHub Actions** | The CI/CD pipeline: test → scan → build → push to ECR → rolling deploy → smoke test → automatic rollback on failure. | `.github/workflows/pipeline.yml` |
| **GitHub OIDC** | Lets the pipeline get short-lived AWS credentials; no AWS keys are stored in GitHub. | `infra/eks/modules/cicd` |
| **GitHub Environments** | `eks-dev` environment with a required reviewer: a person approves each deployment. | repo settings |
| **pytest** | Unit and integration tests for the backend and AI service. | `services/*/tests`, `tests/integration` |
| **Trivy** | Scans for leaked secrets, vulnerable dependencies and image vulnerabilities; blocks images with fixable CRITICAL issues; generates the SBOM (CycloneDX). | pipeline |
| **Checkov** | Scans Terraform and Kubernetes manifests for insecure settings. | pipeline, `infra.yml` |
| **kubeconform** | Checks every manifest against the Kubernetes schema. | `scripts/run-tests.sh` |
| **Manifest validator** (own script, 102 checks) | Project rules: no public Services, probes and limits everywhere, NetworkPolicies present, HTTPS on the Ingress, and so on. | `tests/k8s/validate_manifests.py` |
| **End-to-end tests** | Local smoke test (28 checks) and the live EKS test (22 checks: Cognito, 401/403, upload, AI result, review). | `tests/e2e/` |
| **actionlint, ShellCheck** | Lint the workflow files and the shell scripts. | local / CI |
| **Dependabot** | Opens pull requests when actions, base images, pip, npm or Terraform versions have updates. | `.github/dependabot.yml` |
| **Git** | Version control: feature branch `dusttrack-eks-deployment`, conventional commit messages. | |

## Run it locally (no AWS needed)

Needs Docker with Compose v2 and about 8 GB of memory for Docker.

```bash
docker compose up --build -d --wait   # first run downloads the model (~3.2 GB) once
# open http://localhost:8080   ·   API docs: http://localhost:8080/api/docs
docker compose down                   # stop (data and model are kept)
```

Sign in as `inspector1` / `inspector-demo` or `supervisor1` / `supervisor-demo` (change them in `.env`).

Tests (all run in Docker):

```bash
sh scripts/run-tests.sh            # unit + integration tests, frontend build, Compose and K8s validation
python tests/e2e/smoke_test.py     # 28 end-to-end checks incl. one real AI inference
```

Guide and troubleshooting: [docs/LOCAL_SETUP.md](docs/LOCAL_SETUP.md)

## Deploy to AWS

```bash
cp infra/eks/terraform.tfvars.example infra/eks/terraform.tfvars   # region, your IP, alert e-mail
scripts/eks/up.sh                                # Terraform builds everything        (~20 min)
IMAGE_TAG=1.2.0 scripts/eks/push-images.sh       # build + push the 3 images to ECR   (~5 min)
IMAGE_TAG=1.2.0 scripts/eks/deploy.sh            # deploy, prints the HTTPS URL       (~10 min)

scripts/eks/evidence.sh all                      # record rollout, rollback, self-heal, crash, HPA
scripts/eks/down.sh                              # destroy everything + clean-up check
```

After the one-time GitHub setup, every push to `main` or `dusttrack-eks-deployment` builds and deploys by itself. Full guide: [docs/EKS_DEPLOYMENT.md](docs/EKS_DEPLOYMENT.md)

**Cost:** about **USD 0.48/hour** (~$11.5/day) while running, $0 when destroyed ([estimate](docs/AWS_COST_ESTIMATE.md)). An AWS Budget e-mails you at 50/80/100 %.

## What was proven on the live cluster

Recorded twice on 2026-12-11 with `scripts/eks/evidence.sh`, probing the public URL every 0.5 s: on the first build (then destroyed)
and on a full redeployment from zero ([report](docs/LIVE_DEPLOYMENT_REPORT.md), [evidence](docs/evidence/README.md)):

| Scenario | First build | Redeployment |
| --- | --- | --- |
| Rolling update (`maxSurge 1`, `maxUnavailable 0`) | 32/32 requests OK | 18/18 requests OK |
| Rollback with `kubectl rollout undo` | 23/23 requests OK | 42/42 requests OK |
| Failed deploy (image tag missing) → old pods keep serving → undo | - | 66/68 OK (2 lost before reaching the ALB, see report) |
| Self-healing (pod deleted) | 15/15 requests OK | 17/17 requests OK |
| Crash (PID 1 killed) | restart 0 → 1 | restart 0 → 1; alarm fired and e-mailed |
| HPA under load | 2 → 5 in ~2 min, back to 2 | 2 → 5 in ~1 min, back to 2 in ~4 min |
| End to end | sign-in → upload → AI result | 22/22 checks: Cognito RS256 tokens, 401 × 3, 403 × 2, AI result, priority 75, supervisor review |
| Terraform | 152 destroyed, leftovers checked | 152 created; afterwards `plan` = no changes |

Zero-downtime rollouts needed four things: the ALB pod readiness gate, a `preStop` drain, a short deregistration delay, and replicas spread across nodes per revision.

## Security highlights

- **No long-lived keys anywhere:** CI uses GitHub OIDC; pods use IRSA; nothing secret is in Git or in images.
- **Identity:** Amazon Cognito (no self sign-up, strong password policy, optional MFA); every request's token is verified (signature, issuer, audience, expiry), and roles come from Cognito groups.
- **Network:** private worker nodes; default-deny ingress *and* egress; each service may call only its next hop.
- **Edge and encryption:** WAF (IP reputation, common exploits, rate limit), TLS 1.2/1.3, KMS for EKS secrets, Secrets Manager, EFS, logs and CloudTrail.
- **Workloads:** non-root containers, dropped capabilities, read-only root filesystems, Pod Security Admission, resource quotas.
- **Supply chain:** actions pinned to commit SHAs, Trivy blocks critical CVEs, Checkov on Terraform and manifests, Dependabot.

Trade-offs that were accepted, and why: [docs/UC07_SUBMISSION.md §7](docs/UC07_SUBMISSION.md#7-security-summary)

## Honest limits

- **AI is slow on EKS (~2-3 min per photo).** The AWS account allows only Free Tier instances (1 physical core), so inference runs on CPU. A GPU node would take seconds. Measured breakdown in [D20](docs/DEVELOPMENT_DECISIONS.md).
- **Backend and Ollama run as single replicas** (SQLite single writer, one model volume). The next step is DynamoDB/RDS + S3; the code already has the adapter interfaces.
- **Self-signed certificate** (no domain name), so the browser shows a warning.

## Repository layout

```
services/      frontend · backend · ai-service   (each with Dockerfile and tests)
k8s/           Kubernetes manifests (Kustomize) incl. HPA, PDB, NetworkPolicies, Ingress
infra/eks/     Terraform: 13 modules (network, cluster, cognito, waf, monitoring, governance, ...)
scripts/eks/   up · push-images · deploy · demo · evidence · down
.github/       pipeline (CI/CD) · rollback · infra checks · Dependabot
tests/         end-to-end, integration and manifest validation
docs/          guides, decisions, UC07 submission, recorded evidence
```

## Documentation

| Doc | Read it for |
| --- | --- |
| [UC07_SUBMISSION.md](docs/UC07_SUBMISSION.md) | Rubric mapping, architecture, Well-Architected, cost, security, demo script, viva notes |
| [UC07_RUBRIC_MAPPING.md](docs/UC07_RUBRIC_MAPPING.md) · [ESE_UC07_GAP_ANALYSIS.md](docs/ESE_UC07_GAP_ANALYSIS.md) | Per criterion: what, why, where, how to demonstrate, evidence; audit with status of every item |
| [LIVE_DEPLOYMENT_PLAN.md](docs/LIVE_DEPLOYMENT_PLAN.md) · [LIVE_DEPLOYMENT_REPORT.md](docs/LIVE_DEPLOYMENT_REPORT.md) | Pre-deployment audit and plan; what the live rebuild actually showed |
| [OPERATIONS_RUNBOOK.md](docs/OPERATIONS_RUNBOOK.md) · [AWS_COST_ESTIMATE.md](docs/AWS_COST_ESTIMATE.md) | Incident procedures; cost estimate with assumptions |
| [UC07_VIVA_PREPARATION.md](docs/UC07_VIVA_PREPARATION.md) · [evidence/](docs/evidence/README.md) | 40 viva questions with answers; recorded evidence by rubric criterion |
| [EKS_DEPLOYMENT.md](docs/EKS_DEPLOYMENT.md) | Step-by-step AWS deployment and CI/CD setup |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Services, workflow, data model, security model |
| [DEVELOPMENT_DECISIONS.md](docs/DEVELOPMENT_DECISIONS.md) | Every decision with alternatives and reasons (D1–D20) |
| [API_DOCUMENTATION.md](docs/API_DOCUMENTATION.md) | REST API reference |
| [AI_INTEGRATION.md](docs/AI_INTEGRATION.md) · [AI_INFERENCE_ARCHITECTURE.md](docs/AI_INFERENCE_ARCHITECTURE.md) | Prompt, output schema, model lifecycle |
| [LOCAL_SETUP.md](docs/LOCAL_SETUP.md) · [DOCKER_GUIDE.md](docs/DOCKER_GUIDE.md) | Running and building locally |

---

## Author

**Parth Pathak**: Cloud & DevOps Engineer · B.Tech IT, KIET Group of Institutions (2024–28)
4× AWS Certified · CKAD (Certified Kubernetes Application Developer) · Terraform · Docker · Linux

I like building, automating and deploying cloud infrastructure, then breaking it and fixing it again. DustTrack is that idea end to end: a real app, real infrastructure as code, a real pipeline, and evidence that it holds up under change and load.

[LinkedIn](https://www.linkedin.com/in/parth-pathak-741556217)
