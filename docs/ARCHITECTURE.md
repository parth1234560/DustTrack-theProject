# DustTrack architecture

**Part A** describes the deployed AWS/EKS system (rubric criteria 1 and 2). **Part B** describes the application inside it.
Design choices with alternatives and reasons: [DESIGN_DECISIONS.md](DESIGN_DECISIONS.md).

# Part A: deployment on Amazon EKS

## A1. Problem and requirements

Road dust is inspected by eye and recorded inconsistently, so cleaning crews have no objective priority. DustTrack lets an inspector
photograph a road segment; a self-hosted vision model describes the visible dust; a documented rule turns it into a 0-100 cleaning
priority; a supervisor reviews it. A photo cannot measure PM2.5, so the AI only assists.

For UC07 the platform team wants to evaluate Kubernetes on AWS:

| Requirement | How it is met |
| --- | --- |
| Containerised microservices on EKS | 3 services + Ollama as 4 Deployments in namespace `dusttrack` |
| Managed node group, created with IaC | Terraform, EKS 1.36, managed node group 2 × m7i-flex.large over 2 AZs |
| Images in ECR | 3 repositories, immutable tags, scan on push |
| Deployment, Service, Ingress | `k8s/`, ALB through the AWS Load Balancer Controller |
| Self-healing | ReplicaSets, startup/readiness/liveness probes, PodDisruptionBudgets |
| Scaling | HPA on frontend (2-6) and AI service (2-4) at 60 % CPU, metrics-server; node group can grow to 3 |
| Rolling update and rollback | `RollingUpdate` (`maxSurge 1`, `maxUnavailable 0`) on stateless workloads; `kubectl rollout undo` |
| Observability | CloudWatch Container Insights, dashboard, alarms → SNS e-mail |
| Security | private nodes, WAF + TLS, IAM least privilege (OIDC, IRSA), Secrets Manager, KMS, NetworkPolicies |

## A2. Architecture diagram

![DustTrack on Amazon EKS](architecture.png)

Source: [architecture.mmd](architecture.mmd) (render: `docker run --rm -v "$PWD/docs:/data" minlag/mermaid-cli:11.4.2 -i /data/architecture.mmd -o /data/architecture.png -w 2400 -s 2 -b white`).
It shows the dev environment as deployed on 2026-12-11: pod placement is the scheduler's current choice and can change.

| Layer | Component | Placement |
| --- | --- | --- |
| Region | ap-south-1 (Mumbai) | |
| Network | VPC `10.40.0.0/16`; public subnets `10.40.200.0/24` (1a), `10.40.201.0/24` (1b); private subnets `10.40.0.0/20` (1a), `10.40.16.0/20` (1b) | 2 AZs |
| Internet access | Internet gateway; **one** NAT gateway with an Elastic IP in 1a (outbound for the private nodes) | public subnet 1a |
| Edge | AWS WAF (IP reputation, known bad inputs, core rule set, rate limit 2000/5 min) → ALB `dusttrack-dev-alb` (HTTPS 443 with ACM certificate, HTTP 80 → 443) | ALB nodes in both public subnets |
| Control plane | EKS 1.36, AWS-managed across AZs; endpoint public (IAM-authenticated) + private | AWS account of EKS |
| Workers | managed node group `general`: 2 × m7i-flex.large (2 vCPU, 8 GiB), AL2023, IMDSv2, min 2 / max 3 | one per private subnet |
| Workloads | frontend (2-6), ai-service (2-4), backend (1), ollama (1) | spread across both nodes |
| Storage | EFS (photos, RWX, KMS, mount target per AZ); EBS gp3 (SQLite 5 GiB, model 20 GiB, encrypted) | EBS is per-AZ |
| Registry | ECR `dusttrack-frontend`, `dusttrack-backend`, `dusttrack-ai` | regional |
| Identity | Cognito user pool `dusttrack-dev`, groups `inspector`, `supervisor` | regional |
| Secrets | Secrets Manager `dusttrack/dev/app` (KMS) → External Secrets Operator → Kubernetes Secret | |
| IAM | cluster role, node role, IRSA role per controller, GitHub OIDC role for CI/CD | global |
| Observability | CloudWatch Container Insights (agent + Fluent Bit), dashboard, 8 alarms → SNS e-mail; CloudTrail; AWS Budget | regional |
| Delivery | GitHub Actions → OIDC → ECR push → `kubectl apply` through the EKS API | outside AWS |

## A3. Request flow

```mermaid
sequenceDiagram
  autonumber
  participant B as Browser
  participant W as WAF + ALB
  participant F as frontend (Nginx)
  participant BE as backend (FastAPI)
  participant E as EFS
  participant AI as ai-service
  participant O as Ollama (Qwen2.5-VL)
  participant DB as SQLite (EBS)
  B->>W: HTTPS POST /api/inspections/upload-url (Cognito token)
  W->>F: allowed request, TLS ended at the ALB
  F->>BE: proxy /api/* (ClusterIP Service)
  BE-->>B: single-use upload slot
  B->>BE: PUT /api/uploads/{id} (photo bytes, via WAF/ALB/Nginx)
  BE->>BE: verify token (JWKS) and role, check the image
  BE->>E: store photo
  B->>BE: POST /api/inspections (segment, upload id)
  BE->>DB: inspection PROCESSING
  BE-->>B: 202 Accepted (inspection id)
  BE->>AI: assess(image key) (internal token)
  AI->>E: read photo (read-only)
  AI->>O: /api/chat with image, JSON schema
  O-->>AI: assessment (~2-3 min on CPU)
  AI-->>BE: validated assessment
  BE->>DB: AI result + priority score, COMPLETED
  B->>F: poll GET /api/inspections/{id}
  F->>BE: proxy
  BE-->>B: result + priority breakdown
```

1. **Browser → WAF → ALB:** WAF filters known-bad IPs, exploit patterns and floods; the ALB ends TLS and forwards straight to a
   frontend **pod IP** (target type `ip`, pod readiness gate).
2. **Frontend → backend:** Nginx serves the React app and proxies `/api/*` to the `backend` ClusterIP Service.
3. **Backend:** verifies the Cognito token and role on every call; the photo goes through a single-use upload slot
   (`POST /api/inspections/upload-url`, then `PUT /api/uploads/{id}`), is checked (type, decode, size) and written to **EFS**;
   `POST /api/inspections` creates the inspection in **SQLite** and answers `202` at once (the browser does not wait for the model).
4. **Backend → AI service → Ollama:** the AI service reads the photo from EFS and asks Ollama for a JSON answer that must match a
   schema; it validates the answer and returns it.
5. **Backend → database → frontend:** the backend computes the priority with the documented rule, stores it, and the browser's next
   poll shows the result. A supervisor reviews it later.

**Image storage flow:** the photo is written **once** by the backend to EFS (`/data/uploads/inspections/<upload-id>/photo.<ext>`,
PVC `dusttrack-uploads`) and read by the AI service from the same file system, mounted **read-only** in its pods. EFS is used because both pods, on different nodes and AZs, need
the same file (ReadWriteMany); EBS can attach to one node only. The browser gets photos back through the backend
(authenticated), never directly from storage.

**Who may talk to whom** (NetworkPolicies, default deny in and out): internet → frontend → backend → ai-service → ollama; plus DNS,
backend → Cognito (HTTPS) and ollama → model registry (HTTPS, first start only).

## A4. Why EKS, and who manages what

**Why EKS rather than running the services directly on EC2:**

| Need | On plain EC2 | On EKS |
| --- | --- | --- |
| Restart a crashed service | systemd/scripts per host | ReplicaSet + probes, automatic |
| Run more copies under load | AMI + Auto Scaling group per service | HPA per Deployment, seconds |
| Release without downtime, roll back | custom scripts / CodeDeploy | `RollingUpdate`, `kubectl rollout undo`, revision history |
| Service discovery, internal load balancing | manual config / internal ALBs | Services + CoreDNS |
| Isolate services from each other | security groups per instance | NetworkPolicies per pod |
| Pack 4 services onto 2 machines | manual placement | scheduler with requests/limits |

The cost of this is the EKS control plane (USD 0.10/hour) and more concepts to learn. ECS would be simpler on AWS alone; the brief asks
for Kubernetes, and the manifests are portable.

**Control plane vs worker nodes:**

| | EKS control plane (AWS manages) | Worker nodes (we manage, through a managed node group) |
| --- | --- | --- |
| Runs | API server, etcd, scheduler, controller manager | kubelet, kube-proxy, VPC CNI, our pods, DaemonSets (CloudWatch agent, Fluent Bit, CSI drivers) |
| Availability | spread over multiple AZs by AWS, backed up, patched | 2 nodes in 2 AZs; failed nodes are replaced by the node group's Auto Scaling group |
| Our responsibility | version (1.36), endpoint access, logging, encryption of Secrets | instance type, size, AMI updates, add-ons, workloads, NetworkPolicies, IAM |
| Access | IAM authentication + EKS access entries (`API` mode) | no SSH; private subnets |

## A5. AWS Well-Architected mapping

| Pillar | What DustTrack does | Accepted trade-off |
| --- | --- | --- |
| **Operational excellence** | Everything as code (Terraform 13 modules, Kustomize manifests, pipeline); one-command create/destroy; dev/prod environment files; recorded runbooks ([MONITORING_RUNBOOK](MONITORING_RUNBOOK.md), [OPERATIONS_RUNBOOK](OPERATIONS_RUNBOOK.md)); structured JSON logs; change-cause on every rollout | one environment deployed |
| **Security** | private nodes; WAF + TLS 1.2/1.3; Cognito; least-privilege IAM (OIDC, IRSA); Secrets Manager + KMS; default-deny NetworkPolicies; PSA; scans in CI ([SECURITY.md](SECURITY.md)) | public (IAM-authenticated) API endpoint for CI; Terraform still runs as an admin user until the bootstrap role is applied |
| **Reliability** | 2 AZs; ≥ 2 replicas + PDBs for frontend and AI service; probes; self-healing; zero-loss rolling updates and rollbacks of the frontend (recorded); HPA; alarms | **backend and Ollama are single replicas** (SQLite single writer, RWO volumes) and one NAT gateway; not fully highly available |
| **Performance efficiency** | HPA on CPU; async inspections (UI never waits for the model); 4-bit quantised model; requests/limits sized from measurements | CPU-only inference ~2-3 min per photo (no GPU allowed on the account) |
| **Cost optimisation** | Free Tier-eligible nodes, single NAT, 7-day log retention, ECR lifecycle, AWS Budget alerts, tags on everything, destroy after the demo ([COST_ESTIMATE.md](COST_ESTIMATE.md)) | always-on cost ≈ USD 350/month if not destroyed |
| **Sustainability** | small quantised model; capacity follows load (HPA, min 2 nodes); resources destroyed when not needed; managed services instead of idle VMs | CPU inference uses more energy per photo than a GPU would |

## A6. High availability and scaling: decisions and limits

* **Two AZs, one node each, replicas spread per node** (hard topology spread): losing one node or AZ leaves one frontend and one AI pod
  serving; PDBs stop voluntary disruptions (node drains) from removing the last one.
* **Stateless services scale horizontally** with the HPA; the node group (max 3) adds capacity. Scale-out was recorded at 2 → 5 pods.
* **Stateful parts are single** and say so: the backend (SQLite on EBS) and Ollama (model on EBS) use `Recreate`. Their EBS volume
  is bound to one AZ, so after a node failure they can restart only on a node in **that** AZ (the node group replaces the failed
  node); an AZ outage stops them until the AZ returns. Fix for production: RDS/DynamoDB + S3, and a model on shared storage or baked into the image.
* **One NAT gateway** (in 1a): if 1a fails, nodes in 1b lose outbound internet (image pulls, Cognito). Prod config uses one per AZ.

# Part B: the application

## B1. Context

```
                 ┌──────────────────────────── Docker Compose project "dusttrack" ────────────────────────────┐
                 │                                                                                              │
 Browser ─:8080─►│ frontend ──"edge"──► backend ──"ai" (internal)──► ai-service ──"inference" (internal)──► ollama │
 (inspector,     │ nginx-unprivileged   FastAPI :8000                FastAPI :8001                    :11434      │
  supervisor)    │ /      → React       │ rw                         │ ro                             │          │
                 │ /api/* → backend     ▼                            ▼                                ▼          │
                 │             volume dusttrack-db         volume dusttrack-uploads        volume ollama-models    │
                 │             (SQLite)                    (photos, shared)                (qwen2.5vl:3b-q4_K_M)   │
                 └──────────────────────────────────────────────────────────────────────────────┬────────────────┘
                                                              "ollama-egress": model download only ▼  registry.ollama.ai
```

* **Only the frontend publishes a port** to the network. Ollama is additionally bound to host loopback (`127.0.0.1:11435`) for debugging only. The backend and AI service can be reached only on Docker networks.
* `ai` and `inference` are `internal: true` networks. Only `ollama` joins `inference` and `ollama-egress` (the latter is needed to pull the model the first time). The frontend and backend cannot resolve `ollama`.
* The frontend is attached only to `edge`, so it **cannot resolve or reach `ai-service`**. This was verified: `wget ai-service:8001` from the frontend container fails with "bad address".
* The AI service mounts the photo volume **read-only**.
* On EKS the same topology becomes four Deployments with ClusterIP Services and NetworkPolicies; Ollama is the Service `ollama-inference`. See [EKS_DEPLOYMENT.md](EKS_DEPLOYMENT.md) and [AI_INFERENCE_ARCHITECTURE.md](AI_INFERENCE_ARCHITECTURE.md).

## B2. Services

### Frontend (`services/frontend`)

* **React 19 + Vite.** Components:
  * `Login`
  * `InspectorDashboard`: segment list, submission form with progress steps and polling, history.
  * `SupervisorDashboard`: stats, distributions, filterable history.
  * `InspectionDetail`: photo, assessment, priority breakdown, review and retry.
* **`api.js`** is the only place that does HTTP. The base URL is `VITE_API_BASE_URL` (default `/api`, same origin). The bearer token is never sent to absolute (third-party) URLs, so a future presigned-S3 upload URL will not receive the session token.
* **Photos are authenticated.** `<img src>` cannot carry a bearer token, so `AuthImage` fetches the image as a Blob and shows it through an object URL.
* **Nginx** serves the bundle with security headers (a strict CSP, `X-Frame-Options: DENY`, `nosniff`) and proxies `/api/` to `${BACKEND_URL}`. `client_max_body_size 5m` sits just above the backend's limit, so the backend's JSON 413 error is what the user sees.

### Backend (`services/backend/dusttrack_backend`)

| Package | Contents |
| --- | --- |
| `core/` | `config.py` (env settings), `container.py` (wiring: the only place adapters are chosen), `deps.py` (auth and role dependencies), `errors.py` (error envelope), `security.py` (PBKDF2, JWT), `logging.py` (JSON logs) |
| `models/` | Storage-agnostic dataclasses: `User`, `Segment`, `Upload`, `Inspection`, `AIAssessment`, `Review` + enums |
| `schemas/` | Pydantic API schemas (`api.py`) and the AI response contract (`ai.py`) |
| `repositories/` | `base.py` protocols; `sqlite.py` implementations; `seed.py` demo data |
| `services/` | `inspection_service.py` (workflow), `ai_client.py`, `priority.py`, `image_validation.py`, `storage.py`, `auth_service.py`, `dashboard_service.py`, `presenters.py` |
| `routes/` | `system.py` (health, auth), `segments.py`, `inspections.py` (uploads, inspections, review, retry, dashboard) |

### AI service (`services/ai-service/dusttrack_ai`)

| Module | Contents |
| --- | --- |
| `providers.py` | `AIProvider` protocol, `ProviderError`, output parsing and validation, measurement-claim filter, `requires_human_review`, `build_provider` (always Ollama) |
| `ollama.py` | `OllamaProvider`: `/api/chat` over `httpx` with a JSON-schema `format`, connect/read timeouts, total deadline, one reconnect, repair prompt, error mapping, `readiness()` via `/api/version` + `/api/show` |
| `config.py` | Environment settings; `AI_PROVIDER` must be `ollama`; `OLLAMA_BASE_URL` and `OLLAMA_MODEL` required |
| `prompt.py` | System prompt and user prompt template |
| `schemas.py` | `AssessRequest`, `ModelAssessment` (strict model-output schema), `AssessResponse` |
| `image_source.py` | Sandboxed resolution of image references; signature check |
| `main.py` | FastAPI app, `/health` (liveness), `/ready` (Ollama + model), `/internal/v1/assess`, internal-token check |

### Ollama (`ollama/ollama`, official image)

Unmodified official image; its entrypoint is [k8s/ollama/ensure-model.sh](../k8s/ollama/ensure-model.sh) mounted read-only (Compose) or from a ConfigMap (EKS). The script starts the server, waits for the API, pulls the model only if `ollama show` does not find it, and verifies it. The health check (`ollama show "$OLLAMA_MODEL"`) gates the AI service.

## B3. Inspection workflow and state machine

```
            upload-url        PUT bytes          POST /inspections
 inspector ───────────► Upload(AWAITING) ──► Upload(UPLOADED) ──► Upload(CONSUMED) + Inspection(PENDING) ─► 202
                                                                                    │ background task
                                                                                    ▼
                                         ┌──────────── PROCESSING (attempts += 1) ◄──────────┐
                                         │                     │                            │ retry
                                AI ok + valid             AI error / invalid /         FAILED ┘
                                         ▼                unexpected exception            ▲
                                    COMPLETED ────────────────────────────────────────────┘ (never)
                                         │ supervisor review (any number of times)
                                         ▼
                                    COMPLETED + review → priority recomputed
```

* **Guarded transitions.** Every transition is a conditional update (`UPDATE … WHERE status IN (…)`), so concurrent retries cannot double-process an inspection.
* **Single-use uploads.** `UPLOADED → CONSUMED` is atomic, so one photo cannot back two inspections.
* **Nothing is lost.** Every exception path in `process()` ends in a persisted `FAILED` with a `failure_code`. The photo stays in storage, and `POST /retry` moves `FAILED → PENDING` and reprocesses.
* **Interrupted work.** At startup, and every 60 s, inspections stuck in `PENDING` or `PROCESSING` for longer than `STALE_PROCESSING_MINUTES` (default 5) become `FAILED / PROCESSING_INTERRUPTED`, which is retryable. This covers a container killed mid-analysis, for example during a rolling update.

## B4. Data model (SQLite, mirrors the future DynamoDB items)

| Table | Key | Notable fields |
| --- | --- | --- |
| `users` | `id` | `username` (unique), `role` ∈ {inspector, supervisor}, `password_hash` (PBKDF2-SHA256, 210k iterations) |
| `segments` | `id` (`SEG-001`…) | `name`, `ward`, `road_category` ∈ {ARTERIAL, COLLECTOR, LOCAL}, `length_km`, centre lat/lon, GeoJSON `coordinates` |
| `uploads` | `id` (32 hex) | `owner_id`, `content_type`, `image_key` (server-generated), `status`, `expires_at`, `size_bytes`, `sha256` |
| `inspections` | `id` (`INS-XXXXXXXXXX`) | `segment_id`, `inspector_id`, `upload_id` (unique), `image_key`, `status`, `attempts`, `failure_code/reason`, `ai_severity`, `ai_assessment` (JSON), `review_severity`, `review` (JSON), timestamps |

The image key format `inspections/<upload-id>/photo.<ext>` is the same key layout an S3 adapter would use.

## B5. Cleaning-priority rule (backend, not AI)

```
score = severity_points × confidence_multiplier + road_importance_points + age_points   (clamped 0..100)
```

| Factor | Values |
| --- | --- |
| Severity (supervisor review overrides AI) | LOW 10 · MEDIUM 35 · HIGH 60 |
| Confidence multiplier | 0.75 if the AI confidence is LOW **and** there is no review; otherwise 1.0 |
| Road importance | ARTERIAL 25 · COLLECTOR 15 · LOCAL 5 |
| Inspection age | +2 per day unresolved, max +15 |
| Category | HIGH ≥ 65 · MEDIUM ≥ 35 · LOW < 35 |

All weights are in `PRIORITY_RULES` in `services/priority.py`. Every API response includes the factor-by-factor breakdown and the note "Calculated by a documented business rule, not by AI". Priority is computed at read time, so the age factor stays current and changing a weight takes effect immediately.

Worked examples (age 0, unit-tested): HIGH + ARTERIAL = **85 HIGH** · MEDIUM + COLLECTOR = **50 MEDIUM** · LOW + LOCAL = **15 LOW** · HIGH (LOW confidence, unreviewed) + ARTERIAL = **70 HIGH**.

## B6. Security model

| Concern | Control |
| --- | --- |
| Authentication | EKS: **Amazon Cognito** user pool; the backend signs users in with `InitiateAuth` and verifies Cognito ID tokens (RS256 via JWKS: signature, issuer, audience, `token_use`, expiry); role = Cognito group. Docker Compose: local dev adapter (PBKDF2 hashes, HS256 tokens, 8 h), not production identity |
| Authorisation | Role dependencies on every route. Inspectors see only their own inspections (others return 404 to avoid ID enumeration). Supervisor-only: dashboard, review. Inspector-only: upload, submit |
| Upload safety | Server-generated keys, never client file names. Magic-byte sniffing, declared-type match, full Pillow decode, pixel-count bomb guard, size limit enforced while streaming, single-use expiring slots, owner check |
| Internal API | AI service not routed by Nginx and not on the frontend's network. Optional `INTERNAL_API_TOKEN` (constant-time compare). Image references sandboxed against path traversal |
| AI output | Strict schema with closed vocabularies. PM2.5/PM10/AQI claims filtered or rejected. Re-validated by the backend. No silent fallback |
| Transport and headers | CSP, X-Frame-Options, nosniff, Referrer-Policy, Permissions-Policy (frontend). nosniff and X-Request-ID (backend) |
| Containers | Non-root UIDs (101 / 10001), `cap_drop: ALL`, `no-new-privileges`, read-only root FS (backend, AI), resource limits. The official Ollama image runs as root; it still has `cap_drop: ALL` and `no-new-privileges` and no published port except host loopback |
| AI runtime | Self-hosted: no third-party AI key and no cloud credentials. Photos never leave the Docker host (or the cluster). Model weights live only in the `ollama-models` volume/PVC, never in an image |
| Secrets and logging | No credentials in images or code. Logs contain method, path (no query), status and IDs; never tokens, passwords or image bytes. Verified with a grep over the container logs |

## B7. Local vs AWS

| Concern | Local (Docker Compose) | AWS (EKS, `infra/eks` + `k8s/`) |
| --- | --- | --- |
| Containers | 4 services on Compose networks | Deployments + Services in namespace `dusttrack`; AI service and Ollama ClusterIP only; NetworkPolicies |
| Entry point | Nginx on `localhost:8080` | HTTPS ALB Ingress with AWS WAF in front of the Nginx frontend |
| Sign-in | Local adapter (PBKDF2, HS256) | Amazon Cognito (`AUTH_MODE=cognito`, ID tokens verified via JWKS) |
| Config and secrets | `.env` | ConfigMap + Secret synced from AWS Secrets Manager (External Secrets, IRSA) |
| Photos | Docker volume | EFS (RWX, KMS) |
| Database | SQLite in a volume | SQLite on an EBS gp3 PVC (single writer) |
| Model | `ollama-models` volume | `ollama-models` PVC (EBS gp3) + init container running the same script |
| Scaling | n/a | HPA on frontend and ai-service; PDBs; replicas spread across nodes |
| Observability | `docker compose logs` | CloudWatch Container Insights, dashboard, alarms → SNS e-mail; CloudTrail |

Next steps for production (not built): DynamoDB or RDS instead of SQLite (the repository layer already abstracts storage), S3 + presigned URLs instead of the upload endpoint (the `ImageStorage` interface is ready), and GPU nodes for inference.
