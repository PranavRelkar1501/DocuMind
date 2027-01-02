# Who can deploy, and what the deploy role can't do. Mocked AWS.

mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
  mock_data "aws_partition" {
    defaults = { partition = "aws" }
  }
  mock_resource "aws_s3_bucket" {
    defaults = { arn = "arn:aws:s3:::documind-tfstate-123456789012" }
  }
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::123456789012:role/github-deploy-documind" }
  }
}

variables {
  github_repository = "example/DocuMind"
}

run "only_this_repos_environment_can_deploy" {
  command = apply

  assert {
    condition     = jsondecode(aws_iam_role.deploy.assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:sub"] == "repo:example/DocuMind:environment:aws-demo"
    error_message = "The role must trust exactly one repository's deploy environment."
  }
  assert {
    condition     = jsondecode(aws_iam_role.deploy.assume_role_policy).Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:aud"] == "sts.amazonaws.com"
    error_message = "The token's audience must be STS."
  }
  assert {
    condition     = !strcontains(aws_iam_role.deploy.assume_role_policy, "StringLike")
    error_message = "No wildcard matching on the GitHub token (repo:*, or any branch)."
  }
}

run "deploy_role_cannot_escalate" {
  command = apply

  assert {
    condition = alltrue([
      for s in jsondecode(aws_iam_role_policy.deploy.policy).Statement :
      !anytrue([for a in flatten([s.Action]) : a == "*" || a == "iam:*" || contains(["iam:CreateUser", "iam:CreateAccessKey", "iam:AttachRolePolicy", "iam:CreatePolicyVersion"], a)])
    ])
    error_message = "No admin, no users or access keys, no attaching managed policies."
  }
  assert {
    condition = alltrue([
      for s in jsondecode(aws_iam_role_policy.deploy.policy).Statement :
      alltrue([for r in flatten([s.Resource]) : r == "*" || !startswith(r, "arn:aws:iam::") || strcontains(r, ":role/documind-") || strcontains(r, ":role/aws-service-role/")])
    ])
    error_message = "IAM changes only to documind-* roles (so not to itself: github-deploy-documind)."
  }
  assert {
    condition = alltrue([
      for s in jsondecode(aws_iam_role_policy.deploy.policy).Statement :
      s.Resource != "*" || s.Sid == "WhoAmI" || try(s.Condition.StringEquals["aws:RequestedRegion"], "") == "eu-west-1"
    ])
    error_message = "Service-wide permissions are held to the deploy region."
  }
  assert {
    condition     = one([for s in jsondecode(aws_iam_role_policy.deploy.policy).Statement : s.Condition.StringEquals["iam:PassedToService"] if s.Action == "iam:PassRole"]) == "ecs-tasks.amazonaws.com"
    error_message = "Roles may be passed only to ECS tasks."
  }
}

run "state_bucket_is_private_versioned_tls_only" {
  command = apply

  assert {
    condition     = aws_s3_bucket_public_access_block.state.block_public_policy && aws_s3_bucket_public_access_block.state.restrict_public_buckets
    error_message = "The state bucket must never be public."
  }
  assert {
    condition     = aws_s3_bucket_versioning.state.versioning_configuration[0].status == "Enabled"
    error_message = "Versioning lets a bad apply be rolled back."
  }
  assert {
    condition     = jsondecode(aws_s3_bucket_policy.state.policy).Statement[0].Condition.Bool["aws:SecureTransport"] == "false"
    error_message = "Deny any request without TLS."
  }
}

run "a_wildcard_repository_is_refused" {
  command = plan
  variables {
    github_repository = "example/*"
  }
  expect_failures = [var.github_repository]
}
