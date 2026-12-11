# Local Setup (Windows + Docker Desktop)

DustTrack runs locally as **four containers** in Docker Compose:

| Container | Image | Role | Reachable from |
| --- | --- | --- | --- |
| `frontend` | `dusttrack-frontend` (built here) | React UI + Nginx `/api` proxy | your browser: <http://localhost:8080> |
| `backend` | `dusttrack-backend` (built here) | API, SQLite, photo store | frontend only |
| `ai-service` | `dusttrack-ai` (built here) | assessment API; HTTP client of Ollama | backend only |
| `ollama` | `ollama/ollama:0.40.21` (official) | inference runtime with **Qwen2.5-VL-3B-Instruct, Q4_K_M** (`qwen2.5vl:3b-q4_K_M`) | ai-service only (+ host loopback 127.0.0.1:11435 for debugging) |

No Ollama installed on Windows is used, `host.docker.internal` is not used, and no model weights are inside any image: the model is downloaded once into the Docker volume `dusttrack_ollama-models`.

## 1. Prerequisites

| Requirement | Notes |
| --- | --- |
| Windows 10/11 64-bit with WSL 2 | Docker Desktop's default backend |
| Docker Desktop (Compose v2.20+) | verified with Docker Desktop on Windows 11, 16 vCPU / 7.6 GiB assigned |
| **Memory for Docker: at least 8 GB** | Ollama is limited to `OLLAMA_MEMORY=6g`; the model needs about 4-6 GB while answering |
| Disk: about 10 GB free | Ollama image (~3.5 GB compressed GPU-enabled runtime) + model (3.2 GB) + app images |
| Internet on first start | to download the Ollama image and the model (once) |
| Optional: Python 3.10+, Node 22, Chrome/Edge | E2E checks (`tests/e2e`) |

### Docker Desktop configuration

1. *Settings → General*: "Use the WSL 2 based engine" on.
2. Memory: WSL 2 takes up to 50 % of host RAM by default. If Docker shows less than 8 GB (`docker info --format "{{.MemTotal}}"`), create `%UserProfile%\.wslconfig`:
   ```ini
   [wsl2]
   memory=10GB
   processors=8
   ```
   then run `wsl --shutdown` in PowerShell and restart Docker Desktop.
3. If an Ollama app is installed on Windows, it does not matter: DustTrack never calls it. Its port 11434 does not clash, because the container's debug port is 11435.

## 2. Start the four containers

```powershell
cd dtu_hackathon
copy .env.example .env          # optional: passwords, ports, Ollama limits
docker compose up --build -d --wait
```

What happens on the **first** start:

1. `ollama` starts and runs `k8s/ollama/ensure-model.sh serve`: it waits for the Ollama API, sees that `qwen2.5vl:3b-q4_K_M` is not in the volume, **pulls it (~3.2 GB)**, verifies it, then keeps serving.
2. The `ollama` health check (`ollama show qwen2.5vl:3b-q4_K_M`) only passes once the model is present. `--wait` and `depends_on: service_healthy` hold `ai-service`, then `backend`, then `frontend` until then. Allow up to 60 minutes on a slow connection.
3. Follow the download: `docker compose logs -f ollama`.

On **every later start** the script finds the model in the volume and logs `model ... already present in persistent storage; no download`. Startup takes seconds.

| URL | What |
| --- | --- |
| <http://localhost:8080> | Web app (`inspector1` / `inspector-demo`, `supervisor1` / `supervisor-demo`) |
| <http://localhost:8080/api/docs> | Backend Swagger UI |
| <http://localhost:8080/api/health> | Backend health (includes AI service reachability) |
| <http://127.0.0.1:11435/api/tags> | Ollama models (loopback debug port only) |

## 3. Persistent volumes

| Volume | Mounted in | Holds | Removed by |
| --- | --- | --- | --- |
| `dusttrack_ollama-models` | `ollama:/root/.ollama` | the Qwen2.5-VL model (3.2 GB) and Ollama's key | `docker compose down -v` only |
| `dusttrack_dusttrack-db` | `backend:/data/db` | SQLite database | `down -v` |
| `dusttrack_dusttrack-uploads` | backend (rw), ai-service (ro) | inspection photos | `down -v` |

```powershell
docker volume ls --filter name=dusttrack
docker compose exec ollama ollama list          # model present, size, id
```

`docker compose down` keeps everything (no re-download). `docker compose down -v` deletes data **and the model** (the next start downloads it again). To delete only the model: `docker compose down; docker volume rm dusttrack_ollama-models`.

## 4. Test inference

```powershell
# 1. Is the model ready? (no inference)
docker compose exec ai-service python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8001/ready').read().decode())"

# 2. One real end-to-end inspection through the UI path (Python stdlib only)
python tests/e2e/smoke_test.py

# 3. Optional live provider test inside the AI test image (talks to the running ollama container)
docker build --target test -t dusttrack-ai-test services/ai-service
docker run --rm --network dusttrack_inference -e RUN_OLLAMA_LIVE=1 -e OLLAMA_BASE_URL=http://ollama:11434 `
  -e OLLAMA_MODEL=qwen2.5vl:3b-q4_K_M dusttrack-ai-test python -m pytest -p no:cacheprovider tests_live -s

# 4. Talk to Ollama directly from Windows (debug port)
curl.exe http://127.0.0.1:11435/api/tags
```

Inference runs on the CPU: expect tens of seconds per photo (the first request also loads the model into memory). The UI keeps polling until the result arrives.

## 5. Stop and restart

```powershell
docker compose stop            # stop containers, keep them
docker compose start           # start again (no rebuild, no download)
docker compose down            # remove containers and networks, KEEP volumes
docker compose up -d --wait    # start again from the kept volumes
docker compose down -v         # remove everything including the model
```

## 6. Environment variables

### Backend (`dusttrack-backend`)

| Variable | Default (image / Compose) | Description |
| --- | --- | --- |
| `APP_ENV` | `local` | Informational |
| `LOG_LEVEL` | `INFO` | Log level |
| `DATABASE_PATH` | `/data/db/dusttrack.db` | SQLite file (volume `dusttrack-db`) |
| `UPLOAD_DIR` | `/data/uploads` | Photo store (volume `dusttrack-uploads`) |
| `SEED_DEMO_DATA` | `true` | Seed 8 road segments if the table is empty, and create demo users |
| `MAX_UPLOAD_BYTES` | `3750000` | Max image size |
| `MAX_IMAGE_PIXELS` | `40000000` | Decompression-bomb guard |
| `UPLOAD_URL_TTL_SECONDS` | `900` | Upload slot lifetime |
| `AI_SERVICE_URL` | `http://ai-service:8001` | Internal AI service URL |
| `AI_SERVICE_TIMEOUT_SECONDS` | image `60`, Compose `300` | Read timeout for one assessment. Must exceed `OLLAMA_TOTAL_DEADLINE_SECONDS` |
| `INTERNAL_API_TOKEN` | empty | Sent as `X-Internal-Token` if set |
| `STALE_PROCESSING_MINUTES` | `5` | After this, stuck `PENDING`/`PROCESSING` → `FAILED` (retryable) |
| `AUTH_MODE` | `local` | `local` for Compose; `cognito` is used on EKS |
| `AUTH_SECRET` | empty → random per start | HS256 signing key. Set it to keep sessions across restarts |
| `TOKEN_TTL_MINUTES` | `480` | Session length |
| `DEMO_INSPECTOR_PASSWORD` | Compose: `inspector-demo` | Creates or updates `inspector1`. Unset in the image, so no user is created |
| `DEMO_SUPERVISOR_PASSWORD` | Compose: `supervisor-demo` | Creates or updates `supervisor1` |
| `CORS_ORIGINS` | empty | Comma-separated origins. Only needed when the UI runs on another origin |

### AI service (`dusttrack-ai`)

| Variable | Default | Description |
| --- | --- | --- |
| `AI_PROVIDER` | `ollama` | The only accepted value; no other provider, no fallback, no simulated output |
| `OLLAMA_BASE_URL` | **required** (Compose: `http://ollama:11434`) | Ollama endpoint. EKS: `http://ollama-inference:11434` |
| `OLLAMA_MODEL` | **required** (Compose: `qwen2.5vl:3b-q4_K_M`) | Ollama model tag |
| `OLLAMA_TIMEOUT_SECONDS` | `240` | Read timeout of one inference call |
| `OLLAMA_CONNECT_TIMEOUT_SECONDS` | `5` | Connect timeout |
| `OLLAMA_TOTAL_DEADLINE_SECONDS` | `280` | Budget for one assessment, including one JSON-repair request |
| `OLLAMA_CONNECT_RETRIES` | `1` | Reconnect attempts when Ollama is unreachable |
| `OLLAMA_NUM_CTX` | `8192` | Context window (image tokens grow with photo resolution) |
| `OLLAMA_NUM_PREDICT` | `600` | Output token cap |
| `OLLAMA_KEEP_ALIVE` | `30m` | How long Ollama keeps the model in memory after a request |
| `OLLAMA_PARSE_ATTEMPTS` | `2` | Ask once more if the JSON is invalid |
| `OLLAMA_STRUCTURED_OUTPUT` | `true` | Send the JSON schema as Ollama's `format` |
| `IMAGE_ROOT` | `/data/uploads` | Read-only photo store |
| `MAX_IMAGE_BYTES` | `3750000` | Defensive size check |
| `INTERNAL_API_TOKEN` | empty | Require `X-Internal-Token` if set |

### Ollama container (`.env`, read by Compose)

| Variable | Default | Description |
| --- | --- | --- |
| `OLLAMA_IMAGE_TAG` | `0.40.21` | Official image tag (pinned) |
| `OLLAMA_MODEL` | `qwen2.5vl:3b-q4_K_M` | Also used by the init script and health check |
| `OLLAMA_MEMORY` / `OLLAMA_CPUS` | `6g` / `6` | Container limits |
| `OLLAMA_KEEP_ALIVE` | `30m` | Model residency in memory |
| `OLLAMA_DEBUG_PORT` | `11435` | Loopback-only host port |

### Frontend (`dusttrack-frontend`)

| Variable | When | Default | Description |
| --- | --- | --- | --- |
| `BACKEND_URL` | Run time | `http://backend:8000` | Nginx `/api` proxy target |
| `VITE_API_BASE_URL` | Build arg | `/api` | API base the browser uses |
| `VITE_DEV_BACKEND_URL` | `npm run dev` only | `http://localhost:8000` | Vite dev-proxy target |

## 7. Tests

```powershell
sh scripts/run-tests.sh        # Git Bash: backend, AI, integration, frontend build, Compose + K8s validation
docker compose up -d --build --wait
python tests/e2e/smoke_test.py                       # real inference through the whole stack (AI_WAIT_SECONDS=300)
python tests/e2e/smoke_test.py --check <INSPECTION_ID>   # persistence after a restart
node tests/e2e/ui_check.mjs                          # browser flow, screenshots in docs/screenshots/
```

None of the automated suites need Ollama: the Ollama HTTP API is mocked (`httpx.MockTransport`). Real inference is covered by the smoke test, the UI check and the optional `tests_live` test.

## 8. Troubleshooting

| Symptom | Fix |
| --- | --- |
| `docker compose up --wait` waits a long time on the first start | The model is downloading: `docker compose logs -f ollama` |
| `ollama` restarts with `pull ... failed after 5 attempts` | No internet or registry blocked. Check proxy/firewall; the container retries on restart |
| `dependency failed to start: container ... ollama is unhealthy` | The model was not available within 60 min, or the pull failed: see `docker compose logs ollama` |
| Inspection `FAILED · OLLAMA_UNAVAILABLE` | Ollama container down: `docker compose ps`, `docker compose up -d ollama`, then **Retry AI assessment** |
| `FAILED · OLLAMA_MODEL_NOT_READY` | Model missing from the volume (e.g. volume deleted while running): `docker compose restart ollama` |
| `FAILED · OLLAMA_ERROR` with "requires more system memory" | Give Docker more memory (`.wslconfig`) or raise `OLLAMA_MEMORY` |
| `FAILED · OLLAMA_TIMEOUT` | CPU too slow for very large photos: raise `OLLAMA_TIMEOUT_SECONDS`, `OLLAMA_TOTAL_DEADLINE_SECONDS` and `AI_SERVICE_TIMEOUT_SECONDS` together |
| `port is already allocated` on 8080 or 11435 | Set `FRONTEND_PORT` / `OLLAMA_DEBUG_PORT` in `.env` |
| `ensure-model.sh` fails with `\r` / "not found" errors | The script has CRLF line endings. `.gitattributes` keeps it LF on new checkouts; for an existing one, save `k8s/ollama/ensure-model.sh` with LF line endings (VS Code status bar: CRLF → LF) |
| Signed out after `docker compose up` | Set a fixed `AUTH_SECRET` in `.env` |
| Want a clean slate | `docker compose down -v` (also deletes the model) |
