# Inputs that must be refused, and the budget alarm.

mock_provider "aws" {
  mock_data "aws_availability_zones" {
    defaults = { names = ["eu-west-1a", "eu-west-1b"] }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
  mock_data "aws_partition" {
    defaults = { partition = "aws" }
  }
  # Realistic ARNs: the provider validates them, and mocks invent random strings.
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::123456789012:role/t-execution" }
  }
  mock_resource "aws_lb" {
    defaults = { arn = "arn:aws:elasticloadbalancing:eu-west-1:123456789012:loadbalancer/app/t/1", dns_name = "t-1.eu-west-1.elb.amazonaws.com" }
  }
  mock_resource "aws_lb_target_group" {
    defaults = { arn = "arn:aws:elasticloadbalancing:eu-west-1:123456789012:targetgroup/t/1" }
  }
  mock_resource "aws_ecr_repository" {
    defaults = { arn = "arn:aws:ecr:eu-west-1:123456789012:repository/t", repository_url = "123456789012.dkr.ecr.eu-west-1.amazonaws.com/t" }
  }
  mock_resource "aws_cloudwatch_log_group" {
    defaults = { arn = "arn:aws:logs:eu-west-1:123456789012:log-group:/ecs/t" }
  }
  mock_resource "aws_ecs_cluster" {
    defaults = { arn = "arn:aws:ecs:eu-west-1:123456789012:cluster/t", id = "arn:aws:ecs:eu-west-1:123456789012:cluster/t" }
  }
  mock_resource "aws_ecs_task_definition" {
    defaults = { arn = "arn:aws:ecs:eu-west-1:123456789012:task-definition/t:1" }
  }
  mock_resource "aws_ssm_parameter" {
    defaults = { arn = "arn:aws:ssm:eu-west-1:123456789012:parameter/documind/demo/x" }
  }
}
mock_provider "random" {}

variables {
  allowed_cidrs = ["203.0.113.7/32"]
  budget_email  = "ops@example.com"
}

run "the_world_is_refused_by_default" {
  command = plan
  variables {
    allowed_cidrs = ["0.0.0.0/0"]
  }
  expect_failures = [var.allowed_cidrs]
}

run "the_world_is_allowed_only_when_asked" {
  command = plan
  variables {
    allowed_cidrs = ["0.0.0.0/0"]
    allow_public  = true
  }
}

run "a_bad_env_name_is_refused" {
  command = plan
  variables {
    env = "Prod_1"
  }
  expect_failures = [var.env]
}

run "budget_alarm_at_three_thresholds" {
  command = apply

  assert {
    condition     = toset([for n in aws_budgets_budget.monthly.notification : n.threshold]) == toset([50, 80, 100])
    error_message = "The budget alarm warns at 50%, 80% and 100% of the forecast."
  }
  assert {
    condition     = output.gemini_key_parameter == "/documind/demo/gemini_api_key"
    error_message = "The Gemini key parameter path is what the README tells the operator."
  }
}
