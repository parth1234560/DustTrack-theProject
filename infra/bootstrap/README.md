# infra/bootstrap: account foundations

Two things that every DustTrack environment depends on and that outlive any single cluster:

| Resource | Why it is separate |
| --- | --- |
| S3 bucket `dusttrack-terraform-state-parth-2026` | holds the Terraform state of every environment (`dusttrack-eks/…` for dev, `dusttrack-eks-prod/…` for prod). A stack cannot create the bucket that stores its own state. |
| IAM role `dusttrack-terraform-deployer` + policy | the identity that runs Terraform for the platform, replacing an IAM user with AdministratorAccess |

**Status:** written and planned, **not applied** (an apply creates the IAM role and adds a bucket policy and lifecycle rule, so it
needs the owner's approval). Plan: `5 to import, 5 to add, 0 to change, 0 to destroy`
([evidence](../../docs/evidence/03-terraform/2026-12-12-environment-plans.txt)).

## What the configuration does

* **Imports** the existing bucket, its versioning, encryption, public-access block and ownership controls (`imports.tf`). Import does
  not change anything in AWS.
* **Adds** a bucket policy that denies any non-TLS request, and a lifecycle rule that expires old state versions after 90 days.
* Protects the bucket with `prevent_destroy`.
* **Creates** the Terraform execution role. Its policy (`policies/terraform-deployer.json.tftpl`) allows only the services the
  platform uses, only in `ap-south-1`, and - for IAM, S3, ECR, Secrets Manager and Budgets - only resources with this project's
  name prefixes. It explicitly denies creating IAM users or access keys, Organizations/account changes, and deleting the state
  bucket. Validated with IAM Access Analyzer (0 findings) and the IAM policy simulator (22/22 decisions as designed):
  [evidence](../../docs/evidence/06-security/2026-12-12-terraform-role-policy-validation.txt).

## History: where the bucket came from

The bucket was created on 2026-10-09 by an earlier bootstrap configuration (AWS provider 6.x) whose code and **local state** were
never in this repository; a copy is in `Desktop/dusttrack-legacy-terraform-backup/terraform/bootstrap`. That configuration sets
`force_destroy = true`, so a `terraform destroy` there would delete the bucket **and every environment's state**.

## Apply (owner's approval required)

```bash
cd infra/bootstrap
terraform init
terraform plan          # expect: 5 to import, 5 to add, 0 to change, 0 to destroy
terraform apply
terraform output terraform_role_arn
```

Then retire the old configuration so two states never manage the same bucket (local change only, nothing in AWS):

```bash
cd Desktop/dusttrack-legacy-terraform-backup/terraform/bootstrap
terraform state list    # 4 bucket resources
terraform state rm aws_s3_bucket.terraform_state aws_s3_bucket_public_access_block.terraform_state \
  aws_s3_bucket_server_side_encryption_configuration.terraform_state aws_s3_bucket_versioning.terraform_state
```

Optional: move this stack's own state into the bucket. Uncomment `backend "s3" {}` in `versions.tf`, copy `backend.hcl.example` to
`backend.hcl`, and run `terraform init -migrate-state -backend-config=backend.hcl`.

## Switching Terraform to the role (step by step, without lockout)

The IAM user keeps AdministratorAccess until the role has been proven, so nothing can lock you out.

1. Apply the bootstrap (above).
2. Give the role cluster-admin access to EKS (Helm and Kubernetes resources are managed through the EKS API). Add to
   `infra/environments/dev/terraform.tfvars`:
   `cluster_admin_principal_arns = ["arn:aws:iam::862994312911:role/dusttrack-terraform-deployer"]`
   and run `terraform plan` as the user: expect **1 access entry + 1 policy association to add, nothing else**. Apply.
3. Add a profile to `~/.aws/config` (no new keys; the user's credentials are used to assume the role):

   ```ini
   [profile dusttrack-terraform]
   role_arn       = arn:aws:iam::862994312911:role/dusttrack-terraform-deployer
   source_profile = default
   region         = ap-south-1
   ```

4. Prove it: `AWS_PROFILE=dusttrack-terraform terraform plan -var-file=../environments/dev/terraform.tfvars` must say
   *No changes*. If a permission is missing, the error names the action; add it to the policy template and re-apply the bootstrap.
5. Use the profile for every Terraform run (`up.sh`, `down.sh`). A full create/destroy under the role is the final proof.
6. Only then reduce the user: replace `AdministratorAccess` with a policy that allows `sts:AssumeRole` on the role plus read-only
   access, enable MFA on the user and set `require_mfa = true` here. Keep the root account (MFA enabled) as break-glass access.

The GitHub Actions pipeline never uses this role: it has its own OIDC role (`dusttrack-dev-github-actions`, ECR push +
`eks:DescribeCluster`, namespace `edit` in Kubernetes).
