#!/usr/bin/env sh
# Runs every automated check in Docker (no local Python, no Ollama, no AWS, no cluster).
#   1. backend unit/API tests        (Dockerfile "test" stage)
#   2. AI service tests              (Dockerfile "test" stage, Ollama HTTP mocked)
#   3. backend <-> AI integration    (both apps in one process, Ollama HTTP mocked)
#   4. frontend production build     (compile check)
#   5. Docker Compose config         (syntax + interpolation)
#   6. Kubernetes manifests          (kustomize render, strict schema, cross-references)
# Live checks (model download, real inference, E2E) need the stack running:
# see docs/LOCAL_SETUP.md.
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"' EXIT
# Git Bash on Windows: /tmp/... is not a path Docker Desktop can mount; translate it.
HOST_OUT="$OUT"
if command -v cygpath >/dev/null 2>&1; then HOST_OUT="$(cygpath -m "$OUT")"; fi

echo "==> [1/6] Backend tests"
docker build --target test -t dusttrack-backend-test services/backend
echo "==> [2/6] AI service tests"
docker build --target test -t dusttrack-ai-test services/ai-service
echo "==> [3/6] Integration tests"
MSYS_NO_PATHCONV=1 docker run --rm -v "$ROOT:/repo:ro" -w /repo/tests/integration \
  -e PYTHONDONTWRITEBYTECODE=1 python:3.13-slim \
  sh -c "pip install -q --disable-pip-version-check --root-user-action=ignore -r requirements.txt && python -m pytest"
echo "==> [4/6] Frontend build"
docker build --target build -t dusttrack-frontend-build services/frontend
echo "==> [5/6] Docker Compose configuration"
docker compose config -q && echo "docker-compose.yml is valid"
echo "==> [6/6] Kubernetes manifests (offline; never contacts a cluster)"
if command -v kubectl >/dev/null 2>&1; then
  kubectl kustomize k8s > "$OUT/rendered.yaml"
else
  MSYS_NO_PATHCONV=1 docker run --rm -v "$ROOT/k8s:/k8s:ro" registry.k8s.io/kustomize/kustomize:v5.5.0 build /k8s > "$OUT/rendered.yaml"
fi
# Custom resources (ExternalSecret, SecretStore) are validated against the
# community CRD schema catalog.
MSYS_NO_PATHCONV=1 docker run --rm -v "$HOST_OUT:/out:ro" ghcr.io/yannh/kubeconform:v0.6.7 \
  -strict -summary -kubernetes-version 1.32.0 \
  -schema-location default \
  -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
  /out/rendered.yaml
MSYS_NO_PATHCONV=1 docker run --rm -v "$ROOT:/repo:ro" -v "$HOST_OUT:/out:ro" -w /repo python:3.13-slim \
  sh -c "pip install -q --disable-pip-version-check --root-user-action=ignore pyyaml==6.0.4 && python tests/k8s/validate_manifests.py /out/rendered.yaml docker-compose.yml"
echo "All checks passed."
