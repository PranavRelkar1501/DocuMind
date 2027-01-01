# Least privilege for the task, secrets only by reference, and the load
# balancer open only to allowed networks.

mock_provider "aws" {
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

variables {
  name              = "t"
  region            = "eu-west-1"
  vpc_id            = "vpc-1"
  public_subnet_ids = ["subnet-a", "subnet-b"]
  alb_sg_id         = "sg-alb"
  app_sg_id         = "sg-app"
  allowed_cidrs     = ["203.0.113.7/32", "198.51.100.0/24"]
  image_tag         = "abc123"
  gemini_model      = "gemini-flash-latest"
  gemini_key_name   = "/documind/t/gemini_api_key"
  secret_arns = {
    DOCUMIND_DATABASE_URL = "arn:aws:ssm:eu-west-1:123456789012:parameter/documind/t/database_url"
    DOCUMIND_ADMIN_KEY    = "arn:aws:ssm:eu-west-1:123456789012:parameter/documind/t/admin_key"
  }
}

run "execution_role_is_least_privilege" {
  command = apply
  module {
    source = "./modules/app"
  }

  assert {
    # Only GetAuthorizationToken may use "*": it has no resource-level permissions.
    condition = alltrue([
      for s in jsondecode(aws_iam_role_policy.execution.policy).Statement :
      s.Resource != "*" && !contains(try(tolist(s.Resource), []), "*") if s.Action != ["ecr:GetAuthorizationToken"]
    ])
    error_message = "Only ecr:GetAuthorizationToken may have Resource \"*\"."
  }
  assert {
    condition = toset(one([
      for s in jsondecode(aws_iam_role_policy.execution.policy).Statement : s.Resource if s.Sid == "ReadTheseParameters"
      ])) == toset([
      "arn:aws:ssm:eu-west-1:123456789012:parameter/documind/t/database_url",
      "arn:aws:ssm:eu-west-1:123456789012:parameter/documind/t/admin_key",
      "arn:aws:ssm:eu-west-1:123456789012:parameter/documind/t/gemini_api_key",
    ])
    error_message = "The task may read exactly its three parameters, nothing else."
  }
  assert {
    condition     = alltrue([for s in jsondecode(aws_iam_role_policy.execution.policy).Statement : !anytrue([for a in s.Action : endswith(a, ":*")])])
    error_message = "No wildcard actions (service:*)."
  }
  assert {
    condition     = aws_ecs_task_definition.this.task_role_arn == null
    error_message = "DocuMind calls no AWS API: it gets no task role."
  }
}

run "secrets_reach_the_container_only_by_reference" {
  command = apply
  module {
    source = "./modules/app"
  }

  assert {
    condition = toset([for s in jsondecode(aws_ecs_task_definition.this.container_definitions)[0].secrets : s.name]) == toset(
    ["DOCUMIND_DATABASE_URL", "DOCUMIND_ADMIN_KEY", "DOCUMIND_GEMINI_API_KEY"])
    error_message = "The three secrets come from SSM (valueFrom)."
  }
  assert {
    condition = alltrue([
      for e in jsondecode(aws_ecs_task_definition.this.container_definitions)[0].environment :
      length(regexall("KEY|PASSWORD|SECRET|TOKEN|DATABASE_URL", e.name)) == 0
    ])
    error_message = "A secret-looking variable is set as plain environment: use secrets/valueFrom."
  }
  assert {
    condition     = jsondecode(aws_ecs_task_definition.this.container_definitions)[0].readonlyRootFilesystem
    error_message = "The container's root filesystem must be read-only."
  }
}

run "load_balancer_admits_only_allowed_networks" {
  command = apply
  module {
    source = "./modules/app"
  }

  assert {
    condition     = toset([for r in aws_vpc_security_group_ingress_rule.alb_http : r.cidr_ipv4]) == toset(var.allowed_cidrs)
    error_message = "One ingress rule per allowed network, and no others."
  }
  assert {
    condition     = aws_lb.this.idle_timeout >= 120
    error_message = "Free-tier Gemini answers can take over 60 s: keep the idle timeout at 120 s or more."
  }
  assert {
    condition     = aws_lb.this.drop_invalid_header_fields
    error_message = "Drop invalid HTTP headers (request smuggling)."
  }
}

run "operability" {
  command = apply
  module {
    source = "./modules/app"
  }

  assert {
    condition     = aws_cloudwatch_log_group.this.retention_in_days > 0
    error_message = "Logs need a retention period: the default keeps (and bills) them forever."
  }
  assert {
    condition     = aws_ecr_repository.this.image_tag_mutability == "IMMUTABLE" && aws_ecr_repository.this.image_scanning_configuration[0].scan_on_push
    error_message = "Image tags immutable, images scanned on push."
  }
  assert {
    condition     = aws_ecs_service.this.deployment_circuit_breaker[0].rollback
    error_message = "A release that never gets healthy must roll back."
  }
}
