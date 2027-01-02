# Applied once, by a human with admin rights, from a laptop. Its own state is
# local (gitignored): it holds no secrets, and every resource here can be
# re-imported. Everything else is applied by the deploy workflow.
terraform {
  required_version = ">= 1.11"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75"
    }
  }
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project   = "documind"
      ManagedBy = "terraform-bootstrap"
    }
  }
}
