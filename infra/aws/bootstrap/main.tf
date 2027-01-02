data "aws_caller_identity" "this" {}
data "aws_partition" "this" {}

locals {
  account   = data.aws_caller_identity.this.account_id
  partition = data.aws_partition.this.partition
  github    = "token.actions.githubusercontent.com"
  # Everything the app's Terraform creates is named documind-<env>.
  prefix = "documind-"
}

# --- Terraform state: versioned, encrypted, private, TLS only ---

# trivy:ignore:AWS-0089 access logs need a second bucket; versioning plus CloudTrail record who changed the state
resource "aws_s3_bucket" "state" {
  bucket = "documind-tfstate-${local.account}"
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration {
    status = "Enabled" # a bad apply can be rolled back to the previous state
  }
}

# trivy:ignore:AWS-0132 the state holds no secrets (write-only arguments); a customer KMS key costs per month
resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_policy" "state" {
  bucket = aws_s3_bucket.state.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "TlsOnly"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.state.arn, "${aws_s3_bucket.state.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
}

# --- GitHub OIDC: short-lived credentials, no AWS keys stored in GitHub ---

resource "aws_iam_openid_connect_provider" "github" {
  count          = var.create_oidc_provider ? 1 : 0
  url            = "https://${local.github}"
  client_id_list = ["sts.amazonaws.com"]
  # No thumbprint: AWS verifies GitHub's certificate itself.
}

locals {
  oidc_provider_arn = "arn:${local.partition}:iam::${local.account}:oidc-provider/${local.github}"

  # Only a job in this repository's environment may assume the role: not a
  # fork, not another branch without the environment, not another repo.
  trust_policy = {
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Federated = local.oidc_provider_arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = {
          "${local.github}:aud" = "sts.amazonaws.com"
          "${local.github}:sub" = "repo:${var.github_repository}:environment:${var.github_environment}"
        }
      }
    }]
  }

  region_only = { StringEquals = { "aws:RequestedRegion" = var.region } }

  # Terraform needs to create networks, databases and roles, so this is broad
  # by service, but held to one region, and IAM is held to documind-* roles
  # that only ECS tasks can use. It cannot create users or access keys, or
  # touch any other role, including itself.
  deploy_policy = {
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "State"
        Effect = "Allow"
        Action = ["s3:ListBucket", "s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = [
          aws_s3_bucket.state.arn,
          "${aws_s3_bucket.state.arn}/*",
        ]
      },
      {
        Sid    = "AppServicesInOneRegion"
        Effect = "Allow"
        Action = [
          "ec2:*", "ecs:*", "ecr:*", "rds:*", "elasticloadbalancing:*",
          "logs:*", "ssm:*", "application-autoscaling:*",
        ]
        Resource  = "*"
        Condition = local.region_only
      },
      {
        Sid      = "Budget" # Budgets is a global service: no region condition
        Effect   = "Allow"
        Action   = ["budgets:ViewBudget", "budgets:ModifyBudget", "budgets:ListTagsForResource", "budgets:TagResource", "budgets:UntagResource"]
        Resource = "arn:${local.partition}:budgets::${local.account}:budget/${local.prefix}*"
      },
      {
        Sid    = "AppRolesOnly"
        Effect = "Allow"
        Action = [
          "iam:CreateRole", "iam:DeleteRole", "iam:GetRole", "iam:TagRole", "iam:UntagRole",
          "iam:UpdateAssumeRolePolicy", "iam:ListRolePolicies", "iam:ListAttachedRolePolicies",
          "iam:GetRolePolicy", "iam:PutRolePolicy", "iam:DeleteRolePolicy", "iam:ListInstanceProfilesForRole",
        ]
        Resource = "arn:${local.partition}:iam::${local.account}:role/${local.prefix}*"
      },
      {
        Sid      = "PassAppRolesToEcsOnly"
        Effect   = "Allow"
        Action   = "iam:PassRole"
        Resource = "arn:${local.partition}:iam::${local.account}:role/${local.prefix}*"
        Condition = {
          StringEquals = { "iam:PassedToService" = "ecs-tasks.amazonaws.com" }
        }
      },
      {
        Sid      = "ServiceLinkedRoles" # ECS, ELB and RDS create these on first use
        Effect   = "Allow"
        Action   = "iam:CreateServiceLinkedRole"
        Resource = "arn:${local.partition}:iam::${local.account}:role/aws-service-role/*"
        Condition = {
          StringEquals = {
            "iam:AWSServiceName" = ["ecs.amazonaws.com", "elasticloadbalancing.amazonaws.com", "rds.amazonaws.com"]
          }
        }
      },
      {
        Sid      = "WhoAmI"
        Effect   = "Allow"
        Action   = ["sts:GetCallerIdentity", "ec2:DescribeAvailabilityZones"]
        Resource = "*"
      },
    ]
  }
}

resource "aws_iam_role" "deploy" {
  name                 = "github-deploy-documind" # not documind-*: it can't edit itself
  assume_role_policy   = jsonencode(local.trust_policy)
  max_session_duration = 3600
}

resource "aws_iam_role_policy" "deploy" {
  name   = "deploy-documind"
  role   = aws_iam_role.deploy.id
  policy = jsonencode(local.deploy_policy)
}
