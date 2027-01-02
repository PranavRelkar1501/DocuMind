# tflint --init downloads the ruleset (checksum-verified by TFLint).
config {
  call_module_type = "local" # lint inside ./modules too
}

plugin "terraform" {
  enabled = true
  preset  = "recommended"
}

plugin "aws" {
  enabled = true
  version = "0.50.0"
  source  = "github.com/terraform-linters/tflint-ruleset-aws"
}
