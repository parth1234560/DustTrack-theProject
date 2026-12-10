#!/usr/bin/env bash
# Deploy (or update) DustTrack on the cluster. Used by hand and by the CI/CD pipeline.
#   IMAGE_TAG=1.0.0 scripts/eks/deploy.sh
# A changed image tag makes Kubernetes perform a rolling update of that Deployment.
source "$(dirname "$0")/common.sh"
need kubectl
load_outputs
IMAGE_TAG="${IMAGE_TAG:-1.0.0}"
export IMAGE_TAG CHANGE_CAUSE="${CHANGE_CAUSE:-deploy ${IMAGE_TAG} by $(whoami 2>/dev/null || echo unknown)}"

tmp="$(mktemp)"; trap 'rm -f "$tmp"' EXIT
log "Render manifests (tag $IMAGE_TAG)"
"$(dirname "$0")/render.sh" > "$tmp"

log "Apply"
kubectl apply -f "$tmp"

log "Wait for secrets from AWS Secrets Manager"
kubectl -n "$NS" wait externalsecret/dusttrack-secrets --for=condition=Ready --timeout=180s

log "Wait for rollouts (Ollama downloads the 3.2 GB model on its first start)"
kubectl -n "$NS" rollout status deployment/ollama --timeout=45m
for d in ai-service backend frontend; do
  kubectl -n "$NS" rollout status "deployment/$d" --timeout=10m
done

kubectl -n "$NS" get deploy,hpa,pvc,ingress
host="$(kubectl -n "$NS" get ingress dusttrack -o jsonpath='{.status.loadBalancer.ingress[0].hostname}' 2>/dev/null || true)"
log "Application URL: https://${host:-<ALB still provisioning; re-run: kubectl -n $NS get ingress>}  (self-signed certificate: accept the browser warning)"
