locals {
  name       = "documind-${var.env}"
  ssm_prefix = "/documind/${var.env}"
}

module "network" {
  source = "./modules/network"
  name   = local.name
}

module "data" {
  source     = "./modules/data"
  name       = local.name
  ssm_prefix = local.ssm_prefix

  private_subnet_ids  = module.network.private_subnet_ids
  db_sg_id            = module.network.db_sg_id
  deletion_protection = var.db_deletion_protection
}

module "app" {
  source = "./modules/app"
  name   = local.name
  region = var.region

  vpc_id            = module.network.vpc_id
  public_subnet_ids = module.network.public_subnet_ids
  alb_sg_id         = module.network.alb_sg_id
  app_sg_id         = module.network.app_sg_id
  allowed_cidrs     = var.allowed_cidrs

  image_tag       = var.image_tag
  gemini_model    = var.gemini_model
  secret_arns     = module.data.secret_arns
  gemini_key_name = "${local.ssm_prefix}/gemini_api_key"
}

resource "aws_budgets_budget" "monthly" {
  name         = "${local.name}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  dynamic "notification" {
    for_each = [50, 80, 100]
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value
      threshold_type             = "PERCENTAGE"
      notification_type          = "FORECASTED"
      subscriber_email_addresses = [var.budget_email]
    }
  }
}
