# Amazon EKS control plane + one managed node group (private subnets).
#
# Security:
#   * Kubernetes Secrets envelope-encrypted with a customer-managed KMS key
#   * API endpoint: private + public restricted to var.public_access_cidrs
#   * control-plane logs (api, audit, authenticator) to CloudWatch
#   * EKS access entries (no aws-auth ConfigMap); the CI role is mapped to a
#     Kubernetes group that is bound to the app namespace only (modules/platform)
#   * every add-on that calls AWS uses its own least-privilege IRSA role
#   * nodes: IMDSv2 required, encrypted gp3 root volumes

module "eks" {
  #checkov:skip=CKV_TF_1:Registry module pinned to an exact version; the registry does not serve commit hashes.
  source  = "terraform-aws-modules/eks/aws"
  version = "20.37.2"

  cluster_name    = var.cluster_name
  cluster_version = var.kubernetes_version

  vpc_id                   = var.vpc_id
  subnet_ids               = var.private_subnet_ids
  control_plane_subnet_ids = var.private_subnet_ids

  cluster_endpoint_private_access      = true
  cluster_endpoint_public_access       = true
  cluster_endpoint_public_access_cidrs = var.public_access_cidrs

  # The EKS metrics-server add-on serves on 10251, which the module's recommended
  # node rules do not open. Without it the control plane cannot reach the
  # metrics API (FailedDiscoveryCheck) and the HPAs show cpu: <unknown>.
  node_security_group_additional_rules = {
    ingress_cluster_metrics_server = {
      description                   = "Control plane to metrics-server"
      protocol                      = "tcp"
      from_port                     = 10251
      to_port                       = 10251
      type                          = "ingress"
      source_cluster_security_group = true
    }
  }

  # Envelope encryption of Kubernetes Secrets (customer-managed KMS key, rotation on).
  create_kms_key                  = true
  enable_kms_key_rotation         = true
  kms_key_deletion_window_in_days = 7
  cluster_encryption_config       = { resources = ["secrets"] }

  cluster_enabled_log_types              = ["api", "audit", "authenticator"]
  cloudwatch_log_group_retention_in_days = 7

  authentication_mode                      = "API"
  enable_cluster_creator_admin_permissions = true # whoever runs terraform apply is cluster admin

  access_entries = merge(
    {
      github_actions = {
        principal_arn     = var.deployer_role_arn
        kubernetes_groups = [var.deployer_group] # bound to the app namespace in modules/platform
        type              = "STANDARD"
      }
    },
    # Extra cluster administrators, e.g. the Terraform execution role from infra/bootstrap,
    # so Terraform can run under that role instead of the IAM user that created the cluster.
    { for i, arn in var.cluster_admin_principal_arns : "admin_${i}" => {
      principal_arn = arn
      policy_associations = {
        admin = {
          policy_arn   = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"
          access_scope = { type = "cluster" }
        }
      }
    } }
  )

  # Add-on versions are pinned (var.addon_versions) so the same code always installs the same
  # versions; tracking the latest build made plans drift whenever AWS published a new one.
  cluster_addons = {
    vpc-cni = {
      addon_version  = var.addon_versions["vpc-cni"]
      before_compute = true
      # Enforce Kubernetes NetworkPolicies (k8s/networkpolicies.yaml).
      configuration_values = jsonencode({ enableNetworkPolicy = "true" })
    }
    kube-proxy             = { addon_version = var.addon_versions["kube-proxy"] }
    coredns                = { addon_version = var.addon_versions["coredns"] }
    eks-pod-identity-agent = { addon_version = var.addon_versions["eks-pod-identity-agent"], before_compute = true }
    metrics-server         = { addon_version = var.addon_versions["metrics-server"] } # feeds the HorizontalPodAutoscalers
    aws-ebs-csi-driver = {
      addon_version            = var.addon_versions["aws-ebs-csi-driver"]
      service_account_role_arn = module.ebs_csi_irsa.iam_role_arn
    }
    aws-efs-csi-driver = {
      addon_version            = var.addon_versions["aws-efs-csi-driver"]
      service_account_role_arn = module.efs_csi_irsa.iam_role_arn
    }
    # CloudWatch Container Insights (enhanced observability) + Fluent Bit logs.
    amazon-cloudwatch-observability = {
      addon_version            = var.addon_versions["amazon-cloudwatch-observability"]
      service_account_role_arn = module.cloudwatch_irsa.iam_role_arn
      # Referencing the pre-created log groups orders this add-on after them
      # (otherwise the agent creates them without retention or KMS). A plain
      # reference instead of a module depends_on, which would defer every data
      # source in this module and force IAM/access-entry replacements.
      tags = { ContainerInsightsLogGroups = tostring(length(var.container_insights_log_groups)) }
    }
  }

  eks_managed_node_groups = {
    general = {
      ami_type       = "AL2023_x86_64_STANDARD"
      instance_types = var.node_instance_types
      capacity_type  = "ON_DEMAND"

      min_size     = var.node_min_size
      desired_size = var.node_desired_size
      max_size     = var.node_max_size

      block_device_mappings = {
        xvda = {
          device_name = "/dev/xvda"
          ebs = {
            volume_size           = var.node_disk_size_gb
            volume_type           = "gp3"
            encrypted             = true
            delete_on_termination = true
          }
        }
      }

      metadata_options = {
        http_endpoint = "enabled"
        http_tokens   = "required" # IMDSv2 only
        # 2 is required by the CloudWatch agent running in a container. App pods
        # cannot reach the metadata service anyway: their egress NetworkPolicies
        # deny 169.254.169.254 (k8s/networkpolicies.yaml).
        http_put_response_hop_limit = 2
      }

      labels = { workload = "general" }

      update_config = { max_unavailable = 1 } # rolling node replacement
    }
  }
}

# ---------------------------------------------------------------- IRSA roles
# One role per controller, trusted only by that controller's service account.

module "ebs_csi_irsa" {
  #checkov:skip=CKV_TF_1:Registry module pinned to an exact version; the registry does not serve commit hashes.
  source  = "terraform-aws-modules/iam/aws//modules/iam-role-for-service-accounts-eks"
  version = "5.60.0"

  role_name             = "${var.cluster_name}-ebs-csi"
  attach_ebs_csi_policy = true
  oidc_providers = {
    main = {
      provider_arn               = module.eks.oidc_provider_arn
      namespace_service_accounts = ["kube-system:ebs-csi-controller-sa"]
    }
  }
}

module "efs_csi_irsa" {
  #checkov:skip=CKV_TF_1:Registry module pinned to an exact version; the registry does not serve commit hashes.
  source  = "terraform-aws-modules/iam/aws//modules/iam-role-for-service-accounts-eks"
  version = "5.60.0"

  role_name             = "${var.cluster_name}-efs-csi"
  attach_efs_csi_policy = true
  oidc_providers = {
    main = {
      provider_arn               = module.eks.oidc_provider_arn
      namespace_service_accounts = ["kube-system:efs-csi-controller-sa"]
    }
  }
}

module "lb_controller_irsa" {
  #checkov:skip=CKV_TF_1:Registry module pinned to an exact version; the registry does not serve commit hashes.
  source  = "terraform-aws-modules/iam/aws//modules/iam-role-for-service-accounts-eks"
  version = "5.60.0"

  role_name                              = "${var.cluster_name}-aws-lb-controller"
  attach_load_balancer_controller_policy = true
  oidc_providers = {
    main = {
      provider_arn               = module.eks.oidc_provider_arn
      namespace_service_accounts = ["kube-system:aws-load-balancer-controller"]
    }
  }
}

module "external_secrets_irsa" {
  #checkov:skip=CKV_TF_1:Registry module pinned to an exact version; the registry does not serve commit hashes.
  source  = "terraform-aws-modules/iam/aws//modules/iam-role-for-service-accounts-eks"
  version = "5.60.0"

  role_name                      = "${var.cluster_name}-external-secrets"
  attach_external_secrets_policy = true
  # Read access to exactly one secret.
  external_secrets_secrets_manager_arns = [var.app_secret_arn]
  external_secrets_ssm_parameter_arns   = []
  external_secrets_kms_key_arns         = [var.app_kms_key_arn] # the secret is encrypted with this key
  oidc_providers = {
    main = {
      provider_arn               = module.eks.oidc_provider_arn
      namespace_service_accounts = ["external-secrets:external-secrets"]
    }
  }
}

module "cloudwatch_irsa" {
  #checkov:skip=CKV_TF_1:Registry module pinned to an exact version; the registry does not serve commit hashes.
  source  = "terraform-aws-modules/iam/aws//modules/iam-role-for-service-accounts-eks"
  version = "5.60.0"

  role_name                              = "${var.cluster_name}-cloudwatch-agent"
  attach_cloudwatch_observability_policy = true
  oidc_providers = {
    main = {
      provider_arn               = module.eks.oidc_provider_arn
      namespace_service_accounts = ["amazon-cloudwatch:cloudwatch-agent"]
    }
  }
}
