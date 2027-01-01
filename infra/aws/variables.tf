variable "region" {
  description = "AWS region."
  type        = string
  default     = "eu-west-1"
}

variable "env" {
  description = "Environment name, used in resource names and SSM paths."
  type        = string
  default     = "demo"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,15}$", var.env))
    error_message = "env: lowercase letters, digits and dashes, 2-16 characters."
  }
}

variable "allowed_cidrs" {
  description = "Who may reach the load balancer, e.g. [\"203.0.113.7/32\"] for your own IP."
  type        = list(string)

  validation {
    condition     = length(var.allowed_cidrs) > 0 && alltrue([for c in var.allowed_cidrs : can(cidrhost(c, 0))])
    error_message = "allowed_cidrs: at least one valid CIDR block."
  }

  validation {
    condition     = var.allow_public || !contains(var.allowed_cidrs, "0.0.0.0/0")
    error_message = "allowed_cidrs contains 0.0.0.0/0: set allow_public = true if you really mean it."
  }
}

variable "allow_public" {
  description = "Allow 0.0.0.0/0 in allowed_cidrs. Off by default: the demo is for you, not the internet."
  type        = bool
  default     = false
}

variable "image_tag" {
  description = "Tag of the image in ECR to run (immutable tags: use the git SHA)."
  type        = string
  default     = "bootstrap"
}

variable "gemini_model" {
  description = "Gemini model DocuMind answers with."
  type        = string
  default     = "gemini-flash-latest"
}

variable "budget_email" {
  description = "Where the AWS Budgets alarm is sent. Not committed: pass it in terraform.tfvars."
  type        = string
}

variable "monthly_budget_usd" {
  description = "Monthly spend that triggers the alarm (at 50%, 80% and 100% forecast)."
  type        = number
  default     = 10
}

variable "db_deletion_protection" {
  description = "Protect the database from `terraform destroy`. Off for a demo you tear down."
  type        = bool
  default     = false
}
