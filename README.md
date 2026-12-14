<div align="center">

# DustTrack

**Photograph a road. Get an AI dust assessment. Know which street to clean first.**

Three microservices and a self-hosted vision model on Amazon EKS,<br/>built with Terraform and delivered by GitHub Actions and Argo CD.

[![CI/CD](https://github.com/parth1234560/DustTrack-theProject/actions/workflows/pipeline.yml/badge.svg?branch=dusttrack-eks-deployment)](https://github.com/parth1234560/DustTrack-theProject/actions/workflows/pipeline.yml)
![Amazon EKS 1.36](https://img.shields.io/badge/Amazon_EKS-1.36-FF9900)
![Terraform](https://img.shields.io/badge/Terraform-15_modules-7B42BC?logo=terraform&logoColor=white)
![Argo CD](https://img.shields.io/badge/Argo_CD-GitOps-EF7B4D?logo=argo&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Python_3.13-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-19-20232A?logo=react&logoColor=61DAFB)

[How it works](#how-it-works) · [Architecture](#architecture) · [Delivery](#delivery) · [Run it](#run-it) · [Test results](#test-results) · [Full report](docs/report.md)

<img src="docs/screenshots/09-supervisor-live.png" alt="Supervisor dashboard with inspection counts, dust severity, top priority roads and the road list" width="900"/>

</div>

## Why DustTrack

Road dust is usually judged by eye, and roads are cleaned by habit or by complaint. DustTrack gives cleaning teams a ranked list, with a visible reason for each position:

- **Inspectors** upload a road photo from a phone or laptop.
- **A vision model** (Qwen2.5-VL-3B, running inside the cluster) describes the visible dust and rates it LOW, MEDIUM or HIGH.
- **A fixed rule, not the AI,** turns that rating into a cleaning priority from 0 to 100.
- **Supervisors** confirm or correct the rating. Their decision always wins.

> [!IMPORTANT]
> DustTrack rates *visible* dust only. A photo cannot measure PM2.5 or AQI, so the service removes any such claim from the model's answer.

## The app

| Inspector: choose a road, upload a photo | Supervisor: assessment, review and score |
| --- | --- |
| ![Inspector workspace with the road list and the new inspection form](docs/screenshots/10-inspector-live.png) | ![Inspection detail with the AI assessment, the supervisor review and the priority breakdown](docs/screenshots/05-inspection-detail.png) |

The inspection on the right uses a generated test image. The AI rated it Low, the supervisor changed it to High, and the priority was recalculated to 85.

## How it works

![Inspection workflow from road photo to cleaning priority](docs/images/inspection-workflow.png)

The API replies at once and the AI works in the background, for about 2–3 minutes per photo on CPU. If the AI fails, the inspection is marked `FAILED` and can be retried. The app never shows an invented result.

### The priority score

| Part | Points |
| --- | --- |
| Dust severity | LOW 10 · MEDIUM 35 · HIGH 60 |
| Low AI confidence, not yet reviewed | severity points × 0.75 |
| Road type | local 5 · collector 15 · arterial 25 |
| Waiting time | +2 per day, up to 15 |

A score of **65 or more is HIGH** and **35 or more is MEDIUM**. For example, HIGH dust on an arterial road scores 60 + 25 = **85** on the first day.

## Architecture

![AWS architecture: WAF and load balancer in front of an EKS cluster, with RDS, EFS, EBS, Cognito and CloudWatch](docs/images/aws-architecture.png)

| Service | Built with | Job | Pods |
| --- | --- | --- | --- |
| [`frontend`](services/frontend) | React 19, Nginx | Serves the app and forwards `/api` | 2–6 |
| [`backend`](services/backend) | FastAPI, PostgreSQL | Sign-in, roles, uploads, inspections, priority | 2–4 |
| [`ai-service`](services/ai-service) | FastAPI | Builds the prompt and validates the model's answer | 2–4 |
| `ollama` | Official image | Runs Qwen2.5-VL-3B (4-bit) on CPU | 1 |

The backend and the AI service are separate because one answers many quick requests while the other works for minutes. If the AI is slow or down, sign-in, history and the dashboard keep working.

**Security in layers**

- **Edge:** AWS WAF and one HTTPS load balancer form the only public entrance to the app.
- **Network:** nodes and database are private, and NetworkPolicies block all pod traffic that is not explicitly allowed.
- **Identity:** Cognito for users, IAM roles for cluster controllers, OIDC for GitHub. No AWS keys are stored in GitHub.
- **Data:** encrypted at rest with KMS; database connections require TLS; secrets come from Secrets Manager.
- **Supply chain:** gitleaks, Trivy and Checkov scans, an SBOM for each image, and immutable image tags.

## Delivery

![CI/CD and GitOps delivery: infrastructure, continuous integration and GitOps deployment](docs/images/cicd-gitops.png)

GitHub Actions builds and scans the images, then commits the new image tag to Git. **Argo CD, inside the cluster, is what deploys it.** If the rollout or the smoke test fails, the pipeline reverts its commit and Argo CD restores the previous version.

| Workflow | Starts | What it does |
| --- | --- | --- |
| [CI/CD](.github/workflows/pipeline.yml) | Push or pull request | Checks, builds, scans and releases. Pull requests run the checks only |
| [Infrastructure](.github/workflows/infra.yml) | By hand; checks also run on push | Checks, creates or destroys the AWS platform |
| [Rollback](.github/workflows/rollback.yml) | By hand | Lists earlier versions or returns to one |
| [HPA test](.github/workflows/hpa-test.yml) | By hand | Loads the pods to show autoscaling |

**Argo CD: the live application, healthy and in sync with Git**

![Argo CD showing the DustTrack application healthy and synced](docs/screenshots/11-argocd-live.png)

| Release pipeline: 4 min 48 s | Platform created from GitHub: 29 min 52 s |
| --- | --- |
| ![Successful CI/CD run](docs/screenshots/13-cicd-run.png) | ![Successful infrastructure run](docs/screenshots/14-infrastructure-run.png) |

## Run it

### On your own machine

The [`local-setup`](https://github.com/parth1234560/DustTrack-theProject/tree/local-setup) branch runs the app with Docker Compose and needs no AWS account. It uses SQLite in place of RDS. Give Docker about 8 GB of memory; the first start downloads a model of about 3.2 GB.

```bash
git clone -b local-setup https://github.com/parth1234560/DustTrack-theProject.git
cd DustTrack-theProject
docker compose up --build -d --wait
```

Open <http://localhost:8080>. The demo accounts are in that branch's README.

### On AWS

> [!WARNING]
> The platform costs about **USD 0.52 per hour** while it exists, even when idle (about USD 383 per month at list prices). Destroy it when you finish.

**First time only:** apply [`infra/bootstrap`](infra/bootstrap) to create the state bucket, the Terraform role and the GitHub sign-in. Then add the [GitHub variables, secrets and environments](docs/report.md#211-create-and-destroy). In your own account, replace the project-specific names, such as the state bucket.

**Create:** go to **Actions → Infrastructure → Run workflow**, choose `create` and type `create dusttrack-dev`. Allow about 30 minutes for the platform and 10 more for the app.

**Check it:**

```bash
aws eks update-kubeconfig --name dusttrack-dev --region ap-south-1
kubectl -n argocd get application dusttrack     # Synced, Healthy
kubectl -n dusttrack get deploy,pods,hpa
kubectl -n dusttrack get ingress                # the website address
```

The certificate is self-signed, so the browser shows a warning.

**Destroy:** run the same workflow with `destroy` and type `destroy dusttrack-dev`. This deletes the photos and the database; a final database snapshot is kept unless you choose `no`.

## Test results

| Test | Result |
| --- | --- |
| Rolling update under constant requests | 18 of 18 succeeded |
| Rollback under constant requests | 42 of 42 succeeded |
| Pod deleted | Replaced automatically; 17 of 17 requests succeeded |
| Broken release | Old pods kept serving; 66 of 68 requests succeeded |
| Autoscaling | Frontend went from 2 to 5 pods and back to 2 |
| Network rules | 3 allowed and 5 blocked paths, all as designed |
| Photo upload to AI result | 22 of 22 checks passed |

These tests ran on 11 December 2026, before the database moved from SQLite to RDS, and not all were repeated afterwards. In a later autoscaling run the nodes were full, so only 3 pods could start. Logs and details are in the [report](docs/report.md#17-tests-and-results).

## Known limits

- **One AI pod on CPU:** it handles one photo at a time. Production needs GPU nodes or a managed model.
- **Fixed node capacity:** there is no node autoscaler, so extra pods can stay pending.
- **AI accuracy has not been measured:** this is why a supervisor reviews the results.
- **Not yet tested:** database failover, and there are no unit tests on this branch.

The report has the [full list](docs/report.md#20-known-limits) with what production would need.

## Repository layout

```text
services/            frontend, backend and ai-service, each with its Dockerfile
charts/dusttrack/    Helm chart that Argo CD deploys
infra/bootstrap/     state bucket and deployment role, applied once
infra/eks/           the AWS platform: 15 Terraform modules
infra/environments/  settings for dev (running) and prod (defined, never deployed)
scripts/             create, destroy, health check and validation scripts
docs/                report, proof of work, diagrams and screenshots
```

## Documentation

- [Proof of work](docs/PROOF_OF_WORK.md): the short version, with evidence
- [Full report](docs/report.md): every design choice, AWS service, problem and cost

## Contributors

[@parth1234560](https://github.com/parth1234560) · [@Krishna13771](https://github.com/Krishna13771) · [@Rishav4510](https://github.com/Rishav4510)

Built for use case UC07, Microservice Deployment on Amazon EKS.
