variable "name" {
  type = string
}

variable "account_id" {
  type = string
}

variable "region" {
  type = string
}

variable "cluster_name" {
  type = string
}

variable "github_repository" {
  type = string
}

variable "github_owner_id" {
  description = "Numeric id of the repository owner (immutable OIDC subject); empty = name-only subjects"
  type        = string
  default     = ""
}

variable "github_repository_id" {
  description = "Numeric id of the repository (immutable OIDC subject); empty = name-only subjects"
  type        = string
  default     = ""
}

variable "github_branches" {
  type = list(string)
}

variable "create_oidc_provider" {
  type = bool
}

variable "ecr_repository_arns" {
  type = list(string)
}

variable "github_environments" {
  description = "GitHub deployment environments (deploy/rollback jobs) allowed to assume the role"
  type        = list(string)
}
