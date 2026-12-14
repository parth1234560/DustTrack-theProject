# Observability for the cluster and the app:
#   * Container Insights log groups, created up front with a 7-day retention
#   * SNS topic (encrypted) + optional e-mail subscription for alarms
#   * CloudWatch alarms: node CPU/memory, failed nodes, container restarts per
#     workload, Ollama not running, pod deleted by a person
#   * one CloudWatch dashboard: nodes, pods, restarts, alarms, ALB traffic/errors/
#     latency, AI inference latency and application errors (Logs Insights)
# Metrics come from the amazon-cloudwatch-observability EKS add-on.

locals {
  ci_namespace = "ContainerInsights"
  workloads    = ["frontend", "backend", "ai-service", "ollama"]
  alb_name     = "${var.cluster_name}-alb" # alb.ingress.kubernetes.io/load-balancer-name in k8s/ingress.yaml
}

resource "aws_cloudwatch_log_group" "container_insights" {
  for_each = toset(["application", "dataplane", "host", "performance"])
  #checkov:skip=CKV_AWS_338:7-day retention is deliberate for a short-lived demo cluster (cost).
  name              = "/aws/containerinsights/${var.cluster_name}/${each.key}"
  retention_in_days = 7
  kms_key_id        = var.kms_key_arn
}

resource "aws_sns_topic" "alarms" {
  name = "${var.name}-alarms"
  # Customer-managed key whose policy lets CloudWatch alarms publish (modules/kms);
  # the AWS-managed alias/aws/sns key does not, and alarm notifications then fail.
  kms_master_key_id = var.kms_key_arn
}

resource "aws_sns_topic_subscription" "email" {
  count     = var.alarm_email == "" ? 0 : 1
  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

# ---------------------------------------------------------------- alarms
resource "aws_cloudwatch_metric_alarm" "node_cpu_high" {
  alarm_name          = "${var.name}-node-cpu-high"
  alarm_description   = "Average node CPU above 80% for 10 minutes"
  namespace           = local.ci_namespace
  metric_name         = "node_cpu_utilization"
  dimensions          = { ClusterName = var.cluster_name }
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 2
  threshold           = 80
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}

resource "aws_cloudwatch_metric_alarm" "node_memory_high" {
  alarm_name          = "${var.name}-node-memory-high"
  alarm_description   = "Average node memory above 85% for 10 minutes"
  namespace           = local.ci_namespace
  metric_name         = "node_memory_utilization"
  dimensions          = { ClusterName = var.cluster_name }
  statistic           = "Average"
  period              = 300
  evaluation_periods  = 2
  threshold           = 85
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}

resource "aws_cloudwatch_metric_alarm" "failed_nodes" {
  alarm_name          = "${var.name}-failed-nodes"
  alarm_description   = "At least one worker node is failing"
  namespace           = local.ci_namespace
  metric_name         = "cluster_failed_node_count"
  dimensions          = { ClusterName = var.cluster_name }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 2
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}

# Fires when a container of a workload restarts (crash, OOM kill, failed liveness
# probe) - this is the alarm shown in the failure-simulation demo.
resource "aws_cloudwatch_metric_alarm" "container_restarts" {
  for_each = toset(local.workloads)

  alarm_name          = "${var.name}-${each.key}-restarts"
  alarm_description   = "Containers of ${each.key} restarted (crash, OOM or failed liveness probe)"
  namespace           = local.ci_namespace
  metric_name         = "pod_number_of_container_restarts"
  dimensions          = { ClusterName = var.cluster_name, Namespace = var.app_namespace, PodName = each.key }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}

resource "aws_cloudwatch_metric_alarm" "ollama_down" {
  alarm_name          = "${var.name}-ollama-not-running"
  alarm_description   = "No running Ollama pod: AI assessments will fail"
  namespace           = local.ci_namespace
  metric_name         = "service_number_of_running_pods"
  dimensions          = { ClusterName = var.cluster_name, Namespace = var.app_namespace, Service = "ollama-inference" }
  statistic           = "Minimum"
  period              = 60
  evaluation_periods  = 3
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}

# Fires when a person (or CI) deletes a pod. The restart alarm cannot see this: the replacement is a
# new pod with 0 restarts. Source: the EKS audit log. Deletions by Kubernetes itself (rolling updates,
# autoscaling, jobs) come from "system:" users and are ignored.
resource "aws_cloudwatch_log_metric_filter" "pod_deleted" {
  name           = "${var.name}-pod-deleted"
  log_group_name = var.control_plane_log_group
  pattern        = "{ ($.verb = \"delete\") && ($.objectRef.resource = \"pods\") && ($.objectRef.namespace = \"${var.app_namespace}\") && ($.user.username != \"system:*\") && ($.responseStatus.code = 200) }"

  metric_transformation {
    name      = "${var.name}-pod-deleted"
    namespace = "DustTrack"
    value     = "1"
  }
}

resource "aws_cloudwatch_metric_alarm" "pod_deleted" {
  alarm_name          = "${var.name}-pod-deleted"
  alarm_description   = "Someone deleted a pod in namespace ${var.app_namespace}. Kubernetes replaces it automatically."
  namespace           = aws_cloudwatch_log_metric_filter.pod_deleted.metric_transformation[0].namespace
  metric_name         = aws_cloudwatch_log_metric_filter.pod_deleted.metric_transformation[0].name
  statistic           = "Sum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}

# ---------------------------------------------------------------- dashboard
locals {
  cluster_dim = ["ClusterName", var.cluster_name]
  pod_metric = { for w in local.workloads : w => [
    local.ci_namespace, "pod_cpu_utilization", "ClusterName", var.cluster_name,
    "Namespace", var.app_namespace, "PodName", w,
  ] }
}

resource "aws_cloudwatch_dashboard" "this" {
  dashboard_name = var.name

  dashboard_body = jsonencode({
    widgets = [
      {
        type = "metric", x = 0, y = 0, width = 12, height = 6
        properties = {
          title = "Node CPU / memory utilization (%)", region = var.region, view = "timeSeries", stat = "Average", period = 60
          metrics = [
            concat([local.ci_namespace, "node_cpu_utilization"], local.cluster_dim),
            concat([local.ci_namespace, "node_memory_utilization"], local.cluster_dim),
          ]
        }
      },
      {
        type = "metric", x = 12, y = 0, width = 12, height = 6
        properties = {
          title = "Nodes (running / failed)", region = var.region, view = "timeSeries", stat = "Maximum", period = 60
          metrics = [
            concat([local.ci_namespace, "cluster_node_count"], local.cluster_dim),
            concat([local.ci_namespace, "cluster_failed_node_count"], local.cluster_dim),
          ]
        }
      },
      {
        type = "metric", x = 0, y = 6, width = 12, height = 6
        properties = {
          title   = "Pod CPU utilization per workload (%)", region = var.region, view = "timeSeries", stat = "Average", period = 60
          metrics = [for w in local.workloads : local.pod_metric[w]]
        }
      },
      {
        type = "metric", x = 12, y = 6, width = 12, height = 6
        properties = {
          title = "Running pods per workload (HPA scaling)", region = var.region, view = "timeSeries", stat = "Average", period = 60
          metrics = [for w in local.workloads : [
            local.ci_namespace, "pod_number_of_running_containers", "ClusterName", var.cluster_name,
            "Namespace", var.app_namespace, "PodName", w,
          ]]
        }
      },
      {
        type = "metric", x = 0, y = 12, width = 12, height = 6
        properties = {
          title = "Container restarts per workload", region = var.region, view = "timeSeries", stat = "Maximum", period = 60
          metrics = [for w in local.workloads : [
            local.ci_namespace, "pod_number_of_container_restarts", "ClusterName", var.cluster_name,
            "Namespace", var.app_namespace, "PodName", w,
          ]]
        }
      },
      {
        type = "alarm", x = 12, y = 12, width = 12, height = 6
        properties = {
          title = "Alarms"
          alarms = concat(
            [aws_cloudwatch_metric_alarm.node_cpu_high.arn, aws_cloudwatch_metric_alarm.node_memory_high.arn,
              aws_cloudwatch_metric_alarm.failed_nodes.arn, aws_cloudwatch_metric_alarm.ollama_down.arn,
            aws_cloudwatch_metric_alarm.pod_deleted.arn],
            [for a in aws_cloudwatch_metric_alarm.container_restarts : a.arn],
          )
        }
      },
      # The ALB is created by the Load Balancer Controller (not Terraform), so its ARN suffix
      # is unknown here; SEARCH finds it by the fixed name set in k8s/ingress.yaml.
      {
        type = "metric", x = 0, y = 18, width = 12, height = 6
        properties = {
          title = "ALB requests and errors (per minute)", region = var.region, view = "timeSeries", period = 60
          metrics = [
            [{ id = "req", label = "Requests", expression = "SEARCH('{AWS/ApplicationELB,LoadBalancer} MetricName=\"RequestCount\" ${local.alb_name}', 'Sum', 60)" }],
            [{ id = "t4", label = "Target 4xx", expression = "SEARCH('{AWS/ApplicationELB,LoadBalancer} MetricName=\"HTTPCode_Target_4XX_Count\" ${local.alb_name}', 'Sum', 60)" }],
            [{ id = "t5", label = "Target 5xx", expression = "SEARCH('{AWS/ApplicationELB,LoadBalancer} MetricName=\"HTTPCode_Target_5XX_Count\" ${local.alb_name}', 'Sum', 60)" }],
            [{ id = "e5", label = "ALB 5xx", expression = "SEARCH('{AWS/ApplicationELB,LoadBalancer} MetricName=\"HTTPCode_ELB_5XX_Count\" ${local.alb_name}', 'Sum', 60)" }],
          ]
        }
      },
      {
        type = "metric", x = 12, y = 18, width = 12, height = 6
        properties = {
          title = "ALB target response time (s) and healthy targets", region = var.region, view = "timeSeries", period = 60
          metrics = [
            [{ id = "p95", label = "Response time p95", expression = "SEARCH('{AWS/ApplicationELB,LoadBalancer} MetricName=\"TargetResponseTime\" ${local.alb_name}', 'p95', 60)" }],
            [{ id = "hh", label = "Healthy targets", expression = "SEARCH('{AWS/ApplicationELB,LoadBalancer,TargetGroup} MetricName=\"HealthyHostCount\" ${local.alb_name}', 'Minimum', 60)" }],
          ]
        }
      },
      # Application-level signals from the structured JSON logs (Container Insights "application" log group).
      {
        type = "log", x = 0, y = 24, width = 12, height = 6
        properties = {
          title = "AI inference latency (ms, from ai-service logs)", region = var.region, view = "timeSeries"
          query = join(" | ", [
            "SOURCE '${aws_cloudwatch_log_group.container_insights["application"].name}'",
            "filter kubernetes.namespace_name = '${var.app_namespace}' and kubernetes.container_name = 'ai-service' and log like /\"duration_ms\"/",
            "parse log /\"duration_ms\": (?<ms>[0-9.]+)/",
            "stats avg(ms) as avg_ms, max(ms) as max_ms by bin(5m)",
          ])
        }
      },
      {
        type = "log", x = 12, y = 24, width = 12, height = 6
        properties = {
          title = "Application warnings and errors per service", region = var.region, view = "timeSeries"
          query = join(" | ", [
            "SOURCE '${aws_cloudwatch_log_group.container_insights["application"].name}'",
            "filter kubernetes.namespace_name = '${var.app_namespace}' and log like /\"level\": \"(WARNING|ERROR|CRITICAL)\"/",
            "stats count(*) as events by kubernetes.container_name, bin(5m)",
          ])
        }
      },
    ]
  })
}
