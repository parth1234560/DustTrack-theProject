# Bootstrap: the foundation

Creates the few things that must exist **before** Terraform can build the platform. Apply it once by hand, and never destroy it.

## Why it is separate

Terraform keeps a record of what it built (the *state*) in an S3 bucket, but that bucket has to come from somewhere. The same is true of the role that GitHub uses to create and destroy the platform: if it were part of the platform, destroying the platform would delete the access needed to build it again.

## What it creates

| Piece | Why |
| --- | --- |
| **S3 state bucket** | Holds the Terraform state. Private, encrypted, HTTPS only, and old versions are kept for 90 days |
| **GitHub sign-in (OIDC provider)** | Lets GitHub Actions prove who it is, so no AWS keys are stored in GitHub |
| **Terraform role** | `dusttrack-terraform-deployer`: the limited set of permissions used to build the platform |

Only two kinds of caller can use the Terraform role: the AWS users you list, and jobs of this repository that run in the GitHub environments `infra-create` and `infra-destroy`.

## What each file does

| File | Job |
| --- | --- |
| [`main.tf`](main.tf) | The bucket, the GitHub sign-in and the role |
| [`variables.tf`](variables.tf) | Names, region, who may use the role, and the GitHub repository |
| [`policies/terraform-deployer.json.tftpl`](policies/terraform-deployer.json.tftpl) | The exact permissions of the Terraform role |
| [`imports.tf`](imports.tf) | Takes over the bucket and GitHub sign-in that already existed in our account |
| [`outputs.tf`](outputs.tf) | Prints the bucket name and the role's ARN |
| [`versions.tf`](versions.tf) | Terraform and AWS provider versions |
| [`backend.hcl.example`](backend.hcl.example) | Optional settings for moving this folder's own state into the bucket |

## How to run it

Sign in to AWS as an administrator, then:

```bash
cd infra/bootstrap
terraform init
terraform plan
terraform apply
```

Then save the `terraform_role_arn` output as the GitHub variable `AWS_TERRAFORM_ROLE_ARN`.

### In your own AWS account

1. Delete `imports.tf`. It points to resources in our account.
2. Change the values in `variables.tf`: bucket name, operator ARNs, and the GitHub owner, repository and their ids.
3. Put the same bucket name in [`../eks/versions.tf`](../eks/versions.tf).

## Good to know

- **The state of this folder starts on your laptop,** in `terraform.tfstate`. It is ignored by Git, so do not lose it.
- **The bucket is protected.** Terraform refuses to delete it, because every environment's state is inside.
- **MFA is optional.** Set `require_mfa = true` to demand it when a person uses the role.
