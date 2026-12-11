# Environments

One Terraform root module ([`infra/eks`](../eks)) and one folder per environment. Every environment uses the **same modules and the
same code**; only the values below differ (environment parity).

| File | Purpose |
| --- | --- |
| `<env>/backend.hcl` | Where the environment's state lives: same encrypted, versioned S3 bucket, a **different key** per environment, S3-native locking |
| `<env>/terraform.tfvars` | The environment's non-secret settings (network, cluster size, CI/CD trust, budget) |
| `infra/eks/terraform.tfvars` (git-ignored) | Personal values only: `alarm_email`, optional `demo_passwords` |

| Setting | dev (deployed) | prod (defined, **not deployed**) |
| --- | --- | --- |
| State key | `dusttrack-eks/terraform.tfstate` | `dusttrack-eks-prod/terraform.tfstate` |
| Name prefix / cluster | `dusttrack-dev` | `dusttrack-prod` |
| VPC | `10.40.0.0/16`, 2 AZs, 1 NAT gateway | `10.50.0.0/16`, 3 AZs, 1 NAT gateway **per AZ** |
| Nodes | 2 × m7i-flex.large (min 2, max 3) | 3 × m7i-flex.large (min 3, max 6) |
| ECR repositories | created here | reused from dev ("build once, promote" the same digests) |
| GitHub OIDC provider | created here | reused (one per account) |
| CI/CD trust | branches `dusttrack-eks-deployment`, `main`; environment `eks-dev` | branch `main`; environment `eks-prod` |
| Monthly budget alert | USD 50 | USD 250 |

## Usage

The scripts select the environment with `TF_ENV` (default `dev`):

```bash
scripts/eks/up.sh                  # dev: init with environments/dev/backend.hcl, plan + apply with environments/dev/terraform.tfvars
TF_ENV=prod scripts/eks/up.sh      # prod (separate state, separate .terraform-prod data dir) - costs money, see docs/COST_ESTIMATE.md
scripts/eks/down.sh                # destroy dev (TF_ENV=prod for prod)
```

By hand:

```bash
cd infra/eks
terraform init -reconfigure -backend-config=../environments/dev/backend.hcl
terraform plan -var-file=../environments/dev/terraform.tfvars
```

For prod, use a separate data directory so the dev working directory keeps pointing at the dev state:
`export TF_DATA_DIR=.terraform-prod`, then the same commands with `prod`.

The state bucket itself is created by [`infra/bootstrap`](../bootstrap/README.md).
