# Security groups form a chain: allowed_cidrs -> ALB -> app -> database.
# Mocked AWS: no credentials, no API calls, no cost.

mock_provider "aws" {
  mock_data "aws_availability_zones" {
    defaults = { names = ["eu-west-1a", "eu-west-1b", "eu-west-1c"] }
  }
}

run "database_admits_only_the_app" {
  command = apply
  module {
    source = "./modules/network"
  }
  variables {
    name = "t"
  }

  assert {
    condition     = aws_vpc_security_group_ingress_rule.db_from_app.referenced_security_group_id == aws_security_group.app.id
    error_message = "The database must admit only the app's security group."
  }
  assert {
    condition     = aws_vpc_security_group_ingress_rule.db_from_app.cidr_ipv4 == null
    error_message = "The database must not admit an IP range."
  }
  assert {
    condition     = aws_vpc_security_group_ingress_rule.app_from_alb.referenced_security_group_id == aws_security_group.alb.id
    error_message = "The app must admit only the load balancer."
  }
  assert {
    condition     = aws_vpc_security_group_ingress_rule.app_from_alb.cidr_ipv4 == null
    error_message = "The app must not admit an IP range (its tasks have public IPs)."
  }
}

run "private_subnets_have_no_internet_route" {
  command = apply
  module {
    source = "./modules/network"
  }
  variables {
    name = "t"
  }

  assert {
    condition     = toset(aws_route_table_association.public[*].subnet_id) == toset(aws_subnet.public[*].id)
    error_message = "Only the public subnets may use the internet route table."
  }
  assert {
    condition     = alltrue([for s in aws_subnet.private : s.map_public_ip_on_launch == false])
    error_message = "Private subnets must not hand out public IPs."
  }
}
