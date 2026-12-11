locals {
  repositories = var.create ? aws_ecr_repository.this : data.aws_ecr_repository.existing
}

output "repository_urls" {
  value = { for k, r in local.repositories : k => r.repository_url }
}

output "repository_arns" {
  value = { for k, r in local.repositories : k => r.arn }
}
