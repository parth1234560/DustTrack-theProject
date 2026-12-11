# Monitoring runbook

How to see what DustTrack is doing and prove that it heals itself. Incident procedures (what to *do* when something breaks) are in
[OPERATIONS_RUNBOOK.md](OPERATIONS_RUNBOOK.md). Latest recorded check:
[evidence/07-monitoring/2026-12-12-final-audit-monitoring.txt](evidence/07-monitoring/2026-12-12-final-audit-monitoring.txt).

Prerequisite: `aws eks update-kubeconfig --name dusttrack-dev --region ap-south-1`.

## 1. What is collected, and by what

There is **one** collection path, the EKS add-on **Amazon CloudWatch Observability** (installed by Terraform):

| Agent (DaemonSet in `amazon-cloudwatch`) | Collects | Goes to |
| --- | --- | --- |
| `cloudwatch-agent` (1 per node) | Container Insights metrics: node, pod, container and service CPU/memory/network, restarts, running pods | CloudWatch metrics, namespace `ContainerInsights` |
| `fluent-bit` (1 per node) | container stdout/stderr (the apps write structured JSON logs), node and data-plane logs | log groups `/aws/containerinsights/dusttrack-dev/{application,dataplane,host,performance}` (7 days, KMS) |

Plus, without agents: EKS control-plane logs (`api`, `audit`, `authenticator` → `/aws/eks/dusttrack-dev/cluster`), ALB metrics
(`AWS/ApplicationELB`), WAF logs, VPC flow logs, CloudTrail. `metrics-server` (EKS add-on) gives the live CPU numbers that
`kubectl top` and the HPA use; it does not store history. No other log shipper runs in the cluster (checked: no fluentd/otel/promtail).

## 2. Pod logs

```bash
kubectl -n dusttrack get pods -o wide                       # which pod runs where, restarts
kubectl -n dusttrack logs deploy/backend --tail=50           # one replica of a Deployment
kubectl -n dusttrack logs -l app.kubernetes.io/name=ai-service --tail=20 --prefix   # all AI pods
kubectl -n dusttrack logs <pod> --previous                   # the container that crashed before the restart
```

The same logs in CloudWatch (kept 7 days, searchable after the pod is gone): **CloudWatch → Logs Insights**, log group
`/aws/containerinsights/dusttrack-dev/application`:

```
fields @timestamp, kubernetes.pod_name, log
| filter kubernetes.namespace_name = "dusttrack"
| sort @timestamp desc
| limit 50
```

AI latency per inspection (the dashboard widget uses the same query):

```
fields @timestamp, log
| filter kubernetes.container_name = "ai-service"
| parse log /"duration_ms": (?<ms>[0-9.]+)/
| stats avg(ms)/1000 as avg_s, max(ms)/1000 as max_s, count(*) as n by bin(1h)
```

## 3. HPA

```bash
kubectl -n dusttrack get hpa                  # TARGETS = current CPU % / target 60 %, REPLICAS
kubectl -n dusttrack describe hpa frontend    # events: "New size: 3; reason: cpu resource utilization above target"
kubectl top pods -n dusttrack                 # the CPU numbers the HPA sees (metrics-server)
```

Scale-out needs CPU above 60 % of the pods' **requests** and adds up to 2 pods per 30 s; scale-in waits for a 120 s stabilisation window and then removes 1 pod per minute (`k8s/hpa.yaml`, short on purpose so it is visible in a demo). Generate load and
watch: `scripts/eks/evidence.sh hpa` (recorded run: 2 → 5 in about 1 minute, back to 2 in about 4 minutes,
[evidence](evidence/08-hpa/2026-12-11-redeploy-hpa-scaling.txt)). Dashboard widget: *Running pods per workload (HPA scaling)*.

## 4. Nodes

```bash
kubectl get nodes -o wide                       # Ready, version, private IP
kubectl top nodes                               # CPU / memory now
kubectl describe node <name> | sed -n '/Conditions/,/Addresses/p'   # MemoryPressure, DiskPressure, PIDPressure, Ready
kubectl describe node <name> | sed -n '/Allocated resources/,/Events/p'   # requests vs allocatable
aws eks describe-nodegroup --cluster-name dusttrack-dev --nodegroup-name $(aws eks list-nodegroups --cluster-name dusttrack-dev --query 'nodegroups[0]' --output text) --query 'nodegroup.[status,health]'
```

Dashboard widgets: *Node CPU / memory utilization*, *Nodes (running / failed)*.

## 5. CloudWatch metrics and the dashboard

* **Dashboard:** CloudWatch → Dashboards → `dusttrack-dev` (URL: `terraform -chdir=infra/eks output -raw cloudwatch_dashboard_url`).
  Widgets: node CPU/memory, nodes running/failed, pod CPU per workload, running pods per workload, container restarts, ALB requests and
  4xx/5xx, ALB target response time and healthy targets, AI latency (Logs Insights), application warnings/errors (Logs Insights).
* **CLI example** (node CPU, last hour):

```bash
aws cloudwatch get-metric-statistics --namespace ContainerInsights --metric-name node_cpu_utilization \
  --dimensions Name=ClusterName,Value=dusttrack-dev --statistics Average --period 300 \
  --start-time $(date -u -d '-1 hour' +%FT%TZ) --end-time $(date -u +%FT%TZ)
```

## 6. Alarms and notifications

| Alarm | Metric | Fires when |
| --- | --- | --- |
| `dusttrack-dev-node-cpu-high` | `node_cpu_utilization` (avg) | > 80 % for 2 × 5 min |
| `dusttrack-dev-node-memory-high` | `node_memory_utilization` (avg) | > 85 % for 2 × 5 min |
| `dusttrack-dev-failed-nodes` | `cluster_failed_node_count` (max) | > 0 for 2 × 1 min |
| `dusttrack-dev-{frontend,backend,ai-service,ollama}-restarts` | `pod_number_of_container_restarts` (max) | > 0 in 1 min |
| `dusttrack-dev-ollama-not-running` | `service_number_of_running_pods` (min) | < 1 for 3 × 1 min |

All 8 send to SNS topic `dusttrack-dev-alarms` (KMS-encrypted) → e-mail subscription (confirmed). Missing data is treated as OK.

**Verify the notification chain without breaking anything:**

```bash
aws cloudwatch set-alarm-state --alarm-name dusttrack-dev-frontend-restarts \
  --state-value ALARM --state-reason "Notification test"
aws cloudwatch describe-alarm-history --alarm-name dusttrack-dev-frontend-restarts --history-item-type Action --max-items 2
# expect "Successfully executed action arn:aws:sns:...:dusttrack-dev-alarms"; the e-mail arrives within a minute.
# The alarm returns to OK at its next evaluation.
```

SNS delivery counts: CloudWatch → Metrics → `AWS/SNS` → `NumberOfNotificationsDelivered` / `NumberOfNotificationsFailed` for the topic
(recorded test: 2 delivered, 0 failed).

## 7. Identify a failed deployment

```bash
kubectl -n dusttrack rollout status deploy/frontend --timeout=2m   # "Waiting for deployment ... rollout to finish" = stuck
kubectl -n dusttrack get rs -l app.kubernetes.io/name=frontend      # new ReplicaSet with 0 ready next to the old one
kubectl -n dusttrack get pods | grep -vE 'Running|Completed'        # ImagePullBackOff / CrashLoopBackOff / Pending
kubectl -n dusttrack describe pod <pod> | sed -n '/Events/,$p'      # the reason (image not found, probe failed, OOMKilled, quota)
kubectl -n dusttrack get events --field-selector type=Warning --sort-by=.lastTimestamp | tail
kubectl -n dusttrack rollout history deploy/frontend                # CHANGE-CAUSE of each revision
```

In CI the *Wait for rollouts* step fails after 10 minutes, the job runs `kubectl rollout undo`, the run is marked failed, and its
summary says *Deployment FAILED - rolled back*. Recorded example (missing image tag → stalled rollout, old pods keep serving → undo):
[evidence/10-rollback](evidence/10-rollback/2026-12-11-redeploy-failed-deploy-rollback.txt).

## 8. Verify self-healing

| Test | Command | Expected | Recorded |
| --- | --- | --- | --- |
| Pod deleted | `kubectl -n dusttrack delete pod <one frontend pod>` then `kubectl -n dusttrack get pods -w` | ReplicaSet creates a replacement within seconds; the site keeps answering (the other replica + readiness gate) | 17/17 requests OK ([evidence](evidence/11-self-healing/2026-12-11-redeploy-self-healing.txt)) |
| Process crash | `kubectl -n dusttrack exec <ai pod> -- kill 1` | container restarts in place (`RESTARTS` 0 → 1), `*-restarts` alarm fires and e-mails | ([evidence](evidence/11-self-healing/2026-12-11-redeploy-crash-restart.txt)) |
| Stuck process | liveness probe fails 3 times | kubelet restarts the container | observed during the 1.3.0 incident (liveness killed a stalled Nginx start) |
| Not ready | readiness probe fails | pod removed from the Service and the ALB target group, not restarted | probes evidence ([04-kubernetes](evidence/04-kubernetes/2026-12-11-redeploy-probes.txt)) |
| Node lost | (not run: would need a node termination) | node group replaces the instance; pods are rescheduled | NOT VERIFIED |

Probes per workload (live spec):

| Workload | Startup | Readiness | Liveness |
| --- | --- | --- | --- |
| frontend | - | `GET /healthz` | `GET /healthz` |
| backend | `GET /api/health` | `GET /api/health` | `GET /api/health` |
| ai-service | `GET /health` | `GET /ready` (Ollama reachable and model present) | `GET /health` |
| ollama | `GET /api/version` | `ollama show <model>` (model loaded) | `GET /api/version` |

## 9. Single-replica components: what "self-healing" means for them

**backend** (SQLite on a ReadWriteOnce EBS volume) and **ollama** (model on a ReadWriteOnce EBS volume) run **one replica** with the
`Recreate` strategy. They *are* restarted and rescheduled automatically, but while that happens:

* backend: the API is unavailable until the new pod is ready (pod start + readiness; estimated under a minute, not measured); the frontend still serves the UI.
* ollama: new AI assessments fail until the model is loaded again (minutes); they are marked FAILED and can be retried. The
  `ollama-not-running` alarm fires after 3 minutes.

Zero-downtime results in the evidence apply to the **frontend** (and the AI service's HTTP layer), not to these two. Removing the
limitation needs a shared database (RDS/DynamoDB) and model storage that several pods can read.
