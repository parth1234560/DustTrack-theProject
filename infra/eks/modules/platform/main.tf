# In-cluster platform pieces that must exist before the application is deployed.

# ---------------------------------------------------------------- namespace
# Pod Security Admission: "baseline" is enforced (the official Ollama image runs
# as root, which "restricted" forbids); "restricted" violations are reported as
# warnings so they stay visible.
resource "kubernetes_namespace_v1" "app" {
  metadata {
    name = var.app_namespace
    labels = {
      "app.kubernetes.io/part-of"          = "dusttrack"
      "pod-security.kubernetes.io/enforce" = "baseline"
      "pod-security.kubernetes.io/warn"    = "restricted"
      "pod-security.kubernetes.io/audit"   = "restricted"
      # AWS Load Balancer Controller adds a readiness gate to pods behind the ALB:
      # a rolling update waits until the new pod is healthy in the target group.
      "elbv2.k8s.aws/pod-readiness-gate-inject" = "enabled"
    }
  }
}

# ---------------------------------------------------------------- namespace guardrails
# Owned by the platform (Terraform), not by the application manifests: the CI/CD
# role has "edit" in the namespace, which cannot change quotas or limit ranges, so
# a pipeline can never raise its own limits.
#
# LimitRange: defaults for containers that declare no resources (e.g. the busybox
#   load generator of the HPA demo) and a per-container ceiling.
resource "kubernetes_limit_range_v1" "container_defaults" {
  metadata {
    name      = "container-defaults"
    namespace = kubernetes_namespace_v1.app.metadata[0].name
    labels    = { "app.kubernetes.io/part-of" = "dusttrack" }
  }
  spec {
    limit {
      type            = "Container"
      default_request = { cpu = "50m", memory = "64Mi" }
      default         = { cpu = "500m", memory = "256Mi" }
      max             = { cpu = "4", memory = "8Gi" }
    }
  }
}

# ResourceQuota: caps the namespace at the HPA maximums plus rolling-update surge
# and the demo load generator, so a runaway workload cannot starve the nodes
# (2 x m7i-flex.large: ~3.8 vCPU / ~14 GiB allocatable).
resource "kubernetes_resource_quota_v1" "app" {
  metadata {
    name      = "dusttrack-quota"
    namespace = kubernetes_namespace_v1.app.metadata[0].name
    labels    = { "app.kubernetes.io/part-of" = "dusttrack" }
  }
  spec {
    hard = {
      "requests.cpu"           = "4"
      "requests.memory"        = "12Gi"
      "limits.cpu"             = "16"
      "limits.memory"          = "20Gi"
      "pods"                   = "25"
      "persistentvolumeclaims" = "5"
      "requests.storage"       = "60Gi"
      "services.loadbalancers" = "0" # only the ALB Ingress exposes the app
      "services.nodeports"     = "0"
    }
  }
}

# ---------------------------------------------------------------- storage classes
# gp3 (EBS, ReadWriteOnce): SQLite database and the Ollama model volume.
resource "kubernetes_storage_class_v1" "gp3" {
  metadata {
    name = "gp3"
  }
  storage_provisioner    = "ebs.csi.aws.com"
  reclaim_policy         = "Delete" # volumes are removed with the PVCs (demo clean-up)
  volume_binding_mode    = "WaitForFirstConsumer"
  allow_volume_expansion = true
  parameters = {
    type      = "gp3"
    encrypted = "true"
    fsType    = "ext4"
  }
}

# efs-sc (EFS, ReadWriteMany): photos shared by backend (rw) and AI pods (ro).
# One EFS access point per PVC, owned by uid/gid 10001 (the app user).
resource "kubernetes_storage_class_v1" "efs" {
  metadata {
    name = "efs-sc"
  }
  storage_provisioner = "efs.csi.aws.com"
  reclaim_policy      = "Delete"
  parameters = {
    provisioningMode = "efs-ap"
    fileSystemId     = var.efs_file_system_id
    directoryPerms   = "700"
    uid              = "10001"
    gid              = "10001"
    basePath         = "/dusttrack"
  }
}

# ---------------------------------------------------------------- AWS Load Balancer Controller
# Turns k8s/ingress.yaml into an internet-facing Application Load Balancer.
resource "helm_release" "aws_load_balancer_controller" {
  name       = "aws-load-balancer-controller"
  repository = "https://aws.github.io/eks-charts"
  chart      = "aws-load-balancer-controller"
  version    = "3.7.1"
  namespace  = "kube-system"
  wait       = true
  timeout    = 600

  values = [yamlencode({
    clusterName  = var.cluster_name
    region       = var.region
    vpcId        = var.vpc_id
    replicaCount = 2
    serviceAccount = {
      create      = true
      name        = "aws-load-balancer-controller"
      annotations = { "eks.amazonaws.com/role-arn" = var.lb_controller_role_arn }
    }
  })]
}

# ---------------------------------------------------------------- External Secrets Operator
# Syncs AWS Secrets Manager -> Kubernetes Secret (k8s/external-secrets.yaml).
resource "helm_release" "external_secrets" {
  name             = "external-secrets"
  repository       = "https://charts.external-secrets.io"
  chart            = "external-secrets"
  version          = "2.15.0"
  namespace        = "external-secrets"
  create_namespace = true
  wait             = true
  timeout          = 600

  values = [yamlencode({
    installCRDs = true
    serviceAccount = {
      create      = true
      name        = "external-secrets"
      annotations = { "eks.amazonaws.com/role-arn" = var.external_secrets_role_arn }
    }
  })]

  # The load balancer controller's webhook must be ready before other charts create Services.
  depends_on = [helm_release.aws_load_balancer_controller]
}

# ---------------------------------------------------------------- CI/CD permissions
# The GitHub Actions role is mapped (EKS access entry) to var.deployer_group.
# That group may manage objects in the app namespace only - not cluster-wide.
resource "kubernetes_role_binding_v1" "deployers_edit" {
  metadata {
    name      = "deployers-edit"
    namespace = kubernetes_namespace_v1.app.metadata[0].name
  }
  role_ref {
    api_group = "rbac.authorization.k8s.io"
    kind      = "ClusterRole"
    name      = "edit"
  }
  subject {
    kind      = "Group"
    name      = var.deployer_group
    api_group = "rbac.authorization.k8s.io"
  }
}

resource "kubernetes_role_v1" "deployers_external_secrets" {
  metadata {
    name      = "deployers-external-secrets"
    namespace = kubernetes_namespace_v1.app.metadata[0].name
  }
  rule {
    api_groups = ["external-secrets.io"]
    resources  = ["externalsecrets", "secretstores"]
    verbs      = ["get", "list", "watch", "create", "update", "patch", "delete"]
  }
}

resource "kubernetes_role_binding_v1" "deployers_external_secrets" {
  metadata {
    name      = "deployers-external-secrets"
    namespace = kubernetes_namespace_v1.app.metadata[0].name
  }
  role_ref {
    api_group = "rbac.authorization.k8s.io"
    kind      = "Role"
    name      = kubernetes_role_v1.deployers_external_secrets.metadata[0].name
  }
  subject {
    kind      = "Group"
    name      = var.deployer_group
    api_group = "rbac.authorization.k8s.io"
  }
}
