# AI Inference Architecture: Ollama + Qwen2.5-VL-3B-Instruct

## 1. Overview

DustTrack has exactly **three application microservices** (frontend, backend, AI) and **one supporting inference service** (Ollama). Ollama is infrastructure: it has no DustTrack business logic, it only serves the model.

```
                Docker Compose (local)                          AWS EKS (namespace dusttrack)
┌──────────────────────────────────────────────┐   ┌─────────────────────────────────────────────────┐
│ frontend ──▶ backend ──▶ ai-service           │   │ frontend ──▶ backend ──▶ ai-service             │
│                              │                │   │                              │                  │
│                 http://ollama:11434           │   │           http://ollama-inference:11434          │
│                              ▼                │   │                              ▼                  │
│                    ollama container           │   │             ollama Deployment (1 pod)           │
│               (official ollama/ollama)        │   │   initContainer model-init + ollama container    │
│                              │                │   │                              │                  │
│              volume ollama-models             │   │             PVC ollama-models (EBS gp3)         │
│          └─ qwen2.5vl:3b-q4_K_M (3.2 GB)      │   │          └─ qwen2.5vl:3b-q4_K_M (3.2 GB)        │
└──────────────────────────────────────────────┘   └─────────────────────────────────────────────────┘
```

| | Local Docker Compose | AWS EKS |
| --- | --- | --- |
| `AI_PROVIDER` | `ollama` | `ollama` |
| `OLLAMA_BASE_URL` | `http://ollama:11434` (Compose service DNS) | `http://ollama-inference:11434` (ClusterIP Service DNS) |
| `OLLAMA_MODEL` | `qwen2.5vl:3b-q4_K_M` | `qwen2.5vl:3b-q4_K_M` |
| Ollama runtime | container from `ollama/ollama:0.40.21` | Deployment from `ollama/ollama:0.40.21` |
| Model storage | Docker named volume `ollama-models` | PersistentVolumeClaim `ollama-models` |
| Initialisation | `ensure-model.sh serve` as the container entrypoint | `ensure-model.sh init` in an initContainer |
| "Ready" signal | Compose health check `ollama show <model>` | readiness probe `ollama show <model>` |
| AI service image | `dusttrack-ai` | the **same** `dusttrack-ai` image (from ECR) |

No Windows-hosted Ollama, no `host.docker.internal`, no model weights or Ollama binaries in any DustTrack image.

## 2. The model

| Property | Value | How it was verified |
| --- | --- | --- |
| Model | Qwen2.5-VL-3B-Instruct (vision-language, instruction-tuned) | Ollama library `qwen2.5vl` |
| Ollama tag | **`qwen2.5vl:3b-q4_K_M`** | registry manifest `registry.ollama.ai/v2/library/qwen2.5vl/manifests/3b-q4_K_M` |
| Quantisation | **Q4_K_M** (GGUF) | model config blob: `file_type: Q4_K_M`, `model_format: gguf`, `model_family: qwen25vl` |
| Size | 3.2 GB (3.8 B parameters including the vision encoder) | manifest layer size; `ollama list` |
| Same as `qwen2.5vl:3b`? | yes, identical model layer digest | both manifests compared |

The explicit `-q4_K_M` tag is used so the quantisation is visible in configuration and cannot change silently if the default `3b` tag is repointed.

## 3. AI microservice integration

`services/ai-service/dusttrack_ai/`:

| Module | Role |
| --- | --- |
| `ollama.py` | `OllamaProvider`: builds the `/api/chat` request, timeouts, connection handling, error mapping, readiness |
| `providers.py` | `AIProvider` protocol, strict output parsing, PM2.5/PM10 claim filter, `build_provider` (Ollama only) |
| `prompt.py` | system prompt + severity rubric + exact JSON shape (unchanged) |
| `schemas.py` | API contract (`AssessRequest`, `AssessResponse`) and the model-output schema (`ModelAssessment`) |
| `main.py` | `POST /internal/v1/assess`, `GET /health` (liveness), `GET /ready` (Ollama + model) |

The public contract `POST /internal/v1/assess` is unchanged: same request, same response fields (`provider` is now `"ollama"`, `simulated` is always `false`).

### Request to Ollama

```json
POST {OLLAMA_BASE_URL}/api/chat
{
  "model": "qwen2.5vl:3b-q4_K_M",
  "stream": false,
  "messages": [
    {"role": "system", "content": "<rules: visible dust only, no PM2.5/PM10 numbers, JSON only>"},
    {"role": "user", "content": "<rubric + road context + JSON shape>", "images": ["<base64 photo>"]}
  ],
  "format": { "type": "object", "properties": { "severity": {"enum": ["LOW","MEDIUM","HIGH"]}, ... }, "required": [...] },
  "options": {"temperature": 0, "num_predict": 600, "num_ctx": 8192},
  "keep_alive": "30m"
}
```

* `format` is a JSON schema (Ollama structured outputs), so the model is constrained to the assessment shape. The reply is still validated strictly with Pydantic, measurement claims are removed, and one repair request is made if the JSON is invalid.
* The image travels inline (base64). Ollama needs no access to the photo store, and no shared volume between AI and Ollama.

### Errors (never a fake result)

| Situation | AI service response | Backend inspection |
| --- | --- | --- |
| Ollama unreachable (after 1 reconnect) | 503 `OLLAMA_UNAVAILABLE` | `FAILED`, retryable |
| Model not present yet | 503 `OLLAMA_MODEL_NOT_READY` | `FAILED`, retryable |
| Inference slower than `OLLAMA_TIMEOUT_SECONDS` / total deadline | 504 `OLLAMA_TIMEOUT` | `FAILED`, retryable |
| Ollama 5xx (e.g. not enough memory) | 503 `OLLAMA_ERROR` with Ollama's reason | `FAILED`, retryable |
| Ollama rejects the request (4xx) | 502 `OLLAMA_BAD_REQUEST` | `FAILED` |
| Invalid JSON twice / truncated | 502 `INVALID_MODEL_RESPONSE` | `FAILED`, retryable |

The Bedrock, OpenRouter and mock providers were removed from the code; the configuration accepts only `AI_PROVIDER=ollama`, and the backend rejects any assessment whose `provider` is not `ollama`.

## 4. Model initialisation lifecycle

One script, `k8s/ollama/ensure-model.sh`, runs inside the **official** image in both environments:

```
start "ollama serve"
   │
   ▼
wait until `ollama list` answers (max OLLAMA_STARTUP_WAIT_SECONDS=120)
   │
   ▼
`ollama show $OLLAMA_MODEL` ── present ──▶ log "no download"
   │ missing
   ▼
`ollama pull $OLLAMA_MODEL` (up to 5 attempts, 15/30/45/60 s backoff)
   │
   ▼
verify `ollama show` ── fails ──▶ exit 1 (Compose restarts it / Kubernetes init fails visibly)
   │ ok
   ▼
mode serve: keep serving (Compose)        mode init: stop server, exit 0 (Kubernetes initContainer)
```

**Gating traffic until the model is ready**

* Compose: the `ollama` health check is `ollama show "$OLLAMA_MODEL"`. A started container is not "healthy" until the model exists; `ai-service` uses `depends_on: condition: service_healthy`, and `backend`/`frontend` depend on `ai-service`. `start_period: 60m` covers the first download.
* EKS: the main container only starts after the init container succeeded, and its readiness probe repeats `ollama show`, so the `ollama-inference` Service has no endpoint before the model is present.
* AI service: `GET /ready` returns 503 until Ollama answers and the model is listed (`/api/version` + `/api/show`); it is the AI pod's readiness probe on EKS. `GET /health` stays a pure liveness check, so an Ollama restart never restarts AI pods.

## 5. Persistent model storage

* Ollama stores models in `/root/.ollama/models` (blobs + manifests). That directory is the Docker volume `ollama-models` locally and the PVC `ollama-models` on EKS.
* The model is downloaded once. Container restarts, `docker compose down`/`up`, pod restarts and rescheduling (same AZ) reuse it.
* Deleting the volume (`docker compose down -v`) or the PVC forces one new download on the next start.

## 6. Inference request lifecycle

```
1. Inspector uploads a photo            browser ─PUT─▶ backend (validated, stored in uploads volume/PVC)
2. Inspection submitted                 backend returns 202, status PENDING; background task starts
3. Backend → AI service                 POST /internal/v1/assess {inspection_id, image_reference, context}
4. AI service reads the photo           read-only uploads mount, path-traversal safe, magic-byte check
5. AI service → Ollama                  POST /api/chat (image base64, JSON schema, temperature 0)
6. Ollama → Qwen2.5-VL                  loads the model on first use (kept for OLLAMA_KEEP_ALIVE), CPU inference
7. AI service validates                 Pydantic + measurement-claim filter (+1 repair request if needed)
8. Backend validates again, persists    assessment + rule-based priority score → status COMPLETED
   (or FAILED with an OLLAMA_* code; the photo and record are kept and can be retried)
9. UI polling shows the result          badge "Qwen2.5-VL", explanation, observations, priority
```

Timeout chain: `OLLAMA_TIMEOUT_SECONDS 240` < `OLLAMA_TOTAL_DEADLINE_SECONDS 280` < backend `AI_SERVICE_TIMEOUT_SECONDS 300` (< stale-processing sweep 5 min).

## 7. Network boundaries

| From → To | Compose | EKS |
| --- | --- | --- |
| browser → frontend | published port 8080 | ALB ingress (optional) |
| frontend → backend | network `edge` | NetworkPolicy `backend-from-frontend` |
| backend → ai-service | network `ai` (internal, no internet) | NetworkPolicy `ai-from-backend` |
| ai-service → ollama | network `inference` (internal, no internet) | NetworkPolicy `ollama-from-ai-only` |
| ollama → internet (model pull) | network `ollama-egress` | node egress (NAT) |
| host → ollama (debug) | `127.0.0.1:11435` only | none (use `kubectl port-forward` if needed) |

Frontend and backend cannot reach Ollama in either environment. The AI service has no internet access locally.
