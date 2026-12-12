# GitHub Actions -> AWS without stored credentials: OpenID Connect federation.
# The role can be assumed only by workflows of var.github_repository running on
# var.github_branches. Permissions: push to the DustTrack ECR repositories and
# describe the cluster. Inside Kubernetes it is limited to the app namespace
# (EKS access entry -> group -> RoleBinding in modules/platform).

locals {
  oidc_url = "token.actions.githubusercontent.com"
  oidc_arn = var.create_oidc_provider ? aws_iam_openid_connect_provider.github[0].arn : "arn:aws:iam::${var.account_id}:oidc-provider/${local.oidc_url}"
  # Subjects GitHub puts in the OIDC token:
  #   build jobs (no environment)  -> repo:<owner>/<repo>:ref:refs/heads/<branch>
  #   deploy/rollback jobs          -> repo:<owner>/<repo>:environment:<environment>
  # GitHub now issues subjects with immutable ids for this repository (seen in
  # CloudTrail, 2026-12-12):  repo:<owner>@<owner_id>/<repo>@<repo_id>:...
  # When both ids are set, ONLY these id-pinned subjects are trusted: they stay bound
  # to this exact repository even if its name is later re-registered by someone else.
  # Without ids the name-only form is used.
  # Pull requests (repo:...:pull_request) and other branches are NOT trusted.
  repo_owner = split("/", var.github_repository)[0]
  repo_name  = split("/", var.github_repository)[1]
  subject_repo = (var.github_owner_id != "" && var.github_repository_id != ""
    ? "${local.repo_owner}@${var.github_owner_id}/${local.repo_name}@${var.github_repository_id}"
  : var.github_repository)
  allowed_subject = concat(
    [for b in var.github_branches : "repo:${local.subject_repo}:ref:refs/heads/${b}"],
    [for e in var.github_environments : "repo:${local.subject_repo}:environment:${e}"],
  )
}

resource "aws_iam_openid_connect_provider" "github" {
  count = var.create_oidc_provider ? 1 : 0

  url             = "https://${local.oidc_url}"
  client_id_list  = ["sts.amazonaws.com"]
  thumbprint_list = ["6938fd4d98bab03faadb97b34396831e3780aea1"]
}

data "aws_iam_policy_document" "trust" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [local.oidc_arn]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_url}:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringLike"
      variable = "${local.oidc_url}:sub"
      values   = local.allowed_subject
    }
  }
}

resource "aws_iam_role" "github_actions" {
  name                 = "${var.name}-github-actions"
  description          = "CI/CD for ${var.github_repository}: push images, deploy to EKS namespace"
  assume_role_policy   = data.aws_iam_policy_document.trust.json
  max_session_duration = 3600
}

data "aws_iam_policy_document" "permissions" {
  statement {
    sid       = "EcrLogin"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"] # this action does not support resource-level permissions
  }
  statement {
    sid = "EcrPushPull"
    actions = [
      "ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:CompleteLayerUpload",
      "ecr:DescribeImages", "ecr:DescribeImageScanFindings", "ecr:GetDownloadUrlForLayer",
      "ecr:InitiateLayerUpload", "ecr:PutImage", "ecr:UploadLayerPart",
    ]
    resources = var.ecr_repository_arns
  }
  statement {
    sid       = "EksDescribe"
    actions   = ["eks:DescribeCluster"]
    resources = ["arn:aws:eks:${var.region}:${var.account_id}:cluster/${var.cluster_name}"]
  }
}

resource "aws_iam_role_policy" "github_actions" {
  name   = "ecr-push-eks-deploy"
  role   = aws_iam_role.github_actions.id
  policy = data.aws_iam_policy_document.permissions.json
}
