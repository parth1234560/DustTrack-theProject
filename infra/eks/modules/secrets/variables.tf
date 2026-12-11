variable "secret_name" {
  type = string
}

variable "kms_key_arn" {
  type = string
}

variable "demo_passwords" {
  description = "Generated passwords of the Cognito demo users (inspector1, supervisor1)"
  type        = map(string)
  sensitive   = true
}

variable "cognito_user_pool_id" {
  type = string
}

variable "cognito_client_id" {
  type = string
}
