# RDS PostgreSQL (pgvector) in private subnets, and the app's secrets in SSM.
#
# No secret is ever stored in the Terraform state: the passwords come from
# *ephemeral* random resources (not saved) and reach RDS and SSM through
# *write-only* arguments (password_wo, value_wo). Both are applied only when
# their version changes, so the database and the SSM copy stay in step; bump
# secrets_version to rotate them together.

variable "name" {
  type = string
}

variable "ssm_prefix" {
  type = string
}

variable "private_subnet_ids" {
  type = list(string)
}

variable "db_sg_id" {
  type = string
}

variable "deletion_protection" {
  type = bool
}

variable "secrets_version" {
  description = "Bump to rotate the database password and admin key."
  type        = number
  default     = 1
}

ephemeral "random_password" "db" {
  length  = 32
  special = false # it goes into a connection URL
}

ephemeral "random_password" "admin_key" {
  length  = 48
  special = false
}

resource "aws_db_subnet_group" "this" {
  name       = var.name
  subnet_ids = var.private_subnet_ids
}

# trivy:ignore:AWS-0176 the app connects with a password from SSM; IAM auth would need token refresh in the app
# trivy:ignore:AWS-0177 deletion_protection is a variable: off for a same-day demo, on for anything real
# trivy:ignore:AWS-0133 Performance Insights adds nothing for a one-instance demo
resource "aws_db_instance" "this" {
  identifier     = var.name
  engine         = "postgres"
  engine_version = "17" # pgvector is available on RDS PostgreSQL 15+
  instance_class = "db.t4g.micro"

  allocated_storage     = 20
  max_allocated_storage = 50
  storage_type          = "gp3"
  storage_encrypted     = true

  db_name             = "documind"
  username            = "documind"
  password_wo         = ephemeral.random_password.db.result
  password_wo_version = var.secrets_version

  db_subnet_group_name   = aws_db_subnet_group.this.name
  vpc_security_group_ids = [var.db_sg_id]
  publicly_accessible    = false
  multi_az               = false # a demo: see ADR 0009

  backup_retention_period    = 7 # free up to the database's size
  copy_tags_to_snapshot      = true
  auto_minor_version_upgrade = true
  deletion_protection        = var.deletion_protection
  skip_final_snapshot        = !var.deletion_protection
  final_snapshot_identifier  = var.deletion_protection ? "${var.name}-final" : null
  apply_immediately          = true
}

resource "aws_ssm_parameter" "database_url" {
  name             = "${var.ssm_prefix}/database_url"
  description      = "DocuMind's connection URL (contains the password)"
  type             = "SecureString"
  value_wo         = "postgresql+asyncpg://documind:${ephemeral.random_password.db.result}@${aws_db_instance.this.address}:${aws_db_instance.this.port}/documind"
  value_wo_version = var.secrets_version
}

resource "aws_ssm_parameter" "admin_key" {
  name             = "${var.ssm_prefix}/admin_key"
  description      = "DocuMind's admin key (protects /sync)"
  type             = "SecureString"
  value_wo         = ephemeral.random_password.admin_key.result
  value_wo_version = var.secrets_version
}

output "secret_arns" {
  description = "SSM parameters the task reads at start, by environment variable."
  value = {
    DOCUMIND_DATABASE_URL = aws_ssm_parameter.database_url.arn
    DOCUMIND_ADMIN_KEY    = aws_ssm_parameter.admin_key.arn
  }
}

output "db_address" {
  value = aws_db_instance.this.address
}
