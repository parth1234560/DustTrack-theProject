variable "name" {
  type = string
}

variable "rate_limit_per_5min" {
  description = "Requests per 5 minutes per client IP before WAF blocks it"
  type        = number
}

variable "kms_key_arn" {
  description = "KMS key for the WAF log group"
  type        = string
}
