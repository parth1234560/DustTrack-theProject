# AI Integration: Ollama + Qwen2.5-VL

The AI service has exactly **one** provider: a self-hosted **Qwen2.5-VL-3B-Instruct** (GGUF, **Q4_K_M**) served by the official **Ollama** image. It sits behind the unchanged contract `POST /internal/v1/assess`.

| Setting | Value |
| --- | --- |
| `AI_PROVIDER` | `ollama` (the only accepted value; anything else fails at startup) |
| `OLLAMA_BASE_URL` | `http://ollama:11434` in Docker Compose, `http://ollama-inference:11434` on EKS |
| `OLLAMA_MODEL` | `qwen2.5vl:3b-q4_K_M` |

The earlier mock, Amazon Bedrock and OpenRouter providers were removed; see [DEVELOPMENT_DECISIONS.md](DEVELOPMENT_DECISIONS.md). Container topology, model initialisation, storage and network boundaries are in [AI_INFERENCE_ARCHITECTURE.md](AI_INFERENCE_ARCHITECTURE.md).

## 1. Decision: a pretrained vision-language model, not a trained one

DustTrack does **not** train or fine-tune anything: no PyTorch or TensorFlow in the application images and no labelled dataset. Visual assessment uses a pretrained multimodal model, run by Ollama in its own container. The application images contain no model weights and no Ollama binary; the model lives in a persistent volume (Compose) or PVC (EKS).

* There is no labelled road-dust dataset to train on.
* The output has to be *explainable text* (observations and a recommendation), not just a class label.
* The model name is one environment variable; the prompt, validation and safety filter (`prompt.py`, `schemas.py`, `providers.py`) are provider-independent.

## 2. What the AI is and is not allowed to say

* It assesses **visible** dust, soil, sand and debris on the road surface and shoulders.
* It must **not** state or estimate PM2.5, PM10, AQI, µg/m³ or any measured pollution value. This is enforced in three places:
  1. The system prompt forbids it.
  2. `remove_measurement_claims()` drops any observation that mentions such values, and rejects the whole response if the recommendation does.
  3. Every API response and UI view carries a disclaimer.
* Output is an **assessment requiring supervisor review**. The priority score is computed by a business rule in the backend, never by the model.

## 3. Request flow

```
backend ── POST /internal/v1/assess {inspection_id, image_reference, media_type, context} ──► ai-service
ai-service: resolve reference inside IMAGE_ROOT (path-traversal safe) → check size and magic bytes
          → POST {OLLAMA_BASE_URL}/api/chat
             {model: "qwen2.5vl:3b-q4_K_M", stream: false, keep_alive: "30m",
              messages: [{role: system, content: SYSTEM_PROMPT},
                         {role: user, content: USER_PROMPT, images: ["<base64>"]}],
              format: <JSON schema of the assessment>,
              options: {temperature: 0, num_predict: 600, num_ctx: 8192}}
          → parse message.content → strict schema validation → measurement-claim filter → AssessResponse
```

The backend validates the response **again** against its own schema (`schemas/ai.py`, which only accepts `provider: "ollama"`) and checks that `inspection_id` matches before persisting it.

## 4. Prompt (`services/ai-service/dusttrack_ai/prompt.py`)

* **System prompt:** sets the role (visual inspection assistant for a municipal cleaning team) and the strict rules (visible content only, no pollution numbers, output is reviewed by a human, one JSON object only).
* **User prompt:**
  * An anchored **severity rubric**: LOW = mostly clean or a thin patchy film; MEDIUM = a clearly visible layer or loose soil in patches; HIGH = thick or widespread dust, material piles, or dust raised by traffic.
  * An explicit **escape hatch**: if the road is not clearly visible (wrong subject, dark, blurred), the model returns `road_visible: false`, `severity: LOW` and `confidence: LOW` and explains why.
  * Optional **context** (road name and category only; other keys are dropped). The model is told this context must not override what it sees.
  * The exact **JSON shape** to return.
* **Temperature 0** for repeatable outputs.
* **Structured outputs:** the request's `format` field carries the JSON schema below, so Ollama constrains decoding to it (`OLLAMA_STRUCTURED_OUTPUT=true`; set it to `false` to fall back to plain JSON mode). Server-side validation still runs on every answer.

### Model output schema (validated strictly)

```json
{
  "road_visible": true,
  "severity": "LOW | MEDIUM | HIGH",
  "observations": ["1–6 non-empty strings, ≤ 200 chars each"],
  "recommended_action": "3–300 chars",
  "explanation": "3–600 chars: why this severity, citing what is visible",
  "assessment_confidence": "LOW | MEDIUM | HIGH"
}
```

Code fences and leading or trailing prose are stripped, and enum case is normalised. Anything else (missing keys, unknown severity, empty observations, non-JSON, truncation at `num_predict` (`done_reason: "length"`)) is rejected. The model is asked **once more** with a short repair instruction (`OLLAMA_PARSE_ATTEMPTS=2`); if the second answer is also invalid, the service returns `502 INVALID_MODEL_RESPONSE`, which the backend stores as `FAILED` (retryable).

`assessment_confidence` is qualitative (LOW/MEDIUM/HIGH); the service never reports a numeric probability. The measurement-claim filter also removes any sentence in `explanation` that states a PM2.5/PM10/AQI-style value.

`requires_human_review` is computed, not taken from the model. It is `true` when the road is not visible, when confidence is below HIGH, or when severity is HIGH (because HIGH drives crew dispatch).

## 5. Failure handling

| Situation | AI service response | Backend result |
| --- | --- | --- |
| Ollama unreachable (connection refused, DNS) | one reconnect attempt (`OLLAMA_CONNECT_RETRIES=1`), then 503 `OLLAMA_UNAVAILABLE` naming the base URL | `FAILED`, retryable |
| Model not pulled yet (Ollama 404) | 503 `OLLAMA_MODEL_NOT_READY` | `FAILED`, retryable |
| Inference slower than `OLLAMA_TIMEOUT_SECONDS` (240 s) or the total deadline (280 s) | 504 `OLLAMA_TIMEOUT` (not retried, to avoid queueing a second slow CPU inference) | `FAILED`, retryable |
| Ollama 5xx (e.g. out of memory loading the model) | 503 `OLLAMA_ERROR` with Ollama's reason | `FAILED`, retryable |
| Other Ollama 4xx | 502 `OLLAMA_BAD_REQUEST` | `FAILED` |
| Invalid or truncated model output (twice) | 502 `INVALID_MODEL_RESPONSE` | `FAILED`, retryable |
| AI service down or slower than `AI_SERVICE_TIMEOUT_SECONDS` (300 s) | n/a | `AI_UNAVAILABLE` / `AI_TIMEOUT` |

**There is no fallback.** A failure is visible as `FAILED` with a reason and can be retried by the inspector or a supervisor; the photo and record are kept. No simulated or rule-based result is ever produced, and no other model or provider is tried.

Logs carry provider, model, error category, `done_reason` and timings. They never contain image bytes or base64 data (covered by a test).

## 6. Readiness

| Endpoint | Meaning |
| --- | --- |
| `GET /health` | Liveness: the AI process is up. Always 200 while the process runs; reports provider, model and base URL. |
| `GET /ready` | 200 only when Ollama answers `/api/version` **and** `/api/show` finds the configured model; otherwise 503 with `ollama_reachable`, `model_available` and an error. Used as the Kubernetes readiness probe. |

## 7. Settings

| Variable | Default | Purpose |
| --- | --- | --- |
| `OLLAMA_BASE_URL` | required | Ollama API base URL |
| `OLLAMA_MODEL` | required | Model tag |
| `OLLAMA_TIMEOUT_SECONDS` | `240` | Read timeout for one `/api/chat` call |
| `OLLAMA_CONNECT_TIMEOUT_SECONDS` | `5` | Connect timeout |
| `OLLAMA_TOTAL_DEADLINE_SECONDS` | `280` | Upper bound for all attempts of one assessment |
| `OLLAMA_CONNECT_RETRIES` | `1` | Reconnects after a transport error |
| `OLLAMA_PARSE_ATTEMPTS` | `2` | Attempts including one repair prompt |
| `OLLAMA_NUM_PREDICT` / `OLLAMA_NUM_CTX` | `600` / `8192` | Output-token cap and context window (the image alone needs several hundred tokens) |
| `OLLAMA_KEEP_ALIVE` | `30m` | How long Ollama keeps the model in memory after a request |
| `OLLAMA_STRUCTURED_OUTPUT` | `true` | Send the JSON schema as `format` |

## 8. Tests

* `services/ai-service/tests/test_ollama.py`: request shape, structured output, repair, truncation, PM-claim filter, timeout and connection mapping, 404/5xx/4xx mapping, deadline, log hygiene, `/ready`, end-to-end through the FastAPI app. Ollama is replaced by `httpx.MockTransport`.
* `tests/integration/test_backend_ai_integration.py`: real backend ↔ real AI service ↔ mocked Ollama HTTP, including "Ollama down → FAILED → retry succeeds" and "model not pulled yet".
* `services/ai-service/tests_live/test_ollama_live.py`: one real inference against a running Ollama, only with `RUN_OLLAMA_LIVE=1` (see [LOCAL_SETUP.md](LOCAL_SETUP.md)).
