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
| **Proven live** | Rolling update, rollback and self-healing with **0 failed requests**; HPA scaled 2 → 5 → 2 ([evidence](docs/evidence/)) |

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

## Tech stack

| Layer | Tools |
| --- | --- |
| Frontend | React 19, Vite, Nginx (unprivileged) |
| Backend / AI | Python 3.13, FastAPI, Pydantic v2, SQLite, Pillow, PyJWT |
| Model | Qwen2.5-VL-3B-Instruct, GGUF Q4_K_M, on the official `ollama/ollama` image |
| Containers | Multi-stage Dockerfiles, non-root, Docker Compose |
| AWS | EKS, EC2, VPC, ECR, ALB, WAF, Cognito, Secrets Manager, KMS, EFS, EBS, ACM, CloudWatch, SNS, CloudTrail, Budgets, IAM (OIDC + IRSA) |
| Kubernetes | Kustomize, HPA, PDB, NetworkPolicy, Pod Security Admission, AWS Load Balancer Controller, External Secrets (Helm) |
| CI/CD and quality | GitHub Actions, Trivy, Checkov, kubeconform, actionlint, pytest, Dependabot |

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

**Cost:** about **USD 0.43/hour** (~$10/day) while running, $0 when destroyed. An AWS Budget e-mails you at 50/80/100 %.

## What was proven on the live cluster

Recorded on 2026-12-11 with `scripts/eks/evidence.sh`, probing the public URL every 0.5 s ([full output](docs/evidence/)):

| Scenario | Result |
| --- | --- |
| Rolling update (`maxSurge 1`, `maxUnavailable 0`) | 32/32 requests OK |
| Rollback with `kubectl rollout undo` | 23/23 requests OK |
| Self-healing (pod deleted) | 15/15 requests OK |
| Crash (PID 1 killed) | Restarted automatically, alarm watches restarts |
| HPA under load | 2 → 5 replicas in ~2 min, back to 2 after the load |
| End to end | Cognito sign-in → upload → AI result on EKS; wrong password 401, wrong role 403 |
| Clean-up | 152 resources destroyed, leftovers checked |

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

- **AI is slow on EKS (~2 min per photo).** The AWS account allows only Free Tier instances (1 physical core), so inference runs on CPU. A GPU node would take seconds. Measured breakdown in [D20](docs/DEVELOPMENT_DECISIONS.md).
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
