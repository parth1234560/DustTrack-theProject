# shellcheck shell=bash
# Shared helpers for scripts/eks/*.sh (sourced, not executed).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TF_DIR="$ROOT/infra/eks"
NS="${NS:-dusttrack}"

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
