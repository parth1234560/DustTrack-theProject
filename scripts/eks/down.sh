#!/usr/bin/env bash
# Tear everything down after the demo and record clean-up evidence.
#   scripts/eks/down.sh                dev
#   TF_ENV=prod scripts/eks/down.sh    another environment from infra/environments/
# Order matters: the ALB and EBS volumes are created by Kubernetes controllers,
# not by Terraform, so the app is removed first and the controllers delete them.
source "$(dirname "$0")/common.sh"
need terraform aws kubectl
tf_init >/dev/null
load_outputs

read -r -p "Destroy the DustTrack EKS platform '$TF_ENV' ($CLUSTER_NAME) in $AWS_ACCOUNT_ID/$AWS_REGION? Type 'destroy': " answer
[ "$answer" = "destroy" ] || die "aborted"

log "Delete the application (Ingress -> ALB, PVCs -> EBS volumes and EFS access points)"
tmp="$(mktemp)"; trap 'rm -f "$tmp"' EXIT
if "$(dirname "$0")/render.sh" > "$tmp" 2>/dev/null; then
  kubectl delete -f "$tmp" --ignore-not-found --wait=true --timeout=10m || true
fi
kubectl -n "$NS" delete deployment load-generator --ignore-not-found || true

log "Wait for the load balancer to disappear"
for _ in $(seq 1 30); do
  left="$(aws elbv2 describe-load-balancers --region "$AWS_REGION" \
    --query "LoadBalancers[?contains(LoadBalancerName, 'dusttrack') || contains(LoadBalancerName, 'k8s-dusttrac')].LoadBalancerName" --output text)"
  [ -z "$left" ] && break
  echo "  still present: $left"; sleep 10
done

log "Terraform destroy"
terraform -chdir="$TF_DIR" destroy -input=false -auto-approve "$TF_VAR_FILE"

log "Clean-up evidence"
mkdir -p "$ROOT/docs/evidence/13-cleanup"
evidence="$ROOT/docs/evidence/13-cleanup/cleanup-$(date +%Y%m%d-%H%M%S).txt"
{
  echo "DustTrack clean-up check - $(date -u +%Y-%m-%dT%H:%M:%SZ) - account $AWS_ACCOUNT_ID region $AWS_REGION"
  echo "--- EKS clusters";            aws eks list-clusters --region "$AWS_REGION" --output text
  echo "--- Load balancers (dusttrack / k8s-*)";  aws elbv2 describe-load-balancers --region "$AWS_REGION" --query "LoadBalancers[?starts_with(LoadBalancerName,'k8s-') || contains(LoadBalancerName,'dusttrack')].LoadBalancerName" --output text
  echo "--- EBS volumes from PVCs";   aws ec2 describe-volumes --region "$AWS_REGION" --filters "Name=tag:kubernetes.io/created-for/pvc/namespace,Values=$NS" --query 'Volumes[].VolumeId' --output text
  echo "--- NAT gateways (available)"; aws ec2 describe-nat-gateways --region "$AWS_REGION" --filter "Name=state,Values=available" "Name=tag:Project,Values=dusttrack" --query 'NatGateways[].NatGatewayId' --output text
  echo "--- Resources still tagged Project=dusttrack, UseCase=UC07"
  aws resourcegroupstaggingapi get-resources --region "$AWS_REGION" --tag-filters Key=UseCase,Values=UC07 --query 'ResourceTagMappingList[].ResourceARN' --output text
} | tee "$evidence"
echo "Saved: $evidence  (empty sections = nothing left; ECR repos are deleted too)"
