# DustTrack Architecture

## 1. Context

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

## 2. Services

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

## 3. Inspection workflow and state machine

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

## 4. Data model (SQLite, mirrors the future DynamoDB items)

| Table | Key | Notable fields |
| --- | --- | --- |
| `users` | `id` | `username` (unique), `role` ∈ {inspector, supervisor}, `password_hash` (PBKDF2-SHA256, 210k iterations) |
| `segments` | `id` (`SEG-001`…) | `name`, `ward`, `road_category` ∈ {ARTERIAL, COLLECTOR, LOCAL}, `length_km`, centre lat/lon, GeoJSON `coordinates` |
| `uploads` | `id` (32 hex) | `owner_id`, `content_type`, `image_key` (server-generated), `status`, `expires_at`, `size_bytes`, `sha256` |
| `inspections` | `id` (`INS-XXXXXXXXXX`) | `segment_id`, `inspector_id`, `upload_id` (unique), `image_key`, `status`, `attempts`, `failure_code/reason`, `ai_severity`, `ai_assessment` (JSON), `review_severity`, `review` (JSON), timestamps |

The image key format `inspections/<upload-id>/photo.<ext>` is the same key layout an S3 adapter would use.

## 5. Cleaning-priority rule (backend, not AI)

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

## 6. Security model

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

## 7. Local vs AWS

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
