# DustTrack — Project Audit (Phase 1)

**Audit date:** 2026-12-10
**Scope:** The repository as it stood before the Phase 1 rebuild (commit `3010b88` plus uncommitted working-tree changes).
**Method:** I read every source, config and documentation file. I did not run anything against AWS.

---

## 1. Existing repository architecture

The existing system is a **serverless AWS hackathon MVP**. It runs only on AWS; nothing runs locally.

```
Browser (Next.js static export on Amplify / S3 website)
   │  Cognito InitiateAuth (USER_PASSWORD_AUTH) called directly from browser
   │  Bearer IdToken
   ▼
API Gateway HTTP API (Cognito JWT authorizer)
   ▼
Lambda  backend/abc.py  ──► DynamoDB (inspections, segments, cleaning-events, image-hashes)
   │  presigned PUT URL
   ▼
Browser ──PUT image──► S3 photo bucket ──► EventBridge ──► Step Functions
                                                             │
                     Lambda backend/workflow.py (one function per step:
                     validate_input → [analyse_image ‖ fetch_weather] →
                     update_cadence → score_segment → publish_work_list, mark_failed)
                                                             │
                                                   Bedrock (InvokeModel, Nova Lite)
                                                   Open-Meteo weather API
```

| Area | What exists | Location |
| --- | --- | --- |
| Frontend | Next.js 15 / React 19 static export. One 825-line client component; plain CSS; Leaflet map loaded from CDN | `frontend/app/page.jsx`, `frontend/app/styles.css` |
| Legacy frontend | Single-file HTML/JS demo | `frontend/abc.html` |
| Hosted bundle | Built Amplify bundle (binary zip) | `dusttrack-amplify.zip` |
| API | One AWS Lambda handler with hand-written routing (`lambda_handler`) | `backend/abc.py` |
| Workflow | Step Functions Lambda steps, selected by `STEP_NAME` env var | `backend/workflow.py` |
| Database | DynamoDB tables: inspections, segments (GSI `ward-priority-index`), cleaning-events, image-hashes; 3 seeded segments | `infra/terraform/modules/database/` |
| Auth | Cognito user pool with `inspectors` and `supervisors` groups; API Gateway JWT authorizer; group checks in the Lambda | `infra/terraform/modules/identity/`, `backend/abc.py` |
| Image upload | Presigned S3 `PUT`; key `inspections/{id}/photo.{ext}`; S3 → EventBridge → Step Functions | `backend/abc.py`, `infra/terraform/modules/storage/` |
| AI | Bedrock `InvokeModel` with Nova Lite (`apac.amazon.nova-lite-v1:0`), dust rating 0–3 | `backend/workflow.py::analyse_image` |
| IaC | Terraform modules: api, database, identity, monitoring, storage, workflow, plus a state-bucket bootstrap | `infra/terraform/` |
| CI | GitHub Actions: `terraform fmt/validate`, then `plan` if an OIDC role is configured | `.github/workflows/terraform.yml` |
| Docs | API contract (`/v1`), infrastructure handoff, team notes | `docs/api-contract.md`, `docs/integration/`, `yavar_abdul_share.md` |
| Tests | **None.** There are no unit, integration or end-to-end tests anywhere in the repo | — |
| Containers | **None.** There are no Dockerfiles and no Compose file | — |

Scratch files in the repo root: `bedrock-request.json`, `inference-config.json` and `messages.json` are one-off "Say hello" Converse test payloads.

## 2. Features that work (according to the code and handoff docs)

I could not exercise these against AWS during this audit. "Works" means the code is complete and the handoff document says it was deployed.

- Cognito email/password login from the browser, with role read from `cognito:groups`.
- Segment listing and detail (`GET /v1/segments`, `/v1/segments/{id}`), with cursor pagination and ward GSI query.
- Inspection creation with presigned S3 upload URL, validated file type, GPS range and dust rating 0–3.
- Upload-triggered workflow:
  - S3 object size and type validation.
  - SHA-256 duplicate-photo rejection, with a conditional write to make it concurrency-safe.
  - GPS-to-road distance check.
  - Bedrock image analysis with throttle back-off.
  - Open-Meteo weather lookup.
  - Cleaning-cadence adjustment, priority scoring and worklist update.
- Supervisor worklist and "mark cleaned" endpoint that writes a cleaning event.
- OSM/Overpass and Nominatim nearby-road lookup (`GET /v1/roads/nearby`), with a synthetic GPS fallback.
- Terraform for all of the above, plus CloudWatch alarms.

## 3. Features that are incomplete, placeholders or problematic

| Issue | Detail |
| --- | --- |
| No local runtime | Every module reads `os.environ["..."]` for DynamoDB and S3 names at import time and calls AWS directly. There is no abstraction layer, so nothing can run without an AWS account. |
| Silent AI fallback | `analyse_image` catches **every** exception and returns the inspector's own rating as `dustRating`, with `method: inspector_rating_fallback`. The inspection is still marked `COMPLETED`, so a Bedrock outage looks like a successful assessment. |
| AI output not schema-validated | The model text is passed to `json.loads`, then fields are read with defaults (`parsed.get("dustRating", rating)`). Malformed output silently becomes the inspector's rating. |
| InvokeModel instead of Converse | It uses the model-specific request body. The Converse API is model-agnostic and is what the brief requires. |
| Placeholder Lambda zips | `infra/terraform/modules/*/placeholder.zip`; `modules/api/lambda/handler.py` is deleted in the working tree. |
| Dynamic segment creation before validation | `create_inspection` writes a client-supplied OSM segment **before** validating file type, GPS and rating. A rejected request can still add a segment, which then appears on the supervisor worklist as `UNASSESSED`. |
| Frontend is a monolith | A single 825-line component mixes Cognito auth, API calls, map rendering and OSM queries. It calls Overpass directly from the browser. |
| Hard-coded environment defaults | `page.jsx` falls back to the live API URL and Cognito client ID when env vars are missing. |
| "Judge login" | `.env.example` has keys for a demo Cognito user's password in a `NEXT_PUBLIC_*` variable. Any value placed there is shipped to every browser. |
| No tests, no containers | See above. |
| Priority score scale | The legacy score is 0–1. The new brief requires 0–100 with category and explanation. |

### Security observations (outside the code)

- The repo folder contains `parth-terraform_accessKeys.csv`, `dummy-cognito-user-for-test-cred` and a root `terraform.tfstate`. Git ignores the first two and they are **not in git history** (checked with `git log --all`). I did not open them. Because this folder is synced by OneDrive, **rotate the AWS access key** and move these files out of the project folder. Phase 2 should use OIDC or SSO instead of long-lived keys.
- The handoff docs and `readme.md` publish the Cognito pool ID, app-client ID and API URL. These are identifiers, not secrets, but the "judge" Cognito user should be removed after judging, as the handoff doc itself notes.

## 4. Code reused in the rebuild

| Legacy asset | How it is reused |
| --- | --- |
| Seed road segments (`SEG-001..003`, DTU area coordinates, wards) | Same IDs, names, wards and coordinates in the new SQLite seed, extended with more realistic Delhi segments |
| Role model (`inspectors` / `supervisors` groups) | Kept as two roles, `inspector` and `supervisor`. The auth adapter interface allows a Cognito JWT adapter later |
| Two-step upload contract (request upload URL → `PUT` bytes → submit) | Kept. Locally the URL points at the backend's local storage adapter; in AWS it becomes an S3 presigned `PUT` URL with no frontend change |
| Status lifecycle `PENDING → PROCESSING → COMPLETED / FAILED` | Kept (legacy `REJECTED` is folded into upload validation errors, which happen before an inspection exists) |
| Bedrock model choice and region (`apac.amazon.nova-lite-v1:0`, `ap-south-1`) | Kept as configurable defaults |
| Throttle detection and back-off idea (`is_bedrock_throttle`) | Replaced by botocore's built-in `standard` retry mode, with explicit throttle → 503 mapping |
| JSON fence-stripping of model output (`parse_json_text`) | Re-implemented in the AI service, followed by strict Pydantic validation |
| Error envelope `{"error": {"code", "message"}}` | Kept for every backend and AI error |
| Validation rules: allowed image types, GPS range | Kept and strengthened with magic-byte and decode checks |
| Terraform, CI workflow, legacy Lambda code | **Left untouched** for Phase 2 reference. Not used by the Phase 1 application |

## 5. Code that needs refactoring (and how Phase 1 handles it)

| Legacy code | Problem | Phase 1 replacement |
| --- | --- | --- |
| `backend/abc.py` routing | Manual `if path ==` routing, no schema validation, no OpenAPI | FastAPI routers with Pydantic schemas and generated Swagger |
| `backend/workflow.py::analyse_image` | AI inside the workflow Lambda, silent fallback | Dedicated **AI service** with a provider abstraction, schema validation and explicit failures |
| Direct `boto3` table and bucket access | Not testable, not runnable locally | Repository interfaces (`SegmentRepository`, `InspectionRepository`, …) and an `ImageStorage` interface, with SQLite and local-disk adapters |
| `score_segment` | Opaque 0–1 weighted score; weather dependency | Documented, configurable 0–100 rule engine returning per-factor explanations |
| `frontend/app/page.jsx` | Monolith bound to Cognito and the live AWS URL | New React (Vite) app split into components, with an API client and environment-based base URL, served by Nginx |

**Why the frontend is new, not migrated:** The Next.js page is valuable as a UX reference, but almost every function in it is bound to Cognito endpoints, presigned S3 and the old `/v1` contract. Rewriting the data layer would touch nearly every line, so a clean React + Vite app (React is already the legacy framework) is less work and more maintainable. Vite produces a static bundle that Nginx serves directly, without relying on Next.js export quirks (`trailingSlash`, `assetPrefix`). The legacy app stays in `frontend/` for reference.

## 6. Proposed final three-service architecture

```
                 ┌───────────────────────────── docker network: dusttrack ─────────────────────────────┐
 Browser ──:8080─┤ frontend (Nginx, non-root)                                                          │
                 │   /          → React static bundle                                                  │
                 │   /api/*     → reverse proxy ──► backend (FastAPI :8000)                            │
                 │                                  │  SQLite  (volume: dusttrack-db)                  │
                 │                                  │  Images  (volume: dusttrack-uploads, rw)         │
                 │                                  └─HTTP──► ai-service (FastAPI :8001, NOT published)│
                 │                                              │ reads images (same volume, ro)       │
                 │                                              └─► provider: mock | bedrock (Converse) │
                 └─────────────────────────────────────────────────────────────────────────────────────┘
```

Each service has its own Dockerfile and image (`dusttrack-frontend`, `dusttrack-backend`, `dusttrack-ai`) and its own health endpoint. Each can be scaled on its own. See `docs/ARCHITECTURE.md` for details.

## 7. Implementation plan (executed)

1. Write this audit.
2. Backend service: config, repositories (SQLite), local image storage, image validation, local auth adapter, priority engine, AI client, inspection workflow, routes, tests.
3. AI service: request and response schemas, mock and Bedrock providers, image source, prompt, output validation, error mapping, tests.
4. Frontend: Vite + React app (login, inspector and supervisor dashboards), Nginx config, Dockerfile.
5. Dockerfiles (multi-stage, non-root), `.dockerignore` files, `docker-compose.yml` with health checks and volumes.
6. Cross-service integration tests and an end-to-end smoke test against the running stack.
7. Documentation set and final report.

## 8. Known risks and dependencies

| Risk | Mitigation |
| --- | --- |
| Bedrock access is not available on the reviewer's machine | Default `AI_PROVIDER=mock`, clearly labelled as simulated in the API and the UI |
| `apac.amazon.nova-lite-v1:0` inference profile may not be enabled in the account or region | `python -m dusttrack_ai.verify_bedrock` checks the profile and makes a test Converse call; model ID is configurable |
| Background processing runs inside the backend process; a crash mid-analysis could leave an inspection `PROCESSING` | Startup recovery marks stale `PENDING` and `PROCESSING` inspections `FAILED` (retryable) with a clear reason. Phase 2 can move to SQS or a job queue if needed |
| SQLite allows a single writer | Fine for local use. Interfaces are ready for a DynamoDB adapter in Phase 2. The backend runs one replica locally |
| Local auth adapter is not production-grade | Documented as dev-only. Cognito JWT adapter planned for Phase 2 |
| Mobile photos larger than the Bedrock 3.75 MB image limit | Frontend downsizes large images in the browser before upload; backend enforces the limit |
