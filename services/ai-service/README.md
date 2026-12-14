# DustTrack AI service

Takes a road photo, asks the vision model about it, and returns a checked dust assessment.

It is a small FastAPI app with **no model inside**. The model (Qwen2.5-VL-3B) runs in a separate Ollama pod, and this service calls it over HTTP. Only the backend may call this service.

```mermaid
flowchart LR
  be[backend] -->|POST /internal/v1/assess| main[main.py]
  main -->|load photo| img[image_source.py]
  main -->|assess| oll[ollama.py]
  oll -->|build prompt| pr[prompt.py]
  oll -->|POST /api/chat| o[(Ollama)]
  oll -->|check answer| prov[providers.py]
```

## What each file does

All files are in [`dusttrack_ai/`](dusttrack_ai).

| File | Job |
| --- | --- |
| [`main.py`](dusttrack_ai/main.py) | Creates the app and its routes, checks the internal token, and turns errors into clean JSON replies |
| [`config.py`](dusttrack_ai/config.py) | Reads all settings from environment variables and validates them |
| [`schemas.py`](dusttrack_ai/schemas.py) | Defines the shape of the request, the model's answer and the response |
| [`image_source.py`](dusttrack_ai/image_source.py) | Reads the photo from shared storage; blocks unsafe paths, oversized files and wrong file types |
| [`prompt.py`](dusttrack_ai/prompt.py) | Holds the instructions for the model: the severity scale, the rules and the JSON format |
| [`ollama.py`](dusttrack_ai/ollama.py) | Shrinks the photo, calls Ollama, and handles timeouts, one reconnect and one repair attempt |
| [`providers.py`](dusttrack_ai/providers.py) | Validates the model's answer, removes air-quality claims and decides if a person must review it |
| [`__init__.py`](dusttrack_ai/__init__.py) | Holds the version number |

## What happens to one photo

1. `main.py` checks the `X-Internal-Token` header.
2. `image_source.py` loads the photo and checks its size and type.
3. `ollama.py` shrinks it to at most 640 px and sends it to Ollama with the prompt and a JSON schema.
4. `providers.py` checks the answer. If it does not match the format, Ollama gets one chance to correct it.
5. `main.py` returns the assessment, or an error. **It never returns an invented result.**

## Routes

| Route | Purpose |
| --- | --- |
| `POST /internal/v1/assess` | Assess one photo |
| `GET /health` | Is this service running? Does not call Ollama |
| `GET /ready` | Is Ollama reachable, and is the model available? |

## Errors from the model side

| Code | Status | Meaning |
| --- | --- | --- |
| `OLLAMA_UNAVAILABLE` | 503 | Ollama cannot be reached |
| `OLLAMA_MODEL_NOT_READY` | 503 | The model is not downloaded yet |
| `OLLAMA_ERROR` | 503 | Ollama failed, for example out of memory |
| `OLLAMA_TIMEOUT` | 504 | The model took too long |
| `OLLAMA_BAD_REQUEST` | 502 | Ollama rejected the request |
| `INVALID_MODEL_RESPONSE` | 502 | The model's answer could not be used |

## Main settings

| Variable | Default | Purpose |
| --- | --- | --- |
| `OLLAMA_BASE_URL` | required | Address of Ollama |
| `OLLAMA_MODEL` | required | Model tag, `qwen2.5vl:3b-q4_K_M` on EKS |
| `OLLAMA_TIMEOUT_SECONDS` | 240 | Limit for one call to Ollama |
| `OLLAMA_TOTAL_DEADLINE_SECONDS` | 280 | Limit for the whole assessment, including the repair attempt |
| `OLLAMA_NUM_THREAD` | Ollama decides | CPU threads; 2 on EKS |
| `OLLAMA_IMAGE_MAX_SIDE` | 640 | Longest side of the photo sent, in pixels |
| `IMAGE_ROOT` | `/data/uploads` | Folder that holds the photos |
| `INTERNAL_API_TOKEN` | not set | If set, callers must send it |

## Good to know

- **Ollama is the bottleneck.** It handles one photo at a time, so more AI service pods do not make assessments faster.
- **Field order matters.** The model writes its observations before the severity. When severity came first, it tended to guess and then justify the guess.
- **Shrinking the photo does not speed up the model.** It only keeps the request small.
