# dev: the environment that is deployed for UC07 (Free Tier node type, lowest cost).
# Personal values (alarm_email, demo_passwords) stay in the git-ignored infra/eks/terraform.tfvars.
environment = "dev"
region      = "ap-south-1"

vpc_cidr           = "10.40.0.0/16"
az_count           = 2
single_nat_gateway = true # one NAT gateway: cheaper, but outbound traffic depends on one AZ

kubernetes_version = "1.36"
# Public endpoint, still authenticated by IAM + EKS access entries; needed by GitHub-hosted runners (CI/CD deploy).
cluster_endpoint_public_access_cidrs = ["0.0.0.0/0"]

node_instance_types = ["m7i-flex.large"] # the account allows Free Tier instance types only
node_min_size       = 2
node_desired_size   = 2
node_max_size       = 3
node_disk_size_gb   = 50

create_ecr_repositories     = true # ECR is account-wide; dev owns the repositories
create_github_oidc_provider = true # one GitHub OIDC provider per account; dev owns it
github_repository           = "parth1234560/DustTrack-theProject"
github_owner_id             = "71459513" # public ids: GitHub puts them in the OIDC subject
github_repository_id        = "1410885009"
github_branches             = ["dusttrack-eks-deployment", "main"]
github_environments         = ["eks-dev"]

waf_rate_limit_per_5min = 2000
monthly_budget_usd      = 50
