variable "cluster_name" {
  type = string
}

variable "kubernetes_version" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "private_subnet_ids" {
  type = list(string)
}

variable "public_access_cidrs" {
  type = list(string)
}

variable "node_instance_types" {
  type = list(string)
}

variable "node_min_size" {
  type = number
}

variable "node_desired_size" {
  type = number
}

variable "node_max_size" {
  type = number
}

variable "node_disk_size_gb" {
  type = number
}

variable "deployer_role_arn" {
  description = "IAM role of the CI/CD pipeline"
  type        = string
}

variable "deployer_group" {
  description = "Kubernetes group the CI/CD role is mapped to"
  type        = string
}

variable "app_secret_arn" {
  description = "Secrets Manager secret the External Secrets Operator may read"
  type        = string
}

variable "app_kms_key_arn" {
  description = "KMS key that encrypts the application secret"
  type        = string
}

variable "container_insights_log_groups" {
  description = "Names of the Container Insights log groups created beforehand (module monitoring)"
  type        = list(string)
}

variable "cluster_admin_principal_arns" {
  description = "Additional IAM principals with cluster-admin access (e.g. the Terraform execution role)"
  type        = list(string)
  default     = []
}

variable "addon_versions" {
  description = "Pinned EKS add-on versions (one per add-on)"
  type        = map(string)
}
