# ESE demo guide (5–7 minutes)

A timed script for the UC07 live demonstration. Each step names a command, what to say and the recorded evidence to open if the live
step fails. Every command is read-only or reversible; none creates AWS resources. Longer background: [PRESENTATION_GUIDE.md](PRESENTATION_GUIDE.md).
Questions: [VIVA_QUESTIONS.md](VIVA_QUESTIONS.md).

## Before the examiner arrives (10 minutes earlier)

```bash
aws sts get-caller-identity                       # right account (862994312911)
aws eks update-kubeconfig --name dusttrack-dev --region ap-south-1
kubectl get nodes                                  # 2 x Ready
kubectl -n dusttrack get pods                      # all Running, READY n/n
scripts/eks/ese-demo.sh                            # read-only snapshot, saved under docs/evidence/14-live-redeployment/
```

* Open browser tabs: the app (ALB URL from `terraform -chdir=infra/eks output`), CloudWatch dashboard `dusttrack-dev`,
  GitHub → Actions, `docs/architecture.png`, `docs/evidence/README.md`.
* Have the demo user passwords ready (from your password manager, not from the repository).
* Ollama takes 2–3 minutes per photo on CPU: **start one assessment before step 1** so a result is ready by step 6.

## The script

| # | Time | Show | Command / action | Say | Fallback evidence |
| --- | --- | --- | --- | --- | --- |
| 1 | 0:00 | Problem | Slide / README first paragraph | "Site inspectors photograph dust-control measures; a vision model grades them; supervisors review. UC07 asks: can we run such microservices on EKS with self-healing, scaling and safe releases?" | – |
| 2 | 0:30 | Architecture | `docs/architecture.png` | "One public entry: WAF → ALB in public subnets. Everything else is private: 2 nodes in 2 AZs, 4 workloads, ClusterIP Services, NetworkPolicies. Terraform builds the AWS side, GitHub Actions deploys the app." | [ARCHITECTURE.md](ARCHITECTURE.md) |
| 3 | 1:15 | Cluster and nodes | `kubectl get nodes -L topology.kubernetes.io/zone -o wide` | "Managed control plane; two m7i-flex.large workers, one per AZ, private IPs only." | `14-live-redeployment/*-ese-snapshot.txt` |
| 4 | 1:40 | Images in ECR | `aws ecr describe-images --repository-name dusttrack-frontend --region ap-south-1 --query 'imageDetails[].imageTags' --output text` | "Private ECR, immutable tags, scanned on push; nodes pull through IAM, no registry password." | `06-security/*-ecr-scan-on-push.txt` |
| 5 | 2:00 | Workloads | `kubectl -n dusttrack get deploy,svc,ingress,hpa,pdb` | "Four Deployments. All Services are ClusterIP; the quota forbids LoadBalancer and NodePort Services. The Ingress is the only way in." | snapshot file |
| 6 | 2:30 | The app | Sign in as inspector, open the finished assessment; sign in as supervisor, review it | "Cognito sign-in, HTTPS. The AI runs inside the cluster, not on an external API. An inspector gets 403 on the supervisor page." | `14-live-redeployment/2026-12-11-e2e-cognito-upload-ai.txt`, `docs/screenshots/` |
| 7 | 3:15 | Scaling | `kubectl -n dusttrack get hpa` | "HPA on CPU: frontend 2–6, AI service 2–4. In the recorded test the frontend went from 2 to 5 pods within 45 s of load and back to 2 after the load stopped." | `08-hpa/2026-12-11-redeploy-hpa-scaling.txt` |
| 8 | 3:40 | Self-healing | `kubectl -n dusttrack get pods -l app.kubernetes.io/name=frontend` → `kubectl -n dusttrack delete pod <one-frontend-pod>` → `kubectl -n dusttrack get pods -l app.kubernetes.io/name=frontend -w` (Ctrl-C when 2/2 Ready) | "The ReplicaSet sees 1 of 2 and creates a replacement; the second pod kept serving." | `11-self-healing/2026-12-11-redeploy-self-healing.txt` |
| 9 | 4:15 | Rolling update | `kubectl -n dusttrack rollout restart deploy/frontend` → `kubectl -n dusttrack rollout status deploy/frontend` | "maxSurge 1, maxUnavailable 0, readiness gate on the ALB: a new pod must be healthy before an old one goes. The recorded run had 0 failed requests." | `09-rolling-update/2026-12-11-redeploy-rolling-update-rollback.txt` |
| 10 | 4:50 | Rollback | `kubectl -n dusttrack rollout history deploy/frontend` → `kubectl -n dusttrack rollout undo deploy/frontend` | "Every revision is kept. In the pipeline a failed smoke test runs this undo automatically. Here I deployed a bad tag on purpose: old pods kept serving." | `10-rollback/2026-12-11-redeploy-failed-deploy-rollback.txt` |
| 11 | 5:20 | Monitoring | CloudWatch → Dashboards → `dusttrack-dev`; Alarms | "Container Insights: node and pod metrics, logs. Eight alarms e-mail through SNS; I tested delivery with set-alarm-state." | `07-monitoring/2026-12-12-final-audit-monitoring.txt` |
| 12 | 5:45 | Terraform | `terraform -chdir=infra/eks plan` (needs `scripts/eks/common.sh` init; or show the file) | "13 modules, remote state in S3. Plan says no changes: what runs is what is in Git. `infra/environments/prod` is the same code with prod values; I planned it but did not apply it." | `03-terraform/2026-12-12-environment-plans.txt` |
| 13 | 6:10 | GitHub Actions | Actions → CI/CD pipeline → latest run | "Test, Terraform checks, security scans (Trivy, Checkov, gitleaks), build, push, deploy with smoke test and automatic rollback. CI signs in through OIDC: no AWS keys in GitHub." | [evidence/05-cicd](evidence/05-cicd/README.md) |
| 14 | 6:30 | Trade-offs | Speak | "Security: private nodes, default-deny NetworkPolicies, KMS, WAF. Cost: about USD 0.48/hour, single NAT, Free Tier nodes; destroyed with one command after the exam. Limits: backend and Ollama have one replica each (SQLite and a 3 GB model on EBS), so they are not zero-downtime." | [COST_ESTIMATE.md](COST_ESTIMATE.md), [SECURITY.md](SECURITY.md) |

Step 12: the plan needs the Terraform backend initialised (`terraform -chdir=infra/eks init -backend-config=../environments/dev/backend.hcl`)
and takes about a minute. If time is short, open the evidence file instead.

## What not to do live

* Do not run `up.sh`, `down.sh` or `terraform apply`.
* Do not delete the backend or Ollama pod: each has one replica, so the app would stop for a while (Ollama reloads a 3 GB model).
* Do not run `evidence.sh hpa`: it creates load for several minutes. Show the recorded file.
* Do not show `.env`, `terraform.tfvars`, Secrets Manager values or `kubectl get secret -o yaml`.

## If something breaks

| Symptom | Quick check | Then |
| --- | --- | --- |
| `kubectl` says Unauthorized | `aws sts get-caller-identity` | re-run `update-kubeconfig` with the right profile |
| Site does not load | `kubectl -n dusttrack get ingress` and target health in [MONITORING_RUNBOOK.md](MONITORING_RUNBOOK.md) | continue with the evidence files |
| A pod is not Ready | `kubectl -n dusttrack describe pod <name>` (Events at the bottom) | explain the probe that failed; this is the self-healing story |
| Assessment still running | `kubectl -n dusttrack logs deploy/ai-service --tail=5` | show the earlier finished inspection |
