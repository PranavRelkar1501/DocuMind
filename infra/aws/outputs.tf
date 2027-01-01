output "url" {
  description = "Where DocuMind answers (HTTP; restricted to allowed_cidrs)."
  value       = "http://${module.app.alb_dns_name}"
}

output "ecr_repository_url" {
  description = "Push the image here, tagged with the git SHA."
  value       = module.app.ecr_repository_url
}

output "cluster" {
  value = module.app.cluster_name
}

output "migrate_command" {
  description = "Run the database migrations as a one-off task."
  value       = module.app.migrate_command
}

output "gemini_key_parameter" {
  description = "Write the Gemini key here once: aws ssm put-parameter --type SecureString --name <this> --value ..."
  value       = "${local.ssm_prefix}/gemini_api_key"
}
