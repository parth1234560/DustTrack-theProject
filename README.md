# DustTrack

**Road-dust inspection and cleaning-priority management, built as three containerised microservices plus a self-hosted vision model.**

Municipal inspectors photograph road segments. A self-hosted vision-language model (Qwen2.5-VL-3B-Instruct, Q4_K_M, served by Ollama) gives a *visual* assessment of visible dust and debris. A transparent business rule turns that assessment into a 0–100 cleaning priority, and supervisors review, confirm and prioritise.

> **Project phase:** UC07 *Microservice Deployment on Amazon EKS*. The application, its three container images and a four-container Docker Compose environment (frontend, backend, AI service, Ollama) are implemented and tested locally. The images are published to Amazon ECR. The EKS platform (Terraform), Kubernetes manifests, CI/CD pipeline and operator scripts are written and validated offline; **the EKS cluster has not been created yet.** See [docs/UC07_SUBMISSION.md](docs/UC07_SUBMISSION.md) and [docs/EKS_DEPLOYMENT.md](docs/EKS_DEPLOYMENT.md).

---

## 1. Problem statement

Road dust resuspended by traffic is a major and visible part of urban particulate pollution. Cleaning crews are limited, so cities need to know **which roads to clean first**. Today that is decided from ad-hoc complaints and manual site visits.

DustTrack gives inspectors a fast photo-based reporting flow and gives supervisors a ranked, explainable worklist.

**What DustTrack does *not* claim:** a photograph cannot measure PM2.5, PM10 or air quality. The AI output is a *visual assessment* of visible dust and debris. The UI and API state this explicitly, and every assessment requires supervisor review.

## 2. Features

| Role | Implemented and tested in Phase 1 |
| --- | --- |
| **Inspector** | Sign in · browse and search 8 seeded road segments · select a road · upload or take a photo (large photos are resized in the browser) · optional dust estimate, GPS and notes · live progress (upload → AI analysis → result) · view the AI assessment and priority · inspection history · retry a failed assessment |
| **Supervisor** | Dashboard statistics (totals, status, severity and priority distribution, awaiting review, top-priority roads) · full inspection history · filter by severity, status and priority category · sort by priority or date · view the photo, AI observations, recommendation and priority factor breakdown · confirm or override severity (review recalculates priority) |
| **Platform** | Role-based access control · image validation by content, not extension · inspections are never lost (`FAILED` + retry, recovery of interrupted processing) · structured JSON logs · health endpoints · OpenAPI/Swagger · persistent volumes |

Screenshots from the automated browser check (`tests/e2e/ui_check.mjs`). The images are from the real running four-container stack, with assessments produced by Qwen2.5-VL through Ollama:

| Inspector | Supervisor |
| --- | --- |
| ![Inspector workspace](docs/screenshots/02-inspector-result.png) | ![Supervisor dashboard](docs/screenshots/04-supervisor-dashboard.png) |
| ![Inspection detail](docs/screenshots/05-inspection-detail.png) | ![Mobile layout](docs/screenshots/03-inspector-mobile.png) |

## 3. Architecture: three services plus Ollama

```
Browser ──► frontend (React + Nginx, :8080 — the only published port)
              │  /        static React app
              │  /api/*   reverse proxy
              ▼
            backend (FastAPI, :8000)  ── SQLite volume (records) + uploads volume (photos)
              │  POST /internal/v1/assess   (internal network only)
              ▼
            ai-service (FastAPI, :8001) ── reads photos from uploads volume (read-only)
              │  POST /api/chat   (internal "inference" network only)
              ▼
            ollama (official ollama/ollama image, :11434) ── ollama-models volume
                   model qwen2.5vl:3b-q4_K_M  (pulled once, kept in the volume)
```

On EKS the same AI image reaches Ollama at `http://ollama-inference:11434` (a ClusterIP Service). Only `OLLAMA_BASE_URL` differs.

| Image | Responsibility | Never does |
| --- | --- | --- |
| `dusttrack-frontend` | UI for both roles; serves static files; proxies `/api` | Touch the DB, call the AI service or Ollama, hold credentials |
| `dusttrack-backend` | Auth, validation, uploads, inspection workflow, AI orchestration, priority, dashboard | Call Ollama directly |
| `dusttrack-ai` | Image retrieval, prompt, Ollama `/api/chat` call with a JSON-schema `format`, response validation, error mapping | Store data, accept traffic from the browser, or contain model weights or the Ollama binary |
| `ollama/ollama` (official, unmodified) | Serves the model; an entrypoint script pulls the model only if it is missing | Accept traffic from anything but the AI service |

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## 4. Technology stack

| Layer | Technology |
| --- | --- |
| Frontend | React 19, Vite 8, plain CSS (responsive), Nginx 1.29 (unprivileged) |
| Backend | Python 3.13, FastAPI, Pydantic v2, SQLite (WAL), Pillow (image validation), PyJWT, httpx |
| AI service | Python 3.13, FastAPI, httpx → Ollama `/api/chat` |
| Model | Qwen2.5-VL-3B-Instruct, GGUF Q4_K_M (`qwen2.5vl:3b-q4_K_M`, about 3.2 GB) on the official Ollama image |
| Containers | Multi-stage Dockerfiles, non-root users, Docker Compose v2 |
| AWS / Kubernetes | Terraform (EKS, VPC, ECR, IAM/IRSA, KMS, EFS, Secrets Manager, ACM, CloudWatch), Kubernetes manifests with Kustomize, kubectl, Helm (cluster add-ons only), External Secrets, AWS Load Balancer Controller |
| CI/CD and security | GitHub Actions with OIDC, Trivy, Checkov, kubeconform, actionlint |
| Tests | Pytest + FastAPI TestClient, `httpx.MockTransport`, stdlib end-to-end smoke test, headless-browser UI check, kubeconform and an offline manifest validator |

## 5. API communication flow

1. Inspector selects a segment: `GET /api/segments`.
2. `POST /api/inspections/upload-url` returns an upload slot (locally, `PUT /api/uploads/{id}`; in AWS, a presigned S3 URL).
3. The browser `PUT`s the image bytes. The backend checks magic bytes, decodes the image, enforces size limits and stores it under a server-generated key.
4. `POST /api/inspections` creates the inspection (`PENDING`) and returns **202**.
5. A background task sets `PROCESSING` and calls the AI service with the image *reference*.
6. The AI service reads the image, sends it to Ollama (Qwen2.5-VL) with a JSON schema as the output format, validates the JSON and returns a structured assessment. If Ollama is unreachable, the model is not ready or the call times out, the error is reported (`OLLAMA_UNAVAILABLE`, `OLLAMA_MODEL_NOT_READY`, `OLLAMA_TIMEOUT`); there is no fallback and no fake result.
7. The backend re-validates the response and stores it as `COMPLETED`. Any failure is stored as `FAILED` with a code, and the record and photo are preserved.
8. The backend computes the 0–100 priority. The frontend polls `GET /api/inspections/{id}` and shows the result.

Full reference: [docs/API_DOCUMENTATION.md](docs/API_DOCUMENTATION.md). Interactive docs at <http://localhost:8080/api/docs>.

## 6. Run it locally (Docker)

Requires Docker Desktop or Docker Engine with Compose v2, and about 8 GB of memory for Docker (the model needs about 4–6 GB while loaded). **No AWS account and no locally installed Ollama are needed.**

```bash
docker compose up --build -d --wait   # first run: builds 3 images and downloads the model (~3.2 GB) once
# open http://localhost:8080
docker compose down                   # stop (data and the model are kept in named volumes)
docker compose down -v                # stop and delete all local data, including the downloaded model
```

`--wait` returns only after Ollama reports the model present (`ollama show`), so the first start takes as long as the download. Later starts find the model in the `ollama-models` volume and do not download it again.

| Demo account | Password (dev default, change in `.env`) | Role |
| --- | --- | --- |
| `inspector1` | `inspector-demo` | Inspector |
| `supervisor1` | `supervisor-demo` | Supervisor |

Step-by-step guide and troubleshooting: [docs/LOCAL_SETUP.md](docs/LOCAL_SETUP.md). Image details: [docs/DOCKER_GUIDE.md](docs/DOCKER_GUIDE.md).

## 7. Environment variables

All settings are optional. Copy `.env.example` to `.env` to override them. The most important ones:

| Variable | Default | Purpose |
| --- | --- | --- |
| `FRONTEND_PORT` | `8080` | Host port for the UI |
| `AI_PROVIDER` | `ollama` | The only supported value |
| `OLLAMA_BASE_URL` | `http://ollama:11434` | Compose service name; on EKS `http://ollama-inference:11434` |
| `OLLAMA_MODEL` | `qwen2.5vl:3b-q4_K_M` | Qwen2.5-VL-3B-Instruct, Q4_K_M |
| `OLLAMA_TIMEOUT_SECONDS` / `OLLAMA_TOTAL_DEADLINE_SECONDS` | `240` / `280` | Per-request read timeout and overall deadline for CPU inference |
| `OLLAMA_MEMORY` / `OLLAMA_CPUS` | `6g` / `6` | Resource limits for the Ollama container |
| `AUTH_MODE` | `local` | `local` (Compose) or `cognito` (EKS; needs `COGNITO_USER_POOL_ID`, `COGNITO_CLIENT_ID`) |
| `AUTH_SECRET` | random per start | Token signing key for the local auth adapter |
| `DEMO_INSPECTOR_PASSWORD` / `DEMO_SUPERVISOR_PASSWORD` | `inspector-demo` / `supervisor-demo` | Local demo accounts |
| `INTERNAL_API_TOKEN` | empty | Optional shared secret, backend → AI service |
| `AI_SERVICE_TIMEOUT_SECONDS` | `300` | Backend → AI request timeout (above the AI service's own deadline) |

The complete list per service is in [docs/LOCAL_SETUP.md](docs/LOCAL_SETUP.md#environment-variables).

## 8. AI inference: Ollama + Qwen2.5-VL only

The AI service has exactly one provider, Ollama. The earlier mock, Amazon Bedrock and OpenRouter providers were removed (see [docs/DEVELOPMENT_DECISIONS.md](docs/DEVELOPMENT_DECISIONS.md)).

- **Model initialisation:** the Ollama container runs [k8s/ollama/ensure-model.sh](k8s/ollama/ensure-model.sh). It starts the server, waits for the API, checks for the model with `ollama show`, pulls it only if missing (with retries) and verifies it. The Compose health check (`ollama show`) gates the AI service. On EKS the same script runs as an initContainer.
- **Readiness:** the AI service exposes `/health` (liveness) and `/ready` (Ollama reachable and model present).
- **Output:** Ollama structured outputs (a JSON schema) plus server-side validation and a PM2.5/PM10 claim filter. Results are labelled `provider: "ollama"`, `simulated: false`, with the model name.
- **Failures:** recorded as `FAILED` with a reason and retryable; never replaced by a fake result.

Details: [docs/AI_INFERENCE_ARCHITECTURE.md](docs/AI_INFERENCE_ARCHITECTURE.md). Prompt and output schema: [docs/AI_INTEGRATION.md](docs/AI_INTEGRATION.md).

## 9. Testing

```bash
sh scripts/run-tests.sh                 # backend + AI + integration tests, frontend build, Compose + K8s validation (all in Docker)
docker compose up -d --build --wait
python tests/e2e/smoke_test.py          # 28 end-to-end API checks through Nginx, including one real Ollama inference
node tests/e2e/ui_check.mjs             # 10 browser checks in headless Chrome/Edge + screenshots
```

| Suite | Count | What it covers |
| --- | --- | --- |
| Backend (`services/backend/tests`) | 61 | Auth and roles (incl. clock-skew tolerance), segments, upload validation, inspection lifecycle, AI failure → `FAILED`, retry, invalid or non-Ollama AI payloads, review, filters, dashboard, priority formula, AI client error mapping, persistence, stale recovery |
| AI service (`services/ai-service/tests`) | 51 | Request validation, path-traversal protection, internal token, model-output parsing and PM2.5 filter, Ollama request shape and structured output, repair and truncation, connection/timeout/404/5xx mapping, deadline, log hygiene, `/health` and `/ready` |
| Integration (`tests/integration`) | 5 | Real backend app ↔ real AI app ↔ mocked Ollama HTTP: full flow, exact photo bytes reach Ollama, wrong token, Ollama down → `FAILED` → retry succeeds, model not pulled yet |
| Kubernetes (`tests/k8s` + kubeconform) | 74 + 23 | Offline: selectors, ports, references, resources, probes, init container, ClusterIP-only, NetworkPolicies, pinned versions; schema validation against Kubernetes 1.32 |
| E2E smoke (`tests/e2e/smoke_test.py`) | 28 | Full stack via Nginx with a **real** Qwen2.5-VL assessment; plus `--check <id>` for persistence after restart (5 checks) |
| UI (`tests/e2e/ui_check.mjs`) | 10 | Real browser: login, upload, real AI result labelled Qwen2.5-VL, mobile layout, dashboard, filter, detail, review, zero console errors |

The unit and integration suites do not need Ollama (it is replaced by `httpx.MockTransport`). The E2E and UI checks use the real model. On CPU, one assessment took 87–100 s in testing, including loading the model into memory. An optional live test (`services/ai-service/tests_live`) runs one real inference with `RUN_OLLAMA_LIVE=1`.

## 10. Repository layout

```
services/
  frontend/      React app, Nginx config, Dockerfile
  backend/       dusttrack_backend/{core,models,schemas,repositories,services,routes}, tests/, Dockerfile
  ai-service/    dusttrack_ai/ (ollama, providers, prompt, schemas, config), tests/, tests_live/, Dockerfile
k8s/             Kubernetes manifests: Deployments, Services, PVCs, HPA, Ingress, NetworkPolicies,
                 ExternalSecret, ConfigMap, ollama/ensure-model.sh (model init, shared with Compose)
infra/eks/       Terraform for the AWS platform (modules: network, ecr, cicd, kms, secrets, cluster,
                 storage, tls, platform, monitoring)
scripts/eks/     up.sh, deploy.sh, render.sh, demo.sh, evidence.sh, down.sh
.github/workflows/  pipeline.yml (CI/CD), rollback.yml, infra.yml (+ legacy terraform.yml)
docker-compose.yml, .env.example, .dockerignore
tests/integration/, tests/e2e/, tests/k8s/validate_manifests.py, scripts/run-tests.sh
docs/            Audit, architecture, API, setup, AI inference, Docker, EKS, decisions, implementation report
backend/, frontend/, infra/terraform/   Legacy serverless MVP (kept for reference, untouched)
```

## 11. AWS EKS deployment (UC07)

| UC07 requirement | Implementation | Status |
| --- | --- | --- |
| EKS cluster + managed node group | Terraform `infra/eks` (13 modules; EKS 1.36, 2 × m7i-flex.large, 2 AZs) | **Live** in ap-south-1 |
| Images in ECR | `dusttrack-{frontend,backend,ai}:1.0.0`–`1.2.0` (immutable); pipeline pushes `sha-<commit>` | **Pushed** |
| Deployment / Service / Ingress | `k8s/`; HTTPS ALB Ingress (WAF) for the frontend only | **Deployed**, verified end to end |
| Sign-in | Amazon Cognito user pool (groups = roles) | **Live** |
| HPA and probes | HPA for frontend and ai-service; probes on every container; PDBs | **Verified**: 2 → 5 → 2 replicas (`docs/evidence/`) |
| Rolling update and rollback | `scripts/eks/demo.sh rollout|rollback`; pipeline auto-rollback; `rollback.yml` | **Verified** with zero failed requests (`docs/evidence/`) |
| Monitoring | Container Insights, dashboard, alarms → SNS e-mail | **Live** |
| Governance | CloudTrail (validated, KMS), AWS Budget alerts | **Live** |

```bash
scripts/eks/up.sh            # Terraform (~20 min, billing starts)
scripts/eks/deploy.sh        # app onto the cluster
scripts/eks/demo.sh ...      # rollout, rollback, HPA, self-healing
scripts/eks/evidence.sh all  # record all demos into docs/evidence/
scripts/eks/down.sh          # destroy everything + clean-up evidence
```

Approximate cost while running: USD 0.65 per hour. Details, architecture diagram, rubric mapping and demo runbook: [docs/UC07_SUBMISSION.md](docs/UC07_SUBMISSION.md).

## 12. Documentation

- [docs/UC07_SUBMISSION.md](docs/UC07_SUBMISSION.md): **UC07 submission**: architecture, Well-Architected, rubric evidence, cost, demo runbook
- [docs/PROJECT_AUDIT.md](docs/PROJECT_AUDIT.md): audit of the original repository
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): services, data model, workflow, security
- [docs/API_DOCUMENTATION.md](docs/API_DOCUMENTATION.md): REST reference
- [docs/LOCAL_SETUP.md](docs/LOCAL_SETUP.md): setup, configuration, troubleshooting
- [docs/AI_INFERENCE_ARCHITECTURE.md](docs/AI_INFERENCE_ARCHITECTURE.md): Ollama + Qwen2.5-VL, model initialisation, storage, request lifecycle
- [docs/AI_INTEGRATION.md](docs/AI_INTEGRATION.md): prompt, output schema, validation, error mapping
- [docs/EKS_DEPLOYMENT.md](docs/EKS_DEPLOYMENT.md): Terraform, deploy, CI/CD setup, demos, tear-down
- [docs/DOCKER_GUIDE.md](docs/DOCKER_GUIDE.md): images, Compose, hardening
- [docs/DEVELOPMENT_DECISIONS.md](docs/DEVELOPMENT_DECISIONS.md): why things are the way they are
- [docs/IMPLEMENTATION_REPORT.md](docs/IMPLEMENTATION_REPORT.md): implementation report and test results
- [docs/legacy/](docs/legacy/): the original serverless MVP README
