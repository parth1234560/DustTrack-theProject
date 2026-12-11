#!/usr/bin/env bash
# Build the three DustTrack images and push them to the ECR repositories that
# Terraform created (manual path; the CI/CD pipeline does the same per commit).
#   IMAGE_TAG=1.2.0 scripts/eks/push-images.sh
# Images are built as single-platform manifests (no provenance/SBOM index), so
# ECR basic scan-on-push can scan them. Tags are immutable: use a new tag.
source "$(dirname "$0")/common.sh"
need docker aws
load_outputs
IMAGE_TAG="${IMAGE_TAG:?set IMAGE_TAG, e.g. IMAGE_TAG=1.2.0}"

log "Log in to $REGISTRY"
aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "$REGISTRY"

for pair in frontend:services/frontend backend:services/backend ai:services/ai-service; do
  name="${pair%%:*}"; dir="$ROOT/${pair#*:}"; image="$REGISTRY/dusttrack-$name:$IMAGE_TAG"
  log "Build and push $image"
  docker buildx build --platform linux/amd64 --provenance=false --sbom=false -t "$image" --push "$dir"
done

log "Pushed tag $IMAGE_TAG. Next: IMAGE_TAG=$IMAGE_TAG scripts/eks/deploy.sh"
