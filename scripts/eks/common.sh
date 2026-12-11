# shellcheck shell=bash
# Shared helpers for scripts/eks/*.sh (sourced, not executed).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TF_DIR="$ROOT/infra/eks"
NS="${NS:-dusttrack}"

# Environment (infra/environments/<env>): dev is the deployed one. Other environments use their
# own Terraform data directory, so the dev working directory keeps pointing at the dev state.
TF_ENV="${TF_ENV:-dev}"
[ -f "$ROOT/infra/environments/$TF_ENV/backend.hcl" ] || { echo "ERROR: unknown TF_ENV '$TF_ENV'" >&2; exit 1; }
if [ "$TF_ENV" != "dev" ]; then export TF_DATA_DIR="${TF_DATA_DIR:-$TF_DIR/.terraform-$TF_ENV}"; fi
# shellcheck disable=SC2034 # used by the scripts that source this file
TF_VAR_FILE="-var-file=../environments/$TF_ENV/terraform.tfvars" # relative to TF_DIR (terraform -chdir)
tf_init() {
  terraform -chdir="$TF_DIR" init -input=false -reconfigure -backend-config="../environments/$TF_ENV/backend.hcl" "$@"
}

log() { printf '\n==> %s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
need() { for c in "$@"; do command -v "$c" >/dev/null 2>&1 || die "'$c' is not installed"; done; }

# Values from "terraform output" unless already set in the environment (CI sets them).
tf_out() { terraform -chdir="$TF_DIR" output -raw "$1"; }
load_outputs() {
  AWS_REGION="${AWS_REGION:-$(tf_out region)}"
  AWS_ACCOUNT_ID="${AWS_ACCOUNT_ID:-$(tf_out account_id)}"
  CLUSTER_NAME="${CLUSTER_NAME:-$(tf_out cluster_name)}"
  ACM_CERTIFICATE_ARN="${ACM_CERTIFICATE_ARN:-$(tf_out acm_certificate_arn)}"
  WAF_ACL_ARN="${WAF_ACL_ARN:-$(tf_out waf_web_acl_arn)}"
  REGISTRY="$AWS_ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com"
  export AWS_REGION AWS_ACCOUNT_ID CLUSTER_NAME ACM_CERTIFICATE_ARN WAF_ACL_ARN REGISTRY
}
