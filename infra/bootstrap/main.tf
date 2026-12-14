# Account foundations for DustTrack, created once and kept across platform rebuilds:
#   1. the S3 bucket holding the Terraform state of every environment (infra/eks + environments/*)
#   2. the IAM role used to run Terraform, scoped to the services and name prefixes of this project
#
# The state bucket was created on 2026-10-09 by an earlier bootstrap configuration whose code and
# local state were kept outside this repository (and which sets force_destroy = true). imports.tf
# adopts the bucket here without changing it, so the bootstrap is reproducible from this repository;
# "terraform destroy" is blocked by prevent_destroy because deleting the bucket would delete every
# environment's state. After adopting it, retire the old configuration.

data "aws_caller_identity" "current" {}

locals {
  account_id = data.aws_caller_identity.current.account_id
  # Tags exactly as they are on the existing bucket, so importing it changes nothing.
  state_tags = { Project = "DustTrack", Purpose = "Terraform state", ManagedBy = "Terraform" }
}

# ------------------------------------------------------------------ state bucket
resource "aws_s3_bucket" "state" {
  #checkov:skip=CKV_AWS_144:Cross-region replication would double storage for a few MB of state; versioning (90 days) covers recovery from a bad apply.
  #checkov:skip=CKV2_AWS_62:No consumer for event notifications.
  #checkov:skip=CKV_AWS_18:Accepted gap: object reads of the state are not logged (access logs need a second bucket; the CloudTrail trail records management events only). Access is limited by IAM to the operators and the Terraform role.
  #checkov:skip=CKV_AWS_145:SSE-S3 (AES-256) as on the existing bucket, so the import changes nothing; switching to SSE-KMS is a one-line change (adds a KMS key, about USD 1/month).
  bucket = var.state_bucket_name
  tags   = local.state_tags

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration {
    status = "Enabled" # every state write is a new version: a bad apply can be rolled back
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256" # SSE-S3, as on the existing bucket; the backend also sets encrypt = true
    }
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    object_ownership = "BucketOwnerEnforced" # ACLs disabled
  }
}

# New on first apply: refuse any request that is not TLS-encrypted.
resource "aws_s3_bucket_policy" "state" {
  bucket = aws_s3_bucket.state.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "DenyInsecureTransport"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.state.arn, "${aws_s3_bucket.state.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
  depends_on = [aws_s3_bucket_public_access_block.state]
}

# New on first apply: old state versions are kept for a while, then expire (storage cost).
resource "aws_s3_bucket_lifecycle_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    id     = "expire-old-state-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days = var.noncurrent_state_retention_days
    }
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
  depends_on = [aws_s3_bucket_versioning.state]
}

# ------------------------------------------------------------------ Terraform execution role
# Replaces AdministratorAccess for day-to-day Terraform runs. Permissions are limited to the
# services the platform uses, to the project region, and - for IAM, S3, ECR, Secrets Manager
# and Budgets - to this project's name prefixes. It cannot create IAM users or access keys,
# touch other buckets, or act outside the region.
# GitHub Actions OIDC provider (one per account). Kept in this stack, which is never destroyed, so the
# Infrastructure workflow (create / destroy) can sign in even while the platform does not exist.
# Adopted from the platform stack (imports.tf); infra/eks only references it.
resource "aws_iam_openid_connect_provider" "github" {
  url             = "https://token.actions.githubusercontent.com"
  client_id_list  = ["sts.amazonaws.com"]
  thumbprint_list = ["6938fd4d98bab03faadb97b34396831e3780aea1"]

  # the tags it was created with by the platform stack (unchanged by the import)
  tags = {
    Project     = "dusttrack"
    Environment = "dev"
    ManagedBy   = "terraform"
    Owner       = "parth"
    Repository  = "parth1234560/DustTrack-theProject"
    UseCase     = "UC07"
  }
}

resource "aws_iam_role" "terraform" {
  name                 = var.terraform_role_name
  description          = "Runs Terraform for the DustTrack platform (infra/eks); assumed by the operators"
  max_session_duration = 3600 * 4 # a full create or destroy takes about 20-30 minutes

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      [{
        Effect    = "Allow"
        Principal = { AWS = var.terraform_operator_arns }
        Action    = ["sts:AssumeRole", "sts:TagSession"]
        Condition = var.require_mfa ? { Bool = { "aws:MultiFactorAuthPresent" = "true" } } : {}
      }],
      # GitHub Actions Infrastructure workflow (create / destroy): only jobs of this repository (pinned
      # by owner and repository ids) running in the protected GitHub environments listed here.
      length(var.github_infra_environments) == 0 ? [] : [{
        Effect    = "Allow"
        Principal = { Federated = aws_iam_openid_connect_provider.github.arn }
        Action    = "sts:AssumeRoleWithWebIdentity"
        Condition = {
          StringEquals = {
            "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
            "token.actions.githubusercontent.com:sub" = [
              for e in var.github_infra_environments :
              "repo:${var.github_repository_owner}@${var.github_owner_id}/${var.github_repository_name}@${var.github_repository_id}:environment:${e}"
            ]
          }
        }
      }]
    )
  })

  tags = { Project = "DustTrack", Purpose = "Terraform execution role", ManagedBy = "Terraform" }
}

resource "aws_iam_policy" "terraform" {
  name        = "${var.terraform_role_name}-policy"
  description = "Least-privilege permissions to create, update and destroy the DustTrack EKS platform"
  policy = templatefile("${path.module}/policies/terraform-deployer.json.tftpl", {
    account_id   = local.account_id
    region       = var.region
    state_bucket = var.state_bucket_name
  })
}

resource "aws_iam_role_policy_attachment" "terraform" {
  role       = aws_iam_role.terraform.name
  policy_arn = aws_iam_policy.terraform.arn
}
