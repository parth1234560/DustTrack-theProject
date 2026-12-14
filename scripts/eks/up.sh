#!/usr/bin/env bash
# Create the whole AWS platform with Terraform, then configure kubectl.
#   scripts/eks/up.sh                  dev (the deployed environment)
#   TF_ENV=prod scripts/eks/up.sh      another environment from infra/environments/
# Cost while running: about USD 0.52 per hour (see docs/PROOF_OF_WORK.md).
source "$(dirname "$0")/common.sh"
need terraform aws kubectl

[ -f "$TF_DIR/terraform.tfvars" ] || log "No infra/eks/terraform.tfvars - using defaults (copy terraform.tfvars.example to set your IP and e-mail)"

log "Terraform init ($TF_ENV)"
tf_init

log "Terraform plan ($TF_ENV)"
terraform -chdir="$TF_DIR" plan -input=false "$TF_VAR_FILE" -out=eks.tfplan
read -r -p "Apply this plan to environment '$TF_ENV'? Type 'apply': " answer
[ "$answer" = "apply" ] || { rm -f "$TF_DIR/eks.tfplan"; die "aborted (nothing changed)"; }

log "Terraform apply (about 20 minutes; billing starts)"
terraform -chdir="$TF_DIR" apply -input=false eks.tfplan
rm -f "$TF_DIR/eks.tfplan"

load_outputs
log "Configure kubectl"
aws eks update-kubeconfig --name "$CLUSTER_NAME" --region "$AWS_REGION"
kubectl get nodes -o wide

log "Done. Argo CD now deploys the app from Git: kubectl -n argocd get application dusttrack   (dashboard: $(tf_out cloudwatch_dashboard_url))"
