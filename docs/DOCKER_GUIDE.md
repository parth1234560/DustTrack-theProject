# Docker Guide

## Images

| Image | Dockerfile | Base (pinned) | Runtime user | Port | Health check | Size* |
| --- | --- | --- | --- | --- | --- | --- |
| `dusttrack-frontend` | `services/frontend/Dockerfile` | `node:22.24.0-alpine` (build) → `nginxinc/nginx-unprivileged:1.29.8-alpine` | `nginx` (101) | 8080 | `GET /healthz` | 82 MB |
| `dusttrack-backend` | `services/backend/Dockerfile` | `python:3.13-slim` | `app` (10001) | 8000 | `GET /api/health` | 285 MB |
| `dusttrack-ai` | `services/ai-service/Dockerfile` | `python:3.13-slim` | `app` (10001) | 8001 | `GET /health` | 254 MB |
| `ollama/ollama:0.40.21` (official, not built here) | n/a | n/a | root (image default) | 11434 | `ollama show "$OLLAMA_MODEL"` | 3.47 GB (runtime incl. GPU libraries; no model) |

\* Measured locally with `docker images`. No image contains model weights: the model (about 3.2 GB) lives in the `ollama-models` volume. The AI image contains no Ollama binary; it talks to Ollama over HTTP.

Each image builds on its own, from its own directory as the build context:

```bash
docker build -t dusttrack-frontend:1.0.0 services/frontend
docker build -t dusttrack-backend:1.0.0  services/backend
docker build -t dusttrack-ai:1.0.0       services/ai-service
```

### Build stages

| Image | Stages |
| --- | --- |
| Frontend | `build` (`npm ci` from the lockfile → `vite build`) → `runtime` (only `dist/` + Nginx config) |
| Backend / AI | `builder` (venv from the fully pinned `requirements.txt`, then `pip check`) → `test` (adds pytest + tests; **the build fails if the tests fail**) → `runtime` (copies only the venv + app code) |

```bash
docker build --target test services/backend      # runs 61 backend tests
docker build --target test services/ai-service   # runs 51 AI tests
```

### Dependency pinning

* Python: `requirements.in` lists the direct dependencies. `requirements.txt` is the **full transitive lock**, generated inside `python:3.13-slim` and installed with `--no-deps` so nothing unpinned can slip in.
* Node: exact versions in `package.json`, plus `package-lock.json` with `npm ci`.
* Base images use exact version tags. For production, pin by digest in CI and let Dependabot or Renovate bump them.

### Hardening

| Measure | Where |
| --- | --- |
| Non-root numeric UID | All three (`USER 10001` / `USER 101`) |
| App code owned by root, not writable by the runtime user | Backend, AI (`COPY --chown=root:root`) |
| `cap_drop: [ALL]`, `no-new-privileges` | Compose, all four services (including Ollama) |
| Read-only root filesystem + `tmpfs /tmp` | Backend, AI (Compose `read_only: true`). The frontend needs to write its rendered Nginx config at start |
| No secrets or credentials in any layer | `.dockerignore` excludes `.env*`; separate build contexts keep the repo-root credential files out of every build |
| Minimal exposure | Only the frontend publishes a port; Ollama is bound to `127.0.0.1:11435` for debugging only. The AI service is not on the frontend's network, and Ollama is only on the AI service's internal `inference` network |
| No model weights in images | `.dockerignore` excludes `*.gguf` and `.ollama`; weights live only in the `ollama-models` volume |
| Resource limits | Compose `deploy.resources.limits` (frontend 0.5 CPU / 128 MB; backend and AI 1 CPU / 512 MB each; Ollama `OLLAMA_CPUS` / `OLLAMA_MEMORY`, default 6 CPU / 6 GB) |
| Log rotation | json-file driver, 3 × 10 MB per container |

### Process model and graceful shutdown

* Python services run `uvicorn` in exec form as PID 1. On `SIGTERM` they stop accepting connections and finish in-flight requests within `--timeout-graceful-shutdown 20`. Compose `stop_grace_period` is 25 s.
* Nginx uses `STOPSIGNAL SIGQUIT` (graceful worker shutdown).
* Work interrupted by a kill is never silently lost: see "Interrupted work" in ARCHITECTURE.md.

## Compose

| File | Purpose |
| --- | --- |
| `docker-compose.yml` | Complete local stack: frontend, backend, ai-service, ollama |
| `.env.example` | Optional overrides (copy to `.env`) |

**Networks:** `edge` (frontend ↔ backend), `ai` (backend ↔ ai-service, internal), `inference` (ai-service ↔ ollama, internal) and `ollama-egress` (Ollama's outbound access for the one-time model download). Services address each other by name (`http://backend:8000`, `http://ai-service:8001`, `http://ollama:11434`). `host.docker.internal` is never used, and an Ollama installed on the host is not used.

**Volumes:**

| Volume | Mounted in | Contents |
| --- | --- | --- |
| `dusttrack-db` | backend `/data/db` | SQLite database + WAL |
| `dusttrack-uploads` | backend `/data/uploads` (rw), ai-service (ro) | Inspection photos |
| `ollama-models` | ollama `/root/.ollama` | Model blobs and manifests (`qwen2.5vl:3b-q4_K_M`, about 3.2 GB); survives `docker compose down`, removed by `down -v` |

Both images create `/data/uploads` owned by UID 10001, so the shared volume is writable by the backend whichever container initialises it first.

**Startup ordering:** `frontend` waits for `backend` healthy, which waits for `ai-service` healthy, which waits for `ollama` healthy (`depends_on: condition: service_healthy`). Ollama is healthy only when `ollama show` finds the model, so a started-but-downloading Ollama does not release the AI service. Its `start_period` is 60 minutes to cover a slow first download.

### Useful commands

```bash
docker compose up --build -d --wait        # build, start, wait until all are healthy
docker compose ps                          # status and health
docker compose logs -f backend             # JSON logs
docker compose exec backend id             # uid=10001(app)
docker compose logs -f ollama              # model check / download progress
docker compose exec ollama ollama list     # models in the volume
docker compose restart backend             # data persists
docker compose up -d --scale ai-service=2  # AI scales independently (Compose round-robins DNS)
docker compose down [-v]                   # stop [and delete data]
IMAGE_TAG=1.0.0 docker compose build       # tag images for a release
```

> The backend runs as a single replica because SQLite allows one writer (also on EKS, where its database is an RWO volume). A DynamoDB adapter would remove that limit.
