# DustTrack on Amazon EKS (UC07). One "terraform apply" builds the whole platform:
#
#   network     VPC over 2 AZs: public subnets (ALB, NAT), private subnets (nodes), flow logs
#   ecr         3 image repositories: immutable tags, scan on push, lifecycle policy
#   cicd        GitHub Actions OIDC role: push to ECR, deploy into the app namespace only
#   cluster     EKS + managed node group + KMS secrets encryption + add-ons + IRSA roles
#   storage     EFS for shared photo uploads (ReadWriteMany)
#   kms         customer-managed key for Secrets Manager, EFS, logs and CloudTrail
#   cognito     user pool, app client, inspector/supervisor groups, demo users
#   secrets     application secrets in AWS Secrets Manager
#   tls         self-signed certificate imported into ACM (no domain available)
#   waf         AWS WAF on the ALB: IP reputation, bad inputs, core rules, rate limit
#   platform    namespace, storage classes, AWS Load Balancer Controller, External Secrets, RBAC
#   monitoring  Container Insights log groups, CloudWatch dashboard, alarms -> SNS e-mail
#   governance  CloudTrail audit trail (validated, KMS) and an AWS Budget with e-mail alerts
#
# The application itself (charts/dusttrack) is deployed by Argo CD (module gitops) from Git.

data "aws_caller_identity" "current" {}

locals {
  name         = "${var.project}-${var.environment}"
  cluster_name = local.name
  account_id   = data.aws_caller_identity.current.account_id

  tags = {
    Project     = var.project
    Environment = var.environment
    Owner       = var.owner
    UseCase     = "UC07"
    ManagedBy   = "terraform"
    Repository  = var.github_repository
  }
}

module "network" {
  source = "./modules/network"

  name               = local.name
  cluster_name       = local.cluster_name
  vpc_cidr           = var.vpc_cidr
  az_count           = var.az_count
  single_nat_gateway = var.single_nat_gateway
}

module "ecr" {
  source = "./modules/ecr"

  project      = var.project
  repositories = var.ecr_repositories
  create       = var.create_ecr_repositories
}

module "cicd" {
  source = "./modules/cicd"

  name                 = local.name
  account_id           = local.account_id
  region               = var.region
  cluster_name         = local.cluster_name
  github_repository    = var.github_repository
  github_owner_id      = var.github_owner_id
  github_repository_id = var.github_repository_id
  github_branches      = var.github_branches
  github_environments  = var.github_environments
  ecr_repository_arns  = values(module.ecr.repository_arns)
}

module "kms" {
  source = "./modules/kms"

  name         = local.name
  account_id   = local.account_id
  region       = var.region
  cluster_name = local.cluster_name
}

module "cognito" {
  source = "./modules/cognito"

  name           = "${var.project}-${var.environment}"
  demo_passwords = var.demo_passwords
}

module "secrets" {
  source = "./modules/secrets"

  secret_name          = "${var.project}/${var.environment}/app"
  kms_key_arn          = module.kms.key_arn
  demo_passwords       = module.cognito.demo_passwords
  cognito_user_pool_id = module.cognito.user_pool_id
  cognito_client_id    = module.cognito.client_id
  db_host              = module.database.address
  db_port              = module.database.port
}

module "database" {
  source = "./modules/database"

  name                        = local.name
  vpc_id                      = module.network.vpc_id
  private_subnet_ids          = module.network.database_subnet_ids
  node_security_group_id      = module.cluster.node_security_group_id
  alarm_topic_arn             = module.monitoring.alarm_topic_arn
  instance_class              = var.db_instance_class
  multi_az                    = var.db_multi_az
  restore_snapshot_identifier = var.db_restore_snapshot_identifier
}

module "cluster" {
  source = "./modules/cluster"

  cluster_name        = local.cluster_name
  kubernetes_version  = var.kubernetes_version
  vpc_id              = module.network.vpc_id
  private_subnet_ids  = module.network.private_subnet_ids
  public_access_cidrs = var.cluster_endpoint_public_access_cidrs
  node_instance_types = var.node_instance_types
  node_min_size       = var.node_min_size
  node_desired_size   = var.node_desired_size
  node_max_size       = var.node_max_size
  node_disk_size_gb   = var.node_disk_size_gb
  deployer_role_arn   = module.cicd.role_arn
  deployer_group      = "${var.project}-deployers"

  cluster_admin_principal_arns = var.cluster_admin_principal_arns

  enable_cluster_creator_admin_permissions = var.enable_cluster_creator_admin_permissions
  addon_versions                           = var.eks_addon_versions
  app_secret_arn                           = module.secrets.secret_arn
  extra_secret_arns                        = [module.database.master_secret_arn]
  app_kms_key_arn                          = module.kms.key_arn

  # Container Insights log groups (with retention) must exist before the
  # CloudWatch agent add-on starts, or the agent creates them without retention.
  container_insights_log_groups = module.monitoring.log_group_names
}

module "storage" {
  source = "./modules/storage"

  name                   = local.name
  vpc_id                 = module.network.vpc_id
  private_subnet_ids     = module.network.private_subnet_ids
  node_security_group_id = module.cluster.node_security_group_id
  kms_key_arn            = module.kms.key_arn
}

module "waf" {
  source = "./modules/waf"

  name                = local.name
  rate_limit_per_5min = var.waf_rate_limit_per_5min
  kms_key_arn         = module.kms.key_arn
}

module "tls" {
  source = "./modules/tls"

  common_name = "${var.project}.internal"
}

module "platform" {
  source = "./modules/platform"

  cluster_name              = module.cluster.cluster_name
  region                    = var.region
  vpc_id                    = module.network.vpc_id
  app_namespace             = var.app_namespace
  efs_file_system_id        = module.storage.file_system_id
  lb_controller_role_arn    = module.cluster.lb_controller_role_arn
  external_secrets_role_arn = module.cluster.external_secrets_role_arn
  deployer_group            = "${var.project}-deployers"

  # Helm releases need the node group and the core add-ons first.
  depends_on = [module.cluster]
}

# GitOps: Argo CD pulls charts/dusttrack from Git and deploys the application.
module "gitops" {
  source = "./modules/gitops"
  count  = var.enable_gitops ? 1 : 0

  argocd_chart_version      = var.argocd_chart_version
  argocd_apps_chart_version = var.argocd_apps_chart_version
  repo_url                  = var.gitops_repo_url
  target_revision           = var.gitops_target_revision
  chart_path                = "charts/dusttrack"
  values_file               = "values-${var.environment}.yaml"
  app_namespace             = var.app_namespace
  self_heal                 = var.argocd_self_heal
  # Rebuilt with the platform, so they come from Terraform, not from Git.
  helm_parameters = {
    "ingress.certificateArn"   = module.tls.certificate_arn
    "ingress.wafAclArn"        = module.waf.web_acl_arn
    "clusterName"              = local.cluster_name
    "database.masterSecretArn" = module.database.master_secret_arn
  }

  # Argo CD's first sync needs the load balancer controller and External Secrets (webhooks, CRDs).
  depends_on = [module.platform]
}

module "monitoring" {
  source = "./modules/monitoring"

  name          = local.name
  cluster_name  = local.cluster_name
  region        = var.region
  app_namespace = var.app_namespace
  alarm_email   = var.alarm_email
  kms_key_arn   = module.kms.key_arn

  control_plane_log_group = module.cluster.control_plane_log_group_name
}

module "governance" {
  source = "./modules/governance"

  name               = local.name
  region             = var.region
  kms_key_arn        = module.kms.key_arn
  alert_email        = var.alarm_email
  monthly_budget_usd = var.monthly_budget_usd
}

# The GitHub OIDC provider moved to infra/bootstrap (2026-12-13), which is never destroyed. Forget it
# here without deleting it from AWS.
removed {
  from = module.cicd.aws_iam_openid_connect_provider.github
  lifecycle {
    destroy = false
  }
}

# Cluster admin access is now listed explicitly (cluster_admin_principal_arns) instead of the
# module's automatic "cluster creator" entry. On the existing cluster the creator entry is the same
# principal as admin_1 (user parth-terraform), so it is renamed in state, never deleted and re-created
# (EKS allows one access entry per principal; a delete/create swap could lock the admin out).
moved {
  from = module.cluster.module.eks.aws_eks_access_entry.this["cluster_creator"]
  to   = module.cluster.module.eks.aws_eks_access_entry.this["admin_1"]
}
moved {
  from = module.cluster.module.eks.aws_eks_access_policy_association.this["cluster_creator_admin"]
  to   = module.cluster.module.eks.aws_eks_access_policy_association.this["admin_1_admin"]
}
