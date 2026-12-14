# Environments: dev and prod

The same Terraform code builds every environment. These folders hold only the values that differ.

| File in each folder | Job |
| --- | --- |
| `terraform.tfvars` | Sizes, network range, branch, budget and other settings |
| `backend.hcl` | Where this environment keeps its own state, so dev and prod never mix |

## What is different

| | [`dev`](dev) | [`prod`](prod) |
| --- | --- | --- |
| Status | Deployed | Defined, **never deployed** |
| Goal | Lowest cost | High availability |
| Availability zones | 2 | 3 |
| NAT gateways | 1 | 3, one per zone |
| Worker nodes | 2, up to 3 | 3, up to 6 |
| Network | `10.40.0.0/16` | `10.50.0.0/16` |
| Deploys from | `dusttrack-eks-deployment` | `main` |
| Image repositories | Creates them | Reuses dev's, so the same tested images run |
| Monthly budget alert | USD 50 | USD 250 |

## How they are used

Choose the environment when you initialise Terraform, and again when you plan:

```bash
cd infra/eks
terraform init -reconfigure -backend-config=../environments/dev/backend.hcl
terraform plan -var-file=../environments/dev/terraform.tfvars
```

The [scripts](../../scripts) do this for you. They use `dev` unless you set `TF_ENV=prod`.

## Good to know

- **No secrets here.** These files are in Git. Personal values, such as your alarm e-mail, go in `infra/eks/terraform.tfvars`, which Git ignores.
- **To add an environment,** copy a folder, change the values and give it a new state `key`. The app also needs its own `values-<name>.yaml` in [`charts/dusttrack`](../../charts/dusttrack).
