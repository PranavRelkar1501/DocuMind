# ECR, the ECS Fargate service, its load balancer, logs and IAM.

variable "name" {
  type = string
}

variable "region" {
  type = string
}

variable "vpc_id" {
  type = string
}

variable "public_subnet_ids" {
  type = list(string)
}

variable "alb_sg_id" {
  type = string
}

variable "app_sg_id" {
  type = string
}

variable "allowed_cidrs" {
  type = list(string)
}

variable "image_tag" {
  type = string
}

variable "gemini_model" {
  type = string
}

variable "secret_arns" {
  description = "Environment variable name -> SSM parameter ARN."
  type        = map(string)
}

variable "gemini_key_name" {
  description = "SSM parameter the operator writes the Gemini key to (not managed here)."
  type        = string
}

variable "log_retention_days" {
  type    = number
  default = 14
}

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}

locals {
  container   = "documind"
  gemini_arn  = "arn:${data.aws_partition.current.partition}:ssm:${var.region}:${data.aws_caller_identity.current.account_id}:parameter${var.gemini_key_name}"
  secret_arns = merge(var.secret_arns, { DOCUMIND_GEMINI_API_KEY = local.gemini_arn })
}

# --------------------------------------------------------------------- images
# trivy:ignore:AWS-0033 AWS-managed encryption is on; a customer KMS key costs per month for no gain here
resource "aws_ecr_repository" "this" {
  name                 = var.name
  image_tag_mutability = "IMMUTABLE" # a tag (the git SHA) always means the same image
  force_delete         = true        # a demo torn down the same day; see ADR 0009

  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "this" {
  repository = aws_ecr_repository.this.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the last 10 images"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 10 }
      action       = { type = "expire" }
    }]
  })
}

# trivy:ignore:AWS-0017 AWS-managed encryption is on; a customer KMS key costs per month for no gain here
resource "aws_cloudwatch_log_group" "this" {
  name              = "/ecs/${var.name}"
  retention_in_days = var.log_retention_days
}

# ------------------------------------------------------------------------ IAM
# The execution role is what ECS uses to start the task: pull this image,
# write this log group, read exactly these parameters. Nothing else.
# There is no task role: DocuMind itself calls no AWS API.
# Policies are built with jsonencode, not the policy-document data source:
# the offline tests then check the exact JSON AWS would receive.
locals {
  execution_policy = {
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "EcrLogin"
        Effect   = "Allow"
        Action   = ["ecr:GetAuthorizationToken"]
        Resource = "*" # this action has no resource-level permissions
      },
      {
        Sid      = "PullThisRepository"
        Effect   = "Allow"
        Action   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"]
        Resource = [aws_ecr_repository.this.arn]
      },
      {
        Sid      = "WriteThisLogGroup"
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = ["${aws_cloudwatch_log_group.this.arn}:*"]
      },
      {
        Sid      = "ReadTheseParameters"
        Effect   = "Allow"
        Action   = ["ssm:GetParameters"]
        Resource = values(local.secret_arns)
      },
    ]
  }
}

resource "aws_iam_role" "execution" {
  name = "${var.name}-execution"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "ecs-tasks.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "execution" {
  name   = "start-documind"
  role   = aws_iam_role.execution.id
  policy = jsonencode(local.execution_policy)
}

# ------------------------------------------------------------------------ ECS
# trivy:ignore:AWS-0034 Container Insights bills per metric; the demo has CloudWatch logs and the app's /metrics
resource "aws_ecs_cluster" "this" {
  name = var.name
}

resource "aws_ecs_task_definition" "this" {
  family                   = var.name
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 512
  memory                   = 1024 # the embedding model lives in memory
  execution_role_arn       = aws_iam_role.execution.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  volume {
    name = "tmp" # writable scratch space; the root filesystem is read-only
  }

  container_definitions = jsonencode([{
    name                   = local.container
    image                  = "${aws_ecr_repository.this.repository_url}:${var.image_tag}"
    essential              = true
    readonlyRootFilesystem = true
    portMappings           = [{ containerPort = 8000, protocol = "tcp" }]
    mountPoints            = [{ sourceVolume = "tmp", containerPath = "/tmp" }]
    linuxParameters        = { initProcessEnabled = true }

    environment = [
      { name = "DOCUMIND_GEMINI_MODEL", value = var.gemini_model },
    ]
    secrets = [for env, arn in local.secret_arns : { name = env, valueFrom = arn }]

    healthCheck = {
      command     = ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"]
      interval    = 15
      timeout     = 5
      retries     = 3
      startPeriod = 60
    }

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.this.name
        awslogs-region        = var.region
        awslogs-stream-prefix = local.container
      }
    }
  }])
}

resource "aws_ecs_service" "this" {
  name            = var.name
  cluster         = aws_ecs_cluster.this.id
  task_definition = aws_ecs_task_definition.this.arn
  desired_count   = 1
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = var.public_subnet_ids
    security_groups  = [var.app_sg_id]
    assign_public_ip = true # outbound only (no NAT): inbound is closed by the group
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.this.arn
    container_name   = local.container
    container_port   = 8000
  }

  health_check_grace_period_seconds = 90

  deployment_circuit_breaker {
    enable   = true
    rollback = true # a release that never gets healthy goes back to the last one
  }

  depends_on = [aws_lb_listener.http]
}

# ---------------------------------------------------------------- load balancer
# trivy:ignore:AWS-0053 internet-facing is its job; ingress is limited to allowed_cidrs (tests/app.tftest.hcl)
resource "aws_lb" "this" {
  name                       = var.name
  load_balancer_type         = "application"
  internal                   = false
  security_groups            = [var.alb_sg_id]
  subnets                    = var.public_subnet_ids
  drop_invalid_header_fields = true
  idle_timeout               = 120 # free-tier Gemini answers can take over 60 s
}

resource "aws_lb_target_group" "this" {
  name                 = var.name
  port                 = 8000
  protocol             = "HTTP"
  target_type          = "ip"
  vpc_id               = var.vpc_id
  deregistration_delay = 30

  health_check {
    path                = "/healthz"
    matcher             = "200"
    interval            = 15
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }
}

# trivy:ignore:AWS-0054 no domain means no certificate (ADR 0009); HTTP only from allowed_cidrs
resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.this.arn
  port              = 80
  protocol          = "HTTP" # no domain, no certificate: see ADR 0009

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.this.arn
  }
}

resource "aws_vpc_security_group_ingress_rule" "alb_http" {
  for_each          = toset(var.allowed_cidrs)
  security_group_id = var.alb_sg_id
  cidr_ipv4         = each.value
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
  description       = "HTTP from an allowed network"
}

# -------------------------------------------------------------------- outputs
output "alb_dns_name" {
  value = aws_lb.this.dns_name
}

output "ecr_repository_url" {
  value = aws_ecr_repository.this.repository_url
}

output "cluster_name" {
  value = aws_ecs_cluster.this.name
}

output "migrate_command" {
  value = join(" ", [
    "aws ecs run-task --cluster ${aws_ecs_cluster.this.name}",
    "--task-definition ${aws_ecs_task_definition.this.family} --launch-type FARGATE",
    "--network-configuration 'awsvpcConfiguration={subnets=[${join(",", var.public_subnet_ids)}],securityGroups=[${var.app_sg_id}],assignPublicIp=ENABLED}'",
    "--overrides '{\"containerOverrides\":[{\"name\":\"${local.container}\",\"command\":[\"alembic\",\"upgrade\",\"head\"]}]}'",
  ])
}
