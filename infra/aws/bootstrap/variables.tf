variable "region" {
  type    = string
  default = "eu-west-1"
}

variable "github_repository" {
  description = "owner/name of the only repository allowed to deploy."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$", var.github_repository))
    error_message = "Use owner/name, no wildcards."
  }
}

variable "github_environment" {
  description = "GitHub environment the deploy job must run in (it can require a reviewer)."
  type        = string
  default     = "aws-demo"

  validation {
    condition     = can(regex("^[A-Za-z0-9_-]+$", var.github_environment))
    error_message = "One environment name, no wildcards."
  }
}

variable "create_oidc_provider" {
  description = "An account has one GitHub OIDC provider; set false if it already exists."
  type        = bool
  default     = true
}
