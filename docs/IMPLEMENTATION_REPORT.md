# Phase 1 Implementation Report

> **Update:** sections 1–9 describe Phase 1 as delivered, with the mock, Bedrock and OpenRouter providers that existed at the time. Those providers have since been **removed**: the AI service now uses only Ollama with Qwen2.5-VL-3B-Instruct (Q4_K_M), the Compose stack has four containers, and Kubernetes manifests for EKS have been prepared (not deployed). See **section 10** for that change and its test results.

**Project:** DustTrack, UC07 *Microservice Deployment on Amazon EKS*, Phase 1 (local containerised application)
**Date:** 2026-12-10
**Scope delivered:** three microservices, three Dockerfiles, Docker Compose, local persistence, inspection workflow, mock and Bedrock AI providers, automated tests and documentation. No AWS resources were created or modified; Terraform and `kubectl` were not run.

## 1. Deliverables checklist

| # | Deliverable | Status | Evidence |
| --- | --- | --- | --- |
| 1 | Working frontend | Done | `services/frontend`; 10/10 browser checks |
| 2 | Working backend | Done | `services/backend`; 50 tests |
| 3 | Working AI microservice | Done | `services/ai-service`; 40 tests |
| 4 | Three separate Dockerfiles | Done | One per service, multi-stage, non-root |
| 5 | Docker Compose configuration | Done | `docker-compose.yml` (+ `docker-compose.bedrock.yml`) |
| 6 | Local persistent storage | Done | Named volumes; persistence check passes after `down`/`up` |
| 7 | Functional inspection workflow | Done | E2E smoke test, UI check |
| 8 | Working mock AI provider | Done | Deterministic and labelled at every layer |
| 9 | Configurable real Bedrock provider | **Implemented and tested against stubbed AWS; not run against live Bedrock** | See §6 |
| 10 | Automated tests | Done | 95 pytest + 27 E2E + 10 UI + 5 persistence checks |
| 11 | API documentation | Done | `docs/API_DOCUMENTATION.md`, Swagger at `/api/docs` |
| 12 | Architecture documentation | Done | `docs/ARCHITECTURE.md` |
| 13 | Local setup instructions | Done | `docs/LOCAL_SETUP.md`, `docs/DOCKER_GUIDE.md` |
| 14 | Final implementation report | Done | This document |

## 2. What was reused

The details are in PROJECT_AUDIT.md §4.

* **Seed road segments** SEG-001 to SEG-003 (IDs, names, wards, coordinates) from the legacy DynamoDB seed.
* **Two-step upload contract** (request an upload URL → `PUT` bytes), the **S3-style key layout** `inspections/<id>/photo.<ext>`, and the **status lifecycle** with polling.
* **Role model** (inspectors, supervisors) and the **error envelope** `{"error": {code, message}}`.
* **Bedrock choices:** Nova Lite, `apac.amazon.nova-lite-v1:0`, `ap-south-1`, low temperature, fence-stripping of model JSON, throttle detection (now done by botocore standard retries plus explicit mapping).
* **Validation rules:** allowed image types and GPS ranges.
* The legacy frontend was the UX reference for polling, rating labels and the date format.

The legacy code (`backend/`, `frontend/`, `infra/terraform/`, `.github/workflows/terraform.yml`) was **left unchanged**. The legacy root README was moved unchanged to `docs/legacy/LEGACY_AWS_MVP_README.md`.

## 3. What was changed (relative to the legacy design)

| Area | Legacy | Now |
| --- | --- | --- |
| Runtime | AWS-only Lambdas + Step Functions | Three containers, runnable locally with one command |
| AI failure | Silent fallback to the inspector rating, marked `COMPLETED` | `FAILED` + failure code; record and photo preserved; retry endpoint |
| AI output | `json.loads` + defaults | Strict schema, re-asks once, PM2.5/PM10 claim filter, re-validated by the backend |
| Bedrock API | `InvokeModel` (model-specific body) | Converse API with an image block and a system prompt |
| Priority | Opaque 0–1 score including weather | Documented 0–100 rule with a per-factor explanation; supervisor review overrides severity |
| Image validation | S3 `ContentType` and size | Magic bytes + declared-type match + Pillow decode + pixel limit + streaming size limit |
| API | Hand-routed Lambda, `/v1`, camelCase | FastAPI `/api`, Pydantic schemas, OpenAPI |
| Frontend | Single 825-line Next.js component bound to Cognito and S3 | Componentised React + Vite, served by hardened Nginx |

## 4. What was newly implemented

* **Backend**
  * Repository protocols with SQLite adapters.
  * `ImageStorage` with a local adapter.
  * Local auth adapter (PBKDF2, HS256).
  * Role dependencies and an inspection service with guarded state transitions.
  * Background processing, stale-work recovery and a retry endpoint.
  * Supervisor review, the priority engine and the dashboard service.
  * Structured JSON logging with request IDs.
* **AI service**
  * Provider abstraction (mock / Bedrock), the vision prompt and a strict output schema.
  * Sandboxed image source, internal-token check, error mapping, and the `verify_bedrock` CLI plus optional startup check.
* **Frontend**
  * Login, inspector workspace (search, upload with client-side resize, GPS, progress steps, live result, history).
  * Supervisor dashboard (stats, distributions, top roads, filters, sorting) and a detail modal (authenticated photo, assessment, priority breakdown, review, retry).
* **Ops:** Compose with network segmentation, read-only root filesystems, dropped capabilities, resource limits and log rotation. A test runner script, a stdlib E2E smoke test and a dependency-free headless-browser UI check.

## 5. Exact commands

```bash
# Run the application (mock AI, no AWS needed)
docker compose up --build            # → http://localhost:8080  (inspector1 / inspector-demo, supervisor1 / supervisor-demo)
docker compose down                  # stop, keep data
docker compose down -v               # stop, delete data

# Tests
sh scripts/run-tests.sh              # backend, AI, integration, frontend build (in Docker)
docker compose up -d --build --wait
python tests/e2e/smoke_test.py       # E2E through Nginx
node tests/e2e/ui_check.mjs          # browser flow + screenshots
python tests/e2e/smoke_test.py --check <INSPECTION_ID>   # after down/up: persistence

# Real Bedrock (requires AWS credentials + Nova Lite access)
docker compose -f docker-compose.yml -f docker-compose.bedrock.yml run --rm ai-service python -m dusttrack_ai.verify_bedrock
docker compose -f docker-compose.yml -f docker-compose.bedrock.yml up --build
```

## 6. Test results (final run, clean volumes, 2026-12-10)

| Suite | Result |
| --- | --- |
| Backend unit/API (`docker build --target test services/backend`) | **50 passed** |
| AI service (`docker build --target test services/ai-service`) | **40 passed** |
| Backend ↔ AI integration (`tests/integration`) | **5 passed** |
| Frontend production build | **OK** (Vite 8.4.2) |
| E2E smoke through Nginx (`tests/e2e/smoke_test.py`) | **27/27 checks passed** |
| Browser UI (`tests/e2e/ui_check.mjs`, headless Chrome) | **10/10 checks passed, 0 console errors** |
| Persistence after `docker compose down` + `up` | **5/5 checks passed** |

Warnings: only third-party deprecation notices from Starlette's `TestClient` about `httpx`. They affect tests only, not the application.

### Verification checklist from the brief

| Check | Result | How verified |
| --- | --- | --- |
| All three containers start successfully | ✅ | `docker compose up --build --wait` → all `healthy` |
| Frontend loads | ✅ | E2E (HTML + security headers) and UI check (rendered in Chrome) |
| Backend health endpoint responds | ✅ | `GET /api/health` → `ok`, database `ok`, ai_service `ok` |
| AI health endpoint responds | ✅ | `GET http://ai-service:8001/health` from inside the backend container |
| Road segments can be retrieved | ✅ | E2E + UI |
| An inspector can submit an image | ✅ | E2E (generated PNG) + UI (file input in real Chrome) |
| AI service receives the image and returns a valid assessment | ✅ (mock provider) | E2E schema checks; integration tests with the real AI app |
| Backend stores the assessment | ✅ | E2E + persistence check |
| Supervisor can view the inspection | ✅ | E2E + UI (dashboard, filter, detail, review) |
| Persistent data survives container restarts | ✅ | `--check` after `docker compose down` / `up` |
| Works through Docker Compose | ✅ | All of the above |

Additional behaviour verified live:

* **AI outage:** `docker compose stop ai-service` → the inspection becomes `FAILED (AI_UNAVAILABLE)` with notes and photo preserved, and backend health stays `ok`. After `start`, **Retry** → `COMPLETED`, attempts = 2.
* **Isolation:** the AI service is not reachable from the frontend container ("bad address") or through `/api` (404). Its photo volume is read-only.
* **Containers:** run as non-root (uid 101 / 10001).
* **Scaling:** `--scale ai-service=2` works.
* **Logs:** a grep for tokens and passwords across all container logs found 0 matches.

Bugs found and fixed by the browser-level check (not caught by API tests):

1. React StrictMode left the submission poller "cancelled" in dev mode.
2. The "All severities" radio sent `severity=on`.
3. Factor names were not title-cased.

## 7. Real Bedrock: configured and contract-tested, **not live-tested**

**Real Bedrock inference was not executed in this phase.**

* No AWS credentials were used. The brief forbids depending on an AWS account, and this machine's credentials were not used without your explicit approval.
* What *is* verified: the `BedrockProvider` calls `converse` with the correct structure (`modelId`, system prompt, image block, inference config). This is validated by botocore's `Stubber` against the real Bedrock Runtime service model.
* Also verified: parsing of realistic responses, retry on invalid output, truncation handling, eight error-code mappings, the no-fallback guarantee, and end-to-end persistence of a Bedrock-shaped result through the real backend.
* **To confirm live**, run with an AWS profile that has Nova Lite access in `ap-south-1`:

  ```bash
  docker compose -f docker-compose.yml -f docker-compose.bedrock.yml run --rm ai-service python -m dusttrack_ai.verify_bedrock
  ```

  Then submit one inspection with the Bedrock override. The legacy README noted that Bedrock quota or access was still pending for the dev account, so check model access first.

### Live verification attempt (2026-12-10, `default` profile, IAM user `parth-terraform`)

| Region / model ID | Inference profile | Converse call | Account quota (Nova Lite) |
| --- | --- | --- | --- |
| `ap-south-1` / `apac.amazon.nova-lite-v1:0` | ACTIVE | `ThrottlingException`: "Too many tokens per day" | **0** req/min and **0** tokens/day |
| `us-east-1` | (not called) | (not called) | **0** for all on-demand and cross-region quotas |
| `eu-west-1` / `eu.amazon.nova-lite-v1:0` | ACTIVE | `AccessDeniedException`: "Your account is currently being verified…" | 400 req/min, 400k tokens/min |

**Conclusion:**

* The credentials, IAM permissions and model IDs are correct: both inference-profile lookups succeeded, and the calls passed authentication.
* Live inference is blocked at the **AWS account level**: the account is still being verified by AWS, and Nova Lite on-demand quotas in `ap-south-1` are 0.
* The application handled both cases as designed. The errors map to `BEDROCK_THROTTLED` and `BEDROCK_ACCESS_DENIED` respectively, inspections would be marked `FAILED`, and there is no fake fallback.

**To unblock:**

1. Wait for AWS account verification. If it takes longer than 2 hours, email `aws-verification@amazon.com`.
2. Re-run `verify_bedrock`.
3. If `ap-south-1` quotas are still 0, request an increase in **Service Quotas → Amazon Bedrock** ("Cross-region model inference tokens per minute for Amazon Nova Lite" is adjustable) or open a support case. Alternatively, use `AWS_REGION=eu-west-1 BEDROCK_MODEL_ID=eu.amazon.nova-lite-v1:0`, where quota already exists. Note that this sends images to EU regions.

## 8. Remaining limitations

| Limitation | Impact | Phase 2 path |
| --- | --- | --- |
| Local auth adapter (not Cognito) | Dev-only identity: no lockout, reset or MFA | Cognito JWT adapter behind the same interface |
| SQLite: single writer, so one backend replica | No horizontal backend scaling locally | DynamoDB repository adapter |
| In-process background tasks | Work in flight is lost on kill; it is recovered as `FAILED` and retryable, not resumed automatically | SQS-driven worker if needed |
| Local file storage; upload goes through the backend | Fine locally; not how it should work at scale | S3 presigned `PUT` (the frontend already supports absolute upload URLs) |
| `AUTH_SECRET` empty by default | Users are signed out on backend restart | Set it in `.env`; Secrets Manager in Phase 2 |
| Priority computed at read time over all records | Fine for demo-scale data | Persist the score on write, recompute age on read |
| No duplicate-photo detection (the legacy workflow had SHA-256 dedup) | The same photo can be submitted twice | The SHA-256 is already stored per upload; add a uniqueness check if wanted |
| GPS-to-road distance check from the legacy workflow not ported | GPS is optional metadata only | Port `min_distance_to_geometry` if the product requires it |
| No live Bedrock run | See §6 | Run `verify_bedrock` with real credentials |
| Base images pinned by tag, not digest | Tags can be re-pointed upstream | Digest pinning + Renovate in CI |

## 9. Security note outside the codebase

The project folder (synced by OneDrive) contains `parth-terraform_accessKeys.csv`, `dummy-cognito-user-for-test-cred` and a root `terraform.tfstate`. They are git-ignored, were never committed, were not opened, and are excluded from every Docker build context. **Recommendation:** rotate that AWS access key, move these files out of the synced folder, and use OIDC or SSO-based credentials for Phase 2.

## 10. Update: Ollama + Qwen2.5-VL and EKS preparation (2026-12-10)

**Scope:** replace all AI providers with Ollama + `qwen2.5vl:3b-q4_K_M`, add Ollama as a fourth Compose container with reliable model initialisation, and prepare (not deploy) Kubernetes manifests for EKS. No AWS resource, ECR repository or cluster was touched.

### 10.1 Implemented and tested

| Check | Result |
| --- | --- |
| Backend tests (Docker `test` stage) | 61 passed |
| AI service tests (Docker `test` stage, `pip check` clean, boto3 removed) | 51 passed |
| Integration tests (real backend ↔ real AI ↔ mocked Ollama HTTP) | 5 passed |
| Frontend production build | OK |
| `docker compose config -q` | valid |
| K8s render + kubeconform strict (Kubernetes 1.32) | 23 resources valid, 0 invalid |
| `tests/k8s/validate_manifests.py` | 74 passed, 0 failed |
| First `docker compose up --build -d --wait` | model pulled once (about 2 min 50 s, 3.2 GB); Ollama healthy only after `ollama show` succeeded; AI, backend and frontend started after it |
| `/ready` | 200: Ollama 0.40.21, Q4_K_M, 3.8B |
| Real inference (E2E smoke, 28/28 checks) | `provider=ollama`, `simulated=false`, 87 s cold, 1477 prompt / 119 completion tokens, `done_reason=stop` |
| Browser UI check | 10/10, result labelled "Qwen2.5-VL"; screenshots regenerated |
| Restart (`down` + `up`, volumes kept) | 22 s; log: "already present in persistent storage; no download"; 0 pull lines; 5/5 persistence checks |
| Network isolation | frontend and backend cannot resolve `ollama`; AI service can; host port bound to `127.0.0.1:11435` only |
| Ollama hardening | `CapDrop=[ALL]`, `no-new-privileges`, 6 CPU / 6 GiB limits; runs as root (official image) |
| Ollama memory | about 0.9 GiB idle, 4.85 GiB with the model loaded |
| Image hygiene | no `.gguf`, `.ollama`, `.env`, access-key or tfstate files in the three images; no Ollama binary or boto3 in the AI image; AI image 310 MB → 254 MB |

### 10.2 Implemented but not tested

* Repeated or parallel inference under load, and warm-model latency (only two cold inferences were run).
* Behaviour when the first model download fails mid-way in Compose (the retry logic is in the script; not exercised against a real network failure).
* The live pytest `tests_live/test_ollama_live.py` (the same path was exercised by the E2E smoke test instead).

### 10.3 Prepared for future EKS (not deployed, not verified on a cluster)

Manifests in `k8s/` (four Deployments, ClusterIP Services incl. `ollama-inference:11434`, PVCs, ConfigMap, example Secret, NetworkPolicies, example Ingress and StorageClasses), ECR build/tag/push commands and node sizing in [EKS_DEPLOYMENT.md](EKS_DEPLOYMENT.md). Validated offline only.
