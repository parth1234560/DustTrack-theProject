# One private repository per application image.
# Immutable tags: a version (git SHA or semver) can never be overwritten, so every
# deployment and every rollback points at exactly the bytes that were tested.
resource "aws_ecr_repository" "this" {
  for_each = toset(var.repositories)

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
