variable "cluster_name" {
  type = string
}

variable "region" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "app_namespace" {
  type = string
}

variable "efs_file_system_id" {
  type = string
}

variable "lb_controller_role_arn" {
  type = string
}

variable "external_secrets_role_arn" {
  type = string
}

variable "deployer_group" {
  type = string
}
