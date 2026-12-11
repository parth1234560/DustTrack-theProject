variable "name" {
  description = "User pool name"
  type        = string
}

variable "demo_users" {
  description = "Demo accounts: username => display name and role (inspector or supervisor)"
  type = map(object({
    display_name = string
    role         = string
  }))
  default = {
    inspector1  = { display_name = "Demo Inspector", role = "inspector" }
    supervisor1 = { display_name = "Demo Supervisor", role = "supervisor" }
  }

  validation {
    condition     = alltrue([for u in values(var.demo_users) : contains(["inspector", "supervisor"], u.role)])
    error_message = "Each demo user role must be inspector or supervisor."
  }
}

variable "demo_passwords" {
  description = "Optional fixed passwords (username => password); users not listed get a generated one. Must meet the pool's password policy."
  type        = map(string)
  default     = {}
  sensitive   = true
}
