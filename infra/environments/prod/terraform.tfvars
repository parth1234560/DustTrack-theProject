# prod: same modules and code as dev, sized for availability. Defined for environment parity; NOT deployed
# (it would roughly double the cost, see docs/PROOF_OF_WORK.md). Apply only with TF_ENV=prod scripts/eks/up.sh.
environment = "prod"
region      = "ap-south-1"

vpc_cidr           = "10.50.0.0/16" # does not overlap dev, so the two VPCs could be peered
az_count           = 3
single_nat_gateway = false # one NAT gateway per AZ: an AZ failure does not cut outbound traffic

kubernetes_version                   = "1.36"
cluster_endpoint_public_access_cidrs = ["0.0.0.0/0"] # IAM-authenticated; use a self-hosted runner in the VPC to close it

node_instance_types = ["m7i-flex.large"] # a GPU node group would be added here for fast inference if the account allowed it
node_min_size       = 3
node_desired_size   = 3
node_max_size       = 6
node_disk_size_gb   = 50

create_ecr_repositories = false # reuse dev's repositories: promote the same scanned image digests
github_repository       = "parth1234560/DustTrack-theProject"
github_owner_id         = "71459513" # public ids: GitHub puts them in the OIDC subject
github_repository_id    = "1410885009"
github_branches         = ["main"]
github_environments     = ["eks-prod"] # add required reviewers to this GitHub environment

waf_rate_limit_per_5min = 2000
monthly_budget_usd      = 250

# GitOps: Argo CD deploys charts/dusttrack with values-prod.yaml from this branch
enable_gitops          = true
gitops_target_revision = "main"

