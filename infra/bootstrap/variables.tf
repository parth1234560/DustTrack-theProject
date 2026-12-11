variable "region" {
  description = "Region of the state bucket and of the platform"
  type        = string
  default     = "ap-south-1"
}

variable "state_bucket_name" {
  description = "S3 bucket for all Terraform state of the project (globally unique)"
  type        = string
  default     = "dusttrack-terraform-state-parth-2026"
}

variable "noncurrent_state_retention_days" {
  description = "How long old state versions are kept (recovery from a bad apply)"
  type        = number
  default     = 90
}

variable "terraform_role_name" {
  description = "IAM role that people assume to run Terraform for the platform"
  type        = string
  default     = "dusttrack-terraform-deployer"
}

variable "terraform_operator_arns" {
  description = "IAM users or roles allowed to assume the Terraform role"
  type        = list(string)
  default     = ["arn:aws:iam::862994312911:user/parth-terraform"]
}

variable "require_mfa" {
  description = "Require MFA when assuming the Terraform role (enable once the operator has an MFA device)"
  type        = bool
  default     = false
}
