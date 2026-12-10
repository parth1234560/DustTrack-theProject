#!/bin/sh
# DustTrack: Ollama model initialisation for the OFFICIAL ollama/ollama image.
# Single source of truth used by BOTH environments:
#   Docker Compose : mounted read-only; mode "serve" is the container command
#   Kubernetes     : ConfigMap (kustomize configMapGenerator); mode "init" runs
#                    in an initContainer that shares the model PVC
#
# Lifecycle:
#   1. start "ollama serve"           4. pull it ONLY if missing (retry with backoff)
#   2. wait until the API answers     5. verify the model is available
#   3. check whether OLLAMA_MODEL is   6. serve: keep serving (healthcheck = model present)
#      already in the volume/PVC          init: stop the server and exit 0
#
# The model lives in the persistent volume (/root/.ollama), so restarts reuse it
# and never download it again. Nothing here prints secrets.
set -eu

MODE="${1:-serve}"
MODEL="${OLLAMA_MODEL:?OLLAMA_MODEL must be set (e.g. qwen2.5vl:3b-q4_K_M)}"
WAIT_SECONDS="${OLLAMA_STARTUP_WAIT_SECONDS:-120}"
PULL_ATTEMPTS="${OLLAMA_PULL_ATTEMPTS:-5}"

log() { echo "[ensure-model] $(date -u +%Y-%m-%dT%H:%M:%SZ) $*"; }

case "$MODE" in serve|init) ;; *) echo "usage: $0 [serve|init]" >&2; exit 2 ;; esac

ollama serve &
SERVER_PID=$!

stop_server() {
  if kill -0 "$SERVER_PID" 2>/dev/null; then
    kill -TERM "$SERVER_PID" 2>/dev/null || true
    wait "$SERVER_PID" 2>/dev/null || true
  fi
}
trap 'log "signal received, stopping"; stop_server; exit 143' TERM INT

# 2. wait for the API
waited=0
until ollama list >/dev/null 2>&1; do
  if ! kill -0 "$SERVER_PID" 2>/dev/null; then log "ollama serve exited during startup"; exit 1; fi
  if [ "$waited" -ge "$WAIT_SECONDS" ]; then log "API not responsive after ${WAIT_SECONDS}s"; stop_server; exit 1; fi
  sleep 1; waited=$((waited + 1))
done
log "Ollama API is up ($(ollama --version 2>/dev/null | tail -n1))"

# 3-4. pull only when missing
if ollama show "$MODEL" >/dev/null 2>&1; then
  log "model $MODEL already present in persistent storage; no download"
else
  attempt=1
  until ollama pull "$MODEL"; do
    if [ "$attempt" -ge "$PULL_ATTEMPTS" ]; then
      log "pull of $MODEL failed after $attempt attempts"; stop_server; exit 1
    fi
    delay=$((attempt * 15))
    log "pull attempt $attempt failed; retrying in ${delay}s"
    sleep "$delay"; attempt=$((attempt + 1))
  done
fi

# 5. verify
if ! ollama show "$MODEL" >/dev/null 2>&1; then
  log "model $MODEL is still not available after pull"; stop_server; exit 1
fi
log "model $MODEL is available: $(ollama list | awk -v m="$MODEL" '$1==m {print $3, $4}')"

if [ "$MODE" = "init" ]; then
  stop_server
  log "init complete"
  exit 0
fi

log "ready to serve inference"
wait "$SERVER_PID"
