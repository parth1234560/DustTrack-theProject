output "state_bucket" {
  value = aws_s3_bucket.state.id
}

output "terraform_role_arn" {
  description = "Assume this role to run Terraform (see README.md); add it to cluster_admin_principal_arns in infra/environments/<env>/terraform.tfvars"
  value       = aws_iam_role.terraform.arn
}
