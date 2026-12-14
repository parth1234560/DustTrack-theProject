# The EKS platform

One `terraform apply` here builds the whole DustTrack platform on AWS: network, cluster, database, security, monitoring and Argo CD. Argo CD then deploys the app from Git.

## How the modules fit together

```mermaid
flowchart TB
  network --> cluster
  network --> database
  network --> storage
  cluster --> platform --> gitops
  cicd --> cluster
  ecr --> cicd
  monitoring --> cluster
  kms --> storage & secrets & waf & monitoring & governance
  cognito --> secrets
  database --> secrets
  storage --> platform
  tls & waf --> gitops
```

An arrow means "gives values to". The main ones are shown. Terraform works out the order by itself. **[Read what each module does](modules/README.md).**

| Module | What it builds |
| --- | --- |
| [`network`](modules/README.md#network) | Private network, subnets and internet access |
| [`cluster`](modules/README.md#cluster) | Kubernetes cluster, worker nodes and add-ons |
| [`platform`](modules/README.md#platform) | Namespace, limits, disk types and controllers inside the cluster |
| [`gitops`](modules/README.md#gitops) | Argo CD, which deploys the app |
| [`database`](modules/README.md#database) | PostgreSQL database |
| [`storage`](modules/README.md#storage) | Shared folder for photos |
| [`ecr`](modules/README.md#ecr) | Image repositories |
| [`cognito`](modules/README.md#cognito) | User accounts and roles |
| [`secrets`](modules/README.md#secrets) | App passwords and tokens |
| [`kms`](modules/README.md#kms) | Encryption key |
| [`tls`](modules/README.md#tls) | HTTPS certificate |
| [`waf`](modules/README.md#waf) | Web firewall |
| [`cicd`](modules/README.md#cicd) | AWS access for GitHub Actions |
| [`monitoring`](modules/README.md#monitoring) | Dashboard, logs and alarms |
| [`governance`](modules/README.md#governance) | Audit log and budget alerts |

## What each file does

| File | Job |
| --- | --- |
| [`main.tf`](main.tf) | Calls the 15 modules and passes values between them |
| [`variables.tf`](variables.tf) | Every setting, with its description and default |
| [`outputs.tf`](outputs.tf) | Useful values after an apply: cluster name, dashboard link, database address |
| [`providers.tf`](providers.tf) | How Terraform signs in to AWS, Kubernetes and Helm, and the tags put on AWS resources |
| [`versions.tf`](versions.tf) | Tool versions and the S3 bucket that holds the state |
| [`terraform.tfvars.example`](terraform.tfvars.example) | Template for your personal settings |

## How to run it

The [bootstrap](../bootstrap) must exist first. The usual way is GitHub: **Actions → Infrastructure → Run workflow → `create`**.

To run it by hand:

```bash
cd infra/eks
terraform init -reconfigure -backend-config=../environments/dev/backend.hcl
terraform plan  -var-file=../environments/dev/terraform.tfvars
terraform apply -var-file=../environments/dev/terraform.tfvars
terraform output            # show the results
```

> [!WARNING]
> Do not run `terraform destroy` directly while the app is running. The load balancer and disks come from Kubernetes, so Terraform does not know about them, and they block the deletion. Use [`scripts/eks/down.sh`](../../scripts/eks/down.sh) or the **Infrastructure** workflow.

## Good to know

- **State is shared, encrypted and locked,** so two people cannot apply at the same time.
- **Settings come from two places:** [`environments/`](../environments) for each environment, and the Git-ignored `terraform.tfvars` for personal values.
- **The `moved` and `removed` blocks in `main.tf` are history.** They record renamed or handed-over resources, so Terraform does not delete and recreate them.
