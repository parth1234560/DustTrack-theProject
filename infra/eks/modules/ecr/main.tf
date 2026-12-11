# One private repository per application image.
# ECR repositories are account-wide and shared by every environment ("build once,
# promote"): the dev stack creates them (create = true); a prod stack in the same
# account sets create = false and deploys the same, already-scanned image digests.
# Immutable tags: a version (git SHA or semver) can never be overwritten, so every
# deployment and every rollback points at exactly the bytes that were tested.
resource "aws_ecr_repository" "this" {
  for_each = var.create ? toset(var.repositories) : toset([])

  #checkov:skip=CKV_AWS_136:AES256 (AWS-managed) encryption; switching to KMS would recreate the repositories and delete the published images.
  name                 = "${var.project}-${each.key}"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = true # lets "terraform destroy" clean up after the demo

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "AES256"
  }
}

# Keep the 20 most recent tagged images per repository (storage cost).
resource "aws_ecr_lifecycle_policy" "this" {
  for_each   = aws_ecr_repository.this
  repository = each.value.name

  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the 20 most recent tagged images"
      selection = {
        tagStatus      = "tagged"
        tagPatternList = ["*"]
        countType      = "imageCountMoreThan"
        countNumber    = 20
      }
      action = { type = "expire" }
    }]
  })
}

# Environments that do not own the repositories look them up instead.
data "aws_ecr_repository" "existing" {
  for_each = var.create ? toset([]) : toset(var.repositories)
  name     = "${var.project}-${each.key}"
}
