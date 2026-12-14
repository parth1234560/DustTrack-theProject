variable "name" {
  type = string
}

variable "cluster_name" {
  type = string
}

variable "region" {
  type = string
}

variable "app_namespace" {
  type = string
}

variable "alarm_email" {
  type = string
}

variable "kms_key_arn" {
  type = string
}

variable "control_plane_log_group" {
  description = "EKS control-plane log group (contains the audit log)"
  type        = string
}
