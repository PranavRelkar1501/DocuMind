# The database is private and encrypted, and no password is set in a way
# Terraform would store it.

mock_provider "aws" {}
mock_provider "random" {}

run "database_is_private_encrypted_and_passwordless_in_state" {
  command = apply
  module {
    source = "./modules/data"
  }
  variables {
    name                = "t"
    ssm_prefix          = "/documind/t"
    private_subnet_ids  = ["subnet-a", "subnet-b"]
    db_sg_id            = "sg-db"
    deletion_protection = false
  }

  assert {
    condition     = aws_db_instance.this.publicly_accessible == false
    error_message = "The database must not be publicly accessible."
  }
  assert {
    condition     = aws_db_instance.this.storage_encrypted
    error_message = "Database storage must be encrypted."
  }
  assert {
    condition     = aws_db_instance.this.password == null
    error_message = "Use password_wo: a plain password is stored in the Terraform state."
  }
  assert {
    condition     = aws_db_instance.this.vpc_security_group_ids == toset(["sg-db"])
    error_message = "The database must use only its own security group."
  }
  assert {
    condition     = aws_ssm_parameter.database_url.type == "SecureString" && aws_ssm_parameter.admin_key.type == "SecureString"
    error_message = "Secrets must be SecureString parameters."
  }
}
