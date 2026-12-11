variable "project" {
  type = string
}

variable "repositories" {
  type = list(string)
}

variable "create" {
  description = "Create the repositories (true in the environment that owns them, false to reuse existing ones)"
  type        = bool
  default     = true
}
