#!/usr/bin/env bash
# Render k8s/ for a real cluster: fill in account, region, certificate and image tag.
#   AWS_ACCOUNT_ID=... AWS_REGION=... ACM_CERTIFICATE_ARN=... WAF_ACL_ARN=... IMAGE_TAG=sha-abc1234 scripts/eks/render.sh > rendered.yaml
# CHANGE_CAUSE (optional) is recorded on every object and shows up in "kubectl rollout history".
source "$(dirname "$0")/common.sh"
: "${AWS_ACCOUNT_ID:?set AWS_ACCOUNT_ID}" "${AWS_REGION:?set AWS_REGION}" "${ACM_CERTIFICATE_ARN:?set ACM_CERTIFICATE_ARN}" "${WAF_ACL_ARN:?set WAF_ACL_ARN}"
IMAGE_TAG="${IMAGE_TAG:-1.0.0}"
CHANGE_CAUSE="${CHANGE_CAUSE:-deploy $IMAGE_TAG}"
CLUSTER_NAME="${CLUSTER_NAME:-dusttrack-dev}"   # names the ALB: <CLUSTER_NAME>-alb

if command -v kubectl >/dev/null 2>&1; then build() { kubectl kustomize "$ROOT/k8s"; }
elif command -v kustomize >/dev/null 2>&1; then build() { kustomize build "$ROOT/k8s"; }
else die "kubectl or kustomize is required"; fi

out="$(build | sed -E \
  -e "s#<AWS_ACCOUNT_ID>#${AWS_ACCOUNT_ID}#g" \
  -e "s#<AWS_REGION>#${AWS_REGION}#g" \
  -e "s#<CLUSTER_NAME>#${CLUSTER_NAME}#g" \
  -e "s#<ACM_CERTIFICATE_ARN>#${ACM_CERTIFICATE_ARN}#g" \
  -e "s#<WAF_ACL_ARN>#${WAF_ACL_ARN}#g" \
  -e "s#(/dusttrack-(frontend|backend|ai)):1\.0\.0\$#\1:${IMAGE_TAG}#")"

if grep -qE '<[A-Z_]+>' <<<"$out"; then die "unreplaced placeholder: $(grep -oE '<[A-Z_]+>' <<<"$out" | sort -u | tr '\n' ' ')"; fi

# Record why this revision exists (Deployment metadata only changes; pods are not restarted by it).
kubectl annotate --local -f - -o yaml --overwrite "kubernetes.io/change-cause=${CHANGE_CAUSE}" <<<"$out"
