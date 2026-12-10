#!/usr/bin/env bash
# Create the whole AWS platform with Terraform, then configure kubectl.
#   scripts/eks/up.sh            (asks for confirmation before applying)
# Cost while running: roughly USD 0.6-0.8 per hour (see docs/UC07_SUBMISSION.md).
source "$(dirname "$0")/common.sh"
need terraform aws kubectl

[ -f "$TF_DIR/terraform.tfvars" ] || log "No infra/eks/terraform.tfvars - using defaults (copy terraform.tfvars.example to set your IP and e-mail)"

log "Terraform init"
terraform -chdir="$TF_DIR" init -input=false

log "Terraform plan"
terraform -chdir="$TF_DIR" plan -input=false -out=eks.tfplan

log "Terraform apply (about 20 minutes; billing starts)"
terraform -chdir="$TF_DIR" apply -input=false eks.tfplan
rm -f "$TF_DIR/eks.tfplan"

load_outputs
log "Configure kubectl"
aws eks update-kubeconfig --name "$CLUSTER_NAME" --region "$AWS_REGION"
kubectl get nodes -o wide

log "Done. Next: scripts/eks/deploy.sh   (dashboard: $(tf_out cloudwatch_dashboard_url))"
