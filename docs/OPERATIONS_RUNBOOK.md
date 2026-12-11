# DustTrack operations runbook (EKS)

Namespace `dusttrack`, cluster `dusttrack-dev`, region `ap-south-1`. Alarms arrive by e-mail from SNS topic `dusttrack-dev-alarms`.
Dashboard: CloudWatch → Dashboards → `dusttrack-dev` (`terraform -chdir=infra/eks output cloudwatch_dashboard_url`).

First step for every incident:

```bash
aws eks update-kubeconfig --name dusttrack-dev --region ap-south-1
kubectl -n dusttrack get deploy,pods,hpa,pdb -o wide
kubectl -n dusttrack get events --sort-by=.lastTimestamp | tail -20
```

## 1. High CPU (alarm `dusttrack-dev-node-cpu-high`, node CPU > 80 %)

1. `kubectl top nodes`; `kubectl -n dusttrack top pods --sort-by=cpu`.
2. Ollama during an assessment is **expected** to use its full 2-CPU limit for about 2 minutes. If that is the cause, no action.
3. If frontend/AI pods are hot: `kubectl -n dusttrack get hpa`. HPA should be adding replicas; if it shows `<unknown>`, metrics-server
   is broken: `kubectl get apiservice v1beta1.metrics.k8s.io` (needs node SG port 10251 from the control plane).
4. If HPA is at max and pods are Pending (`Insufficient cpu`): raise `node_desired_size` (≤ `node_max_size` 3) and `terraform apply`.

## 2. Pod crash (alarm `dusttrack-dev-<workload>-restarts`)

1. `kubectl -n dusttrack get pods` (look for `CrashLoopBackOff`, `RESTARTS`).
2. `kubectl -n dusttrack logs <pod> --previous` and `kubectl -n dusttrack describe pod <pod>` (exit code, OOMKilled, probe failures).
3. OOMKilled → raise the memory limit in the Deployment. Probe failure → check the dependency the probe calls.
4. A single restart after a deliberate test (`evidence.sh crash`) is expected; the alarm clears when the count stops rising.

## 3. Failed deployment

The pipeline rolls back by itself. By hand:

```bash
kubectl -n dusttrack rollout status deployment/<name> --timeout=2m   # stuck?
kubectl -n dusttrack get pods -l app.kubernetes.io/name=<name>        # ImagePullBackOff / CrashLoopBackOff on the new pods
kubectl -n dusttrack rollout undo deployment/<name>                   # back to the previous ReplicaSet
kubectl -n dusttrack rollout history deployment/<name>
```

With `maxUnavailable: 0` the old pods keep serving while the new ones fail, so users are not affected (recorded:
`evidence.sh failed-rollout`). ImagePullBackOff usually means the tag is not in ECR: `aws ecr describe-images --repository-name dusttrack-<svc>`.

## 4. ALB unhealthy targets / 5xx

1. `scripts/eks/evidence.sh targets` (target health per pod IP) or EC2 → Target groups.
2. Unhealthy targets → the pod fails `/healthz`: `kubectl -n dusttrack describe pod <frontend-pod>`.
3. No targets → the Service selector or the readiness gate: `kubectl -n dusttrack get endpoints frontend`;
   `kubectl -n kube-system logs deploy/aws-load-balancer-controller | tail -50`.
4. ALB 5xx but targets healthy → backend errors: dashboard "Application warnings and errors per service"; `kubectl -n dusttrack logs deploy/backend`.
5. 403 from the ALB → WAF blocked the request (rate limit 2000/5 min/IP or a managed rule): check the WAF log group `aws-waf-logs-dusttrack-dev`.

## 5. AI service unavailable (alarm `dusttrack-dev-ollama-not-running`, or inspections stay FAILED)

1. `kubectl -n dusttrack get pods -l app.kubernetes.io/name=ollama`. Pending → not enough memory (Ollama requests 5 Gi).
2. Not Ready → the readiness probe needs the model: `kubectl -n dusttrack logs deploy/ollama -c model-init` (download of 3.2 GB).
3. AI pods up but assessments fail: `kubectl -n dusttrack logs deploy/ai-service | grep -i error`. Timeouts are expected only if
   several photos are assessed at once (one CPU-bound model).
4. Retry a failed inspection from the UI (retry button) once Ollama is Ready.

## 6. Storage issue

| Symptom | Check | Fix |
| --- | --- | --- |
| PVC `Pending` | `kubectl -n dusttrack describe pvc <name>` | EBS/EFS CSI add-on healthy? `kubectl -n kube-system get pods -l app.kubernetes.io/name=aws-ebs-csi-driver` |
| Backend pod stuck `ContainerCreating` after moving nodes | `describe pod` → Multi-Attach error | EBS is single-AZ, RWO: wait for the old pod to stop, or keep the pod in the volume's AZ |
| Uploads fail | backend logs; EFS mount targets in both AZs | EFS SG must allow NFS 2049 from the node SG |
| Model volume full | `kubectl -n dusttrack exec deploy/ollama -- df -h /root/.ollama` | expand the PVC (gp3 allows online expansion) |

## 7. Rollback procedure

* **Application:** `kubectl -n dusttrack rollout undo deployment/<name>` (or `--to-revision=N` after `rollout history`), or run the
  **Rollback** workflow in GitHub Actions (`.github/workflows/rollback.yml`).
* **Infrastructure:** revert the Terraform commit, `terraform plan`, review, `terraform apply`. State is versioned in S3, so a previous
  state version can be inspected (never edited by hand).

## 8. Cost alert (AWS Budget `dusttrack-dev-monthly`)

1. Billing → Cost Explorer, filter by tag `Project=dusttrack`, group by service.
2. Expected running cost ≈ USD 0.48/hour ([AWS_COST_ESTIMATE.md](AWS_COST_ESTIMATE.md)). Unexpected items: extra nodes (HPA/cluster
   size), NAT data (large downloads), CloudWatch log volume.
3. If the demo is over: `scripts/eks/down.sh` (destroys everything and records a leftover check).

## After an incident

Record what happened, the timeline from `kubectl get events` and CloudWatch, and the fix; add a test or alarm if one was missing.
