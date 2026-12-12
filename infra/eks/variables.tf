variable "project" {
  description = "Project name, used as a prefix for resource names"
  type        = string
  default     = "dusttrack"
}

variable "environment" {
  description = "Environment name (dev, staging, prod)"
  type        = string
  default     = "dev"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,11}$", var.environment))
    error_message = "environment: 2-12 lowercase letters, digits or '-' (it is part of resource names)."
  }
}

variable "owner" {
  description = "Owner tag value"
  type        = string
  default     = "parth"
}

variable "region" {
  description = "AWS region"
  type        = string
  default     = "ap-south-1"
  validation {
    condition     = can(regex("^[a-z]{2}(-[a-z]+)+-[0-9]$", var.region))
    error_message = "region must be an AWS region code such as ap-south-1."
  }
}

# ---------------------------------------------------------------- network
variable "vpc_cidr" {
  description = "VPC CIDR block"
  type        = string
  default     = "10.40.0.0/16"
  validation {
    condition     = can(cidrhost(var.vpc_cidr, 0)) && tonumber(split("/", var.vpc_cidr)[1]) <= 20
    error_message = "vpc_cidr must be a valid CIDR of /20 or larger (room for 2-3 public + private subnets)."
  }
}

variable "az_count" {
  description = "Number of Availability Zones (2 or 3)"
  type        = number
  default     = 2
  validation {
    condition     = var.az_count >= 2 && var.az_count <= 3
    error_message = "az_count must be 2 or 3 (EKS needs subnets in at least two AZs)."
  }
}

variable "single_nat_gateway" {
  description = "One shared NAT gateway (cheaper) instead of one per AZ (highly available)"
  type        = bool
  default     = true
}

# ---------------------------------------------------------------- cluster
variable "kubernetes_version" {
  description = "EKS Kubernetes version"
  type        = string
  default     = "1.36"
  validation {
    condition     = can(regex("^1\\.[0-9]{2}$", var.kubernetes_version))
    error_message = "kubernetes_version must look like 1.36."
  }
}

variable "cluster_endpoint_public_access_cidrs" {
  description = "CIDRs allowed to reach the public EKS API endpoint. Restrict to your IP (x.x.x.x/32)."
  type        = list(string)
  default     = ["0.0.0.0/0"]
  validation {
    condition     = length(var.cluster_endpoint_public_access_cidrs) > 0 && alltrue([for c in var.cluster_endpoint_public_access_cidrs : can(cidrhost(c, 0))])
    error_message = "cluster_endpoint_public_access_cidrs must be a non-empty list of valid CIDRs."
  }
}

variable "eks_addon_versions" {
  description = "Pinned EKS add-on versions for kubernetes_version (list: aws eks describe-addon-versions --kubernetes-version <v> --addon-name <name>)"
  type        = map(string)
  default = {
    "vpc-cni"                         = "v1.23.3-eksbuild.3"
    "kube-proxy"                      = "v1.36.0-eksbuild.74"
    "coredns"                         = "v1.14.7-eksbuild.42"
    "eks-pod-identity-agent"          = "v1.5.0-eksbuild.3"
    "metrics-server"                  = "v0.9.1-eksbuild.2"
    "aws-ebs-csi-driver"              = "v1.69.0-eksbuild.1"
    "aws-efs-csi-driver"              = "v4.0.0-eksbuild.1"
    "amazon-cloudwatch-observability" = "v8.0.1-eksbuild.1"
  }
  validation {
    condition = length(setsubtract(["vpc-cni", "kube-proxy", "coredns", "eks-pod-identity-agent", "metrics-server",
    "aws-ebs-csi-driver", "aws-efs-csi-driver", "amazon-cloudwatch-observability"], keys(var.eks_addon_versions))) == 0
    error_message = "eks_addon_versions needs a version for each of the 8 add-ons."
  }
}

variable "cluster_admin_principal_arns" {
  description = "Extra IAM principals given EKS cluster-admin access (e.g. the Terraform execution role from infra/bootstrap)"
  type        = list(string)
  default     = []
  validation {
    condition     = alltrue([for a in var.cluster_admin_principal_arns : can(regex("^arn:aws:iam::[0-9]{12}:role/", a))])
    error_message = "cluster_admin_principal_arns must be IAM role ARNs."
  }
}

variable "node_instance_types" {
  description = "Instance types of the managed node group. Ollama requests 5 GiB RAM, so >= 8 GiB nodes. m7i-flex.large is Free Tier eligible."
  type        = list(string)
  default     = ["m7i-flex.large"]
}

variable "node_min_size" {
  description = "Minimum number of worker nodes"
  type        = number
  default     = 2
}

variable "node_desired_size" {
  description = "Desired number of worker nodes"
  type        = number
  default     = 2
}

variable "node_max_size" {
  description = "Maximum number of worker nodes"
  type        = number
  default     = 3
  validation {
    condition     = var.node_max_size >= var.node_desired_size && var.node_desired_size >= var.node_min_size && var.node_min_size >= 1 && var.node_max_size <= 6
    error_message = "Need 1 <= node_min_size <= node_desired_size <= node_max_size <= 6 (cost guard-rail)."
  }
}

variable "node_disk_size_gb" {
  description = "Root volume size of each node (container images incl. the 3.5 GB Ollama image)"
  type        = number
  default     = 50
  validation {
    condition     = var.node_disk_size_gb >= 30 && var.node_disk_size_gb <= 200
    error_message = "node_disk_size_gb must be 30-200 (the Ollama image alone is about 3.5 GB)."
  }
}

variable "app_namespace" {
  description = "Kubernetes namespace of the application"
  type        = string
  default     = "dusttrack"
}

# ---------------------------------------------------------------- ECR
variable "ecr_repositories" {
  description = "ECR repositories (one per application image)"
  type        = list(string)
  default     = ["frontend", "backend", "ai"]
}

variable "create_ecr_repositories" {
  description = "Create the ECR repositories in this environment (they are account-wide: true in dev, false in a prod stack in the same account)"
  type        = bool
  default     = true
}

# ---------------------------------------------------------------- CI/CD
variable "github_repository" {
  description = "GitHub repository (owner/name) allowed to assume the CI/CD role via OIDC"
  type        = string
  default     = "parth1234560/DustTrack-theProject"
}

variable "github_owner_id" {
  description = "Numeric GitHub owner id, used in the immutable OIDC subject repo:<owner>@<id>/<repo>@<id> (public, from the GitHub API)"
  type        = string
  default     = ""
  validation {
    condition     = can(regex("^[0-9]*$", var.github_owner_id))
    error_message = "github_owner_id must be numeric or empty."
  }
}

variable "github_repository_id" {
  description = "Numeric GitHub repository id, used in the immutable OIDC subject (public, from the GitHub API)"
  type        = string
  default     = ""
  validation {
    condition     = can(regex("^[0-9]*$", var.github_repository_id))
    error_message = "github_repository_id must be numeric or empty."
  }
}

variable "github_branches" {
  description = "Branches whose workflows may push images and deploy"
  type        = list(string)
  default     = ["dusttrack-eks-deployment", "main"]
}

variable "github_environments" {
  description = "GitHub environments whose jobs may deploy (protect them with required reviewers)"
  type        = list(string)
  default     = ["eks-dev"]
}

variable "create_github_oidc_provider" {
  description = "Create the GitHub Actions OIDC provider (only one may exist per account)"
  type        = bool
  default     = true
}

# ---------------------------------------------------------------- edge security
variable "waf_rate_limit_per_5min" {
  description = "AWS WAF: requests per 5 minutes per client IP before blocking"
  type        = number
  default     = 2000
  validation {
    condition     = var.waf_rate_limit_per_5min >= 100 && var.waf_rate_limit_per_5min <= 2000000000
    error_message = "waf_rate_limit_per_5min must be between 100 and 2,000,000,000."
  }
}

# ---------------------------------------------------------------- monitoring
variable "alarm_email" {
  description = "E-mail address for CloudWatch alarm notifications (confirm the SNS subscription mail). Empty = no subscription."
  type        = string
  default     = ""
  validation {
    condition     = var.alarm_email == "" || can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.alarm_email))
    error_message = "alarm_email must be empty or a valid e-mail address."
  }
}

variable "demo_passwords" {
  description = "Optional fixed passwords of the Cognito demo users, e.g. { inspector1 = \"...\" }. Set only in the git-ignored terraform.tfvars; default: generated."
  type        = map(string)
  default     = {}
  sensitive   = true
}

variable "monthly_budget_usd" {
  description = "Monthly AWS cost budget (USD); e-mail alerts to alarm_email at 50/80/100 % and on forecast"
  type        = number
  default     = 50
  validation {
    condition     = var.monthly_budget_usd > 0
    error_message = "monthly_budget_usd must be positive."
  }
}
