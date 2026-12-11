variable "name" {
  type = string
}

variable "region" {
  type = string
}

variable "kms_key_arn" {
  description = "KMS key that encrypts the CloudTrail log files"
  type        = string
}

variable "alert_email" {
  description = "Budget alert recipient; empty = budget without notifications"
  type        = string
  default     = ""
}

variable "monthly_budget_usd" {
  description = "Monthly cost budget for the account (USD); alerts at 50/80/100 % actual and 100 % forecast"
  type        = number
  default     = 50
}

variable "trail_retention_days" {
  description = "Days CloudTrail log files are kept in S3"
  type        = number
  default     = 30
}
