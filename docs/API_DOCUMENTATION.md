# DustTrack API Documentation

* **Base URL:** `http://localhost:8080/api` (through Nginx). All paths below are relative to `/api`.
* **Interactive docs:** <http://localhost:8080/api/docs> (Swagger UI). The OpenAPI JSON is at `/api/openapi.json`.
* **Auth:** `Authorization: Bearer <access_token>` from `POST /auth/login`. Every route except `/health` and `/auth/login` requires it.
* **Format:** JSON in `snake_case`, ISO-8601 UTC timestamps.
* **Errors:** always use this envelope:

```json
{ "error": { "code": "SEGMENT_NOT_FOUND", "message": "Road segment not found" } }
```

Validation errors (422) add `details: [{field, message}]`.

> This `/api` contract replaces the legacy `/v1` Lambda contract (`docs/api-contract.md`). It keeps the same two-step upload model (request an upload URL, `PUT` the bytes, submit), so an S3 adapter can slot in later.

## Endpoints

| Method | Path | Role | Purpose |
| --- | --- | --- | --- |
| GET | `/health` | public | Backend health (database + AI reachability) |
| POST | `/auth/login` | public | Sign in (local dev adapter) |
| GET | `/auth/me` | any | Current user |
| GET | `/segments` | any | List road segments with latest-inspection summary |
| GET | `/segments/{id}` | any | Segment details |
| POST | `/inspections/upload-url` | inspector | Prepare an image upload |
| PUT | `/uploads/{upload_id}` | inspector | Upload image bytes (local storage adapter) |
| POST | `/inspections` | inspector | Submit an inspection (202, async AI) |
| GET | `/inspections` | any | List inspections (inspectors: own only) |
| GET | `/inspections/{id}` | any* | Inspection details incl. assessment and priority |
| GET | `/inspections/{id}/image` | any* | The inspection photo |
| POST | `/inspections/{id}/retry` | any* | Re-run AI for a `FAILED` inspection |
| POST | `/inspections/{id}/review` | supervisor | Confirm or override severity |
| GET | `/dashboard/stats` | supervisor | Dashboard statistics |

\* Inspectors only for their own inspections. Other IDs return 404.

---

### GET /health

`200` when the database is reachable, `503` otherwise. An unreachable AI service is reported but does **not** fail the health check: inspections are still accepted and can be retried later.

```json
{ "status": "ok", "service": "dusttrack-backend", "version": "1.0.0",
  "checks": { "database": "ok", "ai_service": "ok" } }
```

### POST /auth/login

```json
// request
{ "username": "inspector1", "password": "inspector-demo" }
// 200
{ "access_token": "eyJ…", "token_type": "bearer", "expires_at": "2026-12-10T23:00:00Z",
  "user": { "id": "USR-INSPECTOR-1", "username": "inspector1", "display_name": "Demo Inspector", "role": "inspector" },
  "auth_mode": "local" }
```

`401 INVALID_CREDENTIALS` is returned for both an unknown user and a wrong password.

With `AUTH_MODE=cognito` (EKS) the same request is checked by Amazon Cognito: `access_token` is the Cognito **ID token** (RS256), `user.id` is the Cognito `sub`, the role comes from the user's Cognito group and `auth_mode` is `"cognito"`. Extra errors: `401 PASSWORD_CHANGE_REQUIRED` (user still has a temporary password), `403 FORBIDDEN` (user in no DustTrack group), `503 AUTH_UNAVAILABLE` (Cognito unreachable).

### GET /segments

```json
{ "total": 8, "items": [ {
    "id": "SEG-004", "name": "Bawana Road (DTU stretch)", "ward": "WARD-05", "road_category": "ARTERIAL",
    "length_km": 1.8, "latitude": 28.7468, "longitude": 77.1135,
    "coordinates": [[77.104, 28.7442], [77.1135, 28.7468], [77.123, 28.7449]],
    "description": "Arterial road with freight traffic …",
    "inspection_count": 1,
    "latest_inspection": { "inspection_id": "INS-5BA02BEEEC", "status": "COMPLETED", "severity": "HIGH",
                           "priority_score": 85, "priority_category": "HIGH", "created_at": "…" } } ] }
```

`coordinates` are GeoJSON order, `[longitude, latitude]`. For inspectors, `latest_inspection` and `inspection_count` reflect only their own inspections.

### POST /inspections/upload-url

```json
// request: content_type ∈ image/jpeg | image/png | image/webp
{ "content_type": "image/jpeg" }
// 201
{ "upload_id": "8cbeabe957ba4f4ab70b90a64af9c55f", "upload_url": "/uploads/8cbeabe957ba4f4ab70b90a64af9c55f",
  "method": "PUT", "content_type": "image/jpeg", "max_bytes": 3750000,
  "expires_at": "2026-12-10T15:20:41Z", "storage": "local" }
```

A **relative** `upload_url` is relative to the API base. An **absolute** URL (a future S3 presigned URL) is used as-is, without the bearer token.

### PUT /uploads/{upload_id}

The body is the raw image bytes (not multipart). `Content-Type` must equal the declared type.

| Status | Code | When |
| --- | --- | --- |
| 200 | — | `{ "upload_id", "status": "UPLOADED", "size_bytes" }` |
| 400 | `EMPTY_UPLOAD` | Empty body |
| 404 | `UPLOAD_NOT_FOUND` | Unknown slot or another user's slot |
| 409 | `UPLOAD_ALREADY_COMPLETED` | Slot already used |
| 410 | `UPLOAD_EXPIRED` | Slot older than `UPLOAD_URL_TTL_SECONDS` |
| 413 | `FILE_TOO_LARGE` / `IMAGE_TOO_LARGE` | Over `MAX_UPLOAD_BYTES` / pixel limit |
| 415 | `UNSUPPORTED_IMAGE` / `CONTENT_TYPE_MISMATCH` / `CORRUPT_IMAGE` | Not an image; bytes ≠ declared type; cannot be decoded |

### POST /inspections

```json
// request
{ "segment_id": "SEG-004", "upload_id": "8cbeabe9…", "notes": "Dust on shoulder",
  "inspector_dust_rating": 2, "latitude": 28.7468, "longitude": 77.1135 }
```

`inspector_dust_rating` (0–3), `latitude`/`longitude` and `notes` are optional.

The response is **`202 Accepted`** with the inspection (`status: "PENDING"`). The AI assessment runs in the background, so poll `GET /inspections/{id}` until `status` is `COMPLETED` or `FAILED`.

Errors: `404 SEGMENT_NOT_FOUND`, `404 UPLOAD_NOT_FOUND`, `409 UPLOAD_INCOMPLETE` (image not uploaded yet), `409 UPLOAD_ALREADY_USED`, `422 VALIDATION_ERROR`.

### GET /inspections

Query parameters (all optional):

| Param | Values |
| --- | --- |
| `severity` | `LOW` / `MEDIUM` / `HIGH`. Effective severity: the supervisor review if present, otherwise the AI |
| `status` | `PENDING` / `PROCESSING` / `COMPLETED` / `FAILED` |
| `priority_category` | `LOW` / `MEDIUM` / `HIGH` |
| `segment_id` | Filter to one segment |
| `sort` | `newest` (default) or `priority` |
| `limit` | 1–200, default 50 |
| `offset` | ≥ 0 |

Response: `{ "items": [Inspection…], "total", "limit", "offset" }`.

### GET /inspections/{id}

```json
{
  "id": "INS-5BA02BEEEC", "segment_id": "SEG-004", "segment_name": "Bawana Road (DTU stretch)",
  "inspector_id": "USR-INSPECTOR-1", "status": "COMPLETED", "notes": "E2E smoke test",
  "inspector_dust_rating": 2, "latitude": 28.7468, "longitude": 77.1135, "attempts": 1,
  "failure_code": null, "failure_reason": null,
  "image_url": "/inspections/INS-5BA02BEEEC/image",
  "effective_severity": "HIGH",
  "assessment": {
    "severity": "MEDIUM",
    "observations": ["Visible layer of loose dust along the road edge", "…"],
    "recommended_action": "Schedule mechanical sweeping of this segment",
    "explanation": "Loose dust is clearly visible in patches along the shoulder but the lane itself is mostly clear.",
    "assessment_confidence": "MEDIUM", "requires_human_review": true,
    "model": "qwen2.5vl:3b-q4_K_M", "provider": "ollama", "simulated": false,
    "assessed_at": "…",
    "disclaimer": "Visual AI assessment of visible dust and debris only. It is not a PM2.5/PM10 or any other measured air-quality value. Supervisor review is required before acting."
  },
  "review": { "severity": "HIGH", "notes": "Confirmed on site", "reviewer_id": "USR-SUPERVISOR-1", "reviewed_at": "…" },
  "priority": {
    "score": 85, "category": "HIGH", "basis": "supervisor_review",
    "factors": [
      { "name": "dust_severity", "value": "HIGH", "points": 60, "explanation": "HIGH severity from the supervisor review" },
      { "name": "assessment_confidence", "value": "x1", "points": 0, "explanation": "No confidence discount applied" },
      { "name": "road_importance", "value": "ARTERIAL", "points": 25, "explanation": "Arterial road" },
      { "name": "inspection_age", "value": "0.0 days", "points": 0, "explanation": "+2 per day unresolved, max 15" }
    ],
    "note": "Calculated by a documented business rule, not by AI."
  },
  "created_at": "…", "updated_at": "…"
}
```

`assessment` and `priority` are `null` until the inspection is `COMPLETED`. `explanation` says why the model chose the severity (it may be `""` for records created before the field existed). `provider` is always `"ollama"`, `simulated` is `false` and `model` is the configured Ollama model (`qwen2.5vl:3b-q4_K_M`). Records created before the switch to Ollama keep their original `provider` value.

`failure_code` values: `AI_TIMEOUT`, `AI_UNAVAILABLE`, `AI_INVALID_RESPONSE`, `AI_ERROR`, `INTERNAL_ERROR`, `PROCESSING_INTERRUPTED`, or the AI service's own code (for example `OLLAMA_UNAVAILABLE`, `OLLAMA_MODEL_NOT_READY`, `OLLAMA_TIMEOUT`, `OLLAMA_ERROR`, `INVALID_MODEL_RESPONSE`, `UNAUTHORIZED`).

### POST /inspections/{id}/retry

Only valid for `FAILED` inspections (otherwise `409 NOT_RETRYABLE`). It returns `202`, increments `attempts`, and the AI runs again.

### POST /inspections/{id}/review (supervisor)

```json
{ "severity": "LOW", "notes": "Shadow, not dust" }
```

Only valid for `COMPLETED` inspections (otherwise `409 NOT_REVIEWABLE`). The original AI assessment is kept unchanged; the review overrides the effective severity and recalculates priority. Reviews can be updated.

### GET /dashboard/stats (supervisor)

```json
{ "total_inspections": 7,
  "by_status": { "PENDING": 0, "PROCESSING": 0, "COMPLETED": 6, "FAILED": 1 },
  "by_severity": { "LOW": 1, "MEDIUM": 4, "HIGH": 1 },
  "by_priority": { "LOW": 1, "MEDIUM": 4, "HIGH": 1 },
  "awaiting_review": 5, "average_priority_score": 52.0,
  "segments_total": 8, "segments_inspected": 2,
  "top_priority_segments": [ { "segment_id": "SEG-004", "segment_name": "Bawana Road (DTU stretch)", "ward": "WARD-05",
                               "inspection_id": "INS-…", "priority_score": 51, "priority_category": "MEDIUM" } ],
  "ai_provider_counts": { "ollama": 6 } }
```

`top_priority_segments` ranks each road by its **latest** completed inspection.

---

## Internal AI service API (not publicly routed)

Reachable only on the Compose `ai` network at `http://ai-service:8001` (on EKS, the ClusterIP Service `ai-service:8001`, which NetworkPolicy opens to backend pods only). Its Swagger UI is at `/docs` inside that network.

### GET /health

Liveness only; does not call Ollama.

```json
{ "status": "ok", "service": "dusttrack-ai", "version": "1.0.0",
  "provider": "ollama", "model": "qwen2.5vl:3b-q4_K_M", "simulated": false,
  "base_url": "http://ollama:11434" }
```

### GET /ready

Readiness: 200 when Ollama answers and the configured model is present, otherwise **503**.

```json
{ "status": "ready", "ollama_reachable": true, "model_available": true,
  "model": "qwen2.5vl:3b-q4_K_M", "base_url": "http://ollama:11434",
  "ollama_version": "0.40.21", "quantization": "Q4_K_M", "parameter_size": "3.8B" }
```

While the model is still downloading, the body has `"status": "not_ready"`, `"model_available": false` and an `error` text.

### POST /internal/v1/assess

If `INTERNAL_API_TOKEN` is set, the request needs the header `X-Internal-Token`.

```json
// request: exactly one of image_reference / image_base64
{ "inspection_id": "INS-1001", "image_reference": "inspections/<upload-id>/photo.jpg",
  "media_type": "image/jpeg", "context": { "road_name": "Bawana Road", "road_category": "ARTERIAL" } }
// 200
{ "inspection_id": "INS-1001", "severity": "HIGH",
  "observations": ["Thick dust layer along the left shoulder", "Loose sand near the kerb"],
  "recommended_action": "Prioritize mechanical sweeping of this segment",
  "explanation": "A continuous layer of loose dust covers most of the visible shoulder and is spreading into the lane.",
  "assessment_confidence": "MEDIUM", "requires_human_review": true,
  "model": "qwen2.5vl:3b-q4_K_M", "provider": "ollama", "simulated": false,
  "disclaimer": "Visual assessment of visible dust/debris only; not a PM2.5/PM10 or air-quality measurement. Supervisor review required." }
```

| Status | Codes |
| --- | --- |
| 400 | `INVALID_IMAGE_REFERENCE`, `EMPTY_IMAGE` |
| 401 | `UNAUTHORIZED` |
| 404 | `IMAGE_NOT_FOUND` |
| 413 | `IMAGE_TOO_LARGE` |
| 415 | `MEDIA_TYPE_MISMATCH` |
| 422 | `VALIDATION_ERROR` |
| 502 | `INVALID_MODEL_RESPONSE` (invalid or truncated output twice), `OLLAMA_BAD_REQUEST` |
| 503 | `OLLAMA_UNAVAILABLE` (cannot connect; message names the base URL), `OLLAMA_MODEL_NOT_READY` (model not pulled yet), `OLLAMA_ERROR` (Ollama 5xx, e.g. out of memory) |
| 504 | `OLLAMA_TIMEOUT` (`OLLAMA_TIMEOUT_SECONDS` / `OLLAMA_TOTAL_DEADLINE_SECONDS`) |

The backend treats 5xx as retryable and 4xx as request problems.
