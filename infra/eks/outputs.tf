output "region" {
  value = var.region
}

output "account_id" {
  value = local.account_id
}

output "cluster_name" {
  value = module.cluster.cluster_name
}

output "kubeconfig_command" {
  description = "Configure kubectl for the cluster"
  value       = "aws eks update-kubeconfig --name ${module.cluster.cluster_name} --region ${var.region}"
}

output "ecr_registry" {
  value = "${local.account_id}.dkr.ecr.${var.region}.amazonaws.com"
}

output "ecr_repository_urls" {
  value = module.ecr.repository_urls
}

output "acm_certificate_arn" {
  description = "Self-signed certificate used by the ALB Ingress"
  value       = module.tls.certificate_arn
}

output "waf_web_acl_arn" {
  description = "AWS WAF web ACL attached to the ALB"
  value       = module.waf.web_acl_arn
}

output "efs_file_system_id" {
  value = module.storage.file_system_id
}

output "app_secret_name" {
  value = module.secrets.secret_name
}

output "github_actions_role_arn" {
  description = "Set as the GitHub repository variable AWS_DEPLOY_ROLE_ARN"
  value       = module.cicd.role_arn
}

output "cloudwatch_dashboard_url" {
  value = "https://${var.region}.console.aws.amazon.com/cloudwatch/home?region=${var.region}#dashboards/dashboard/${module.monitoring.dashboard_name}"
}

output "alarm_topic_arn" {
  value = module.monitoring.alarm_topic_arn
}

output "cognito_user_pool_id" {
  value = module.cognito.user_pool_id
}

output "cognito_client_id" {
  value = module.cognito.client_id
}

output "cloudtrail_bucket" {
  value = module.governance.trail_bucket
}

output "budget_name" {
  value = module.governance.budget_name
}
