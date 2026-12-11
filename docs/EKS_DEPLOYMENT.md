# Deploying DustTrack to Amazon EKS

> **Status:** live since 2026-12-11 (redeployed from zero, app `1.4.0`, Cognito sign-in, 22/22 end-to-end checks, recorded demos in [docs/evidence/](evidence/README.md)); see [LIVE_DEPLOYMENT_REPORT.md](LIVE_DEPLOYMENT_REPORT.md). A full rebuild takes about 45 minutes: §3 (Terraform), §4 (images + deploy) or the CI/CD pipeline (§5). Rubric mapping, cost and demo script: [UC07_SUBMISSION.md](UC07_SUBMISSION.md).

## 1. What gets built

| Layer | Tool | Where |
| --- | --- | --- |
| AWS infrastructure: VPC, EKS + node group, ECR, IAM/IRSA, KMS, EFS, Secrets Manager, ACM certificate, CloudWatch | **Terraform** (remote state in S3) | [infra/eks](../infra/eks/) |
| Cluster add-ons: VPC CNI (network policy), CoreDNS, kube-proxy, EBS/EFS CSI, metrics-server, CloudWatch observability, Pod Identity agent | Terraform (EKS managed add-ons) | `modules/cluster` |
| AWS Load Balancer Controller, External Secrets Operator | Terraform → Helm charts | `modules/platform` |
| Application: 4 Deployments, Services, PVCs, HPA, Ingress, NetworkPolicies, ExternalSecret | **kubectl** + Kustomize | [k8s/](../k8s/) |
| Build, scan, push, rolling deploy, rollback | **GitHub Actions** (OIDC) | [.github/workflows](../.github/workflows/) |

| Deployment | Image | Replicas | Service | Storage |
| --- | --- | --- | --- | --- |
| `frontend` | ECR `dusttrack-frontend` | HPA 2–6 | `frontend:80` (ALB Ingress, HTTPS) | none |
| `backend` | ECR `dusttrack-backend` | 1 (SQLite) | `backend:8000` | `dusttrack-db` (EBS gp3) + `dusttrack-uploads` (EFS) |
| `ai-service` | ECR `dusttrack-ai` | HPA 2–4 | `ai-service:8001` | `dusttrack-uploads` (read-only) |
| `ollama` | `ollama/ollama:0.40.21` | 1 | **`ollama-inference:11434`** (ClusterIP) | `ollama-models` (EBS gp3, 20 Gi) |

## 2. Prerequisites

* AWS CLI v2 configured for the target account, Terraform ≥ 1.10, kubectl, Docker; Git Bash or Linux/macOS shell for `scripts/eks/*.sh`.
* The IAM identity running Terraform needs permissions to create the resources above (administrator access in a sandbox account). It becomes cluster admin (`enable_cluster_creator_admin_permissions`).
* `infra/eks/terraform.tfvars` (copy from `terraform.tfvars.example`): **set `cluster_endpoint_public_access_cidrs` to your IP /32** and `alarm_email`.

### Node sizing

Default: managed node group of **2 × m7i-flex.large** (2 vCPU, 8 GiB; Free Tier eligible, because the AWS account only allows Free Tier instance types — the first apply with m6i.xlarge failed with `InvalidParameterCombination`) in two AZs, scaling to 3. Requests: Ollama 0.5 vCPU / 5 GiB (limit 2 vCPU / 7 GiB), app pods about 0.65 vCPU / 0.8 GiB, add-ons about 0.4 vCPU per node, so one node holds Ollama and the other the rest. With 1 physical core, CPU inference is slow: about **2 minutes per photo** (measured, see DEVELOPMENT_DECISIONS D20; the AI service timeout is 240 s). Larger or GPU instances are not available on a Free Tier account. More vCPUs shorten CPU inference roughly linearly; a GPU node (`g4dn.xlarge` + NVIDIA device plugin) would cut it to seconds (not configured).

## 3. Create the platform (Terraform)

```bash
cp infra/eks/terraform.tfvars.example infra/eks/terraform.tfvars   # personal values: IP, e-mail, demo passwords (git-ignored)
scripts/eks/up.sh        # terraform init + plan + apply (~20 min), then aws eks update-kubeconfig
TF_ENV=prod scripts/eks/up.sh   # same code, prod values and state (only plan it; applying creates a second cluster)
```

Environment values live in `infra/environments/<env>/terraform.tfvars`, and the state key in `infra/environments/<env>/backend.hcl`
(`TF_ENV`, default `dev`). The state bucket and a least-privilege Terraform role are defined in [`infra/bootstrap`](../infra/bootstrap/README.md).

Equivalent by hand:

```bash
cd infra/eks
terraform init -reconfigure -backend-config=../environments/dev/backend.hcl   # key dusttrack-eks/terraform.tfstate
terraform plan -var-file=../environments/dev/terraform.tfvars -out eks.tfplan  # review (or simply: scripts/eks/up.sh)
terraform apply eks.tfplan
aws eks update-kubeconfig --name dusttrack-dev --region ap-south-1
```

Confirm the SNS e-mail subscription that arrives at `alarm_email`.

## 4. Deploy the application

The ECR repositories are empty after a rebuild, so push the images first (or let the pipeline do it, §5):

```bash
IMAGE_TAG=1.2.0 scripts/eks/push-images.sh   # build + push frontend, backend, ai
IMAGE_TAG=1.2.0 scripts/eks/deploy.sh
```

It renders `k8s/` with the account, region, ACM certificate and image tag (`scripts/eks/render.sh`), applies it, waits for the secret from Secrets Manager and for every rollout (Ollama downloads the model on first start), and prints the HTTPS URL of the ALB. The certificate is self-signed (no domain), so accept the browser warning.

### Sign-in (Amazon Cognito)

On EKS the backend runs with `AUTH_MODE=cognito`. Terraform (`modules/cognito`) creates the user pool `dusttrack-dev` (no self sign-up, 14-character password policy, optional TOTP MFA), a public app client for the backend, the groups `inspector` and `supervisor`, and the users `inspector1` and `supervisor1` with generated permanent passwords.

1. The login form posts to `POST /api/auth/login`; the backend calls Cognito `InitiateAuth` (`USER_PASSWORD_AUTH`).
2. Cognito returns a signed ID token (RS256, 8 h), which the backend hands to the browser.
3. On every request the backend verifies the token against the pool's public keys (JWKS, cached): signature, issuer, audience (app client), `token_use=id`, expiry. The role is the Cognito group.

The pool and client ids reach the backend through the same Secrets Manager secret (no extra CI variables). A NetworkPolicy lets only the backend (and Ollama) make HTTPS calls to public addresses, which Cognito needs. Docker Compose keeps the local adapter (`AUTH_MODE=local`).

Demo passwords (for whoever runs the demo):

```bash
aws secretsmanager get-secret-value --secret-id dusttrack/dev/app --region ap-south-1 \
  --query SecretString --output text | python -c "import json,sys; d=json.load(sys.stdin); print('inspector1 :', d['DEMO_INSPECTOR_PASSWORD']); print('supervisor1:', d['DEMO_SUPERVISOR_PASSWORD'])"
```

More users: create them in the Cognito console or with `aws cognito-idp admin-create-user` and add them to the `inspector` or `supervisor` group.

### Enable the CI/CD pipeline

In GitHub → Settings → Secrets and variables → Actions → **Variables** → **Repository variables** (no secrets needed). They must be repository variables: the build and deploy jobs check `vars.AWS_DEPLOY_ROLE_ARN` / `vars.EKS_DEPLOY_ENABLED` in their `if:` before the `eks-dev` environment is loaded, so variables stored only on the environment make both jobs skip.

| Variable | Value |
| --- | --- |
| `AWS_DEPLOY_ROLE_ARN` | `terraform -chdir=infra/eks output -raw github_actions_role_arn` |
| `ACM_CERTIFICATE_ARN` | `terraform -chdir=infra/eks output -raw acm_certificate_arn` |
| `WAF_ACL_ARN` | `terraform -chdir=infra/eks output -raw waf_web_acl_arn` |
| `EKS_CLUSTER_NAME` | `dusttrack-dev` |
| `EKS_DEPLOY_ENABLED` | `true` (set to `false` after `down.sh`) |

Create the environment `eks-dev` (Settings → Environments); add a required reviewer if deployments should wait for approval. Every push to `dusttrack-eks-deployment` or `main` then runs test → scan → build/push `sha-<commit>` → rolling deploy → smoke test, and rolls back automatically on failure.

What the pipeline may do in the cluster: its IAM role is mapped by an EKS access entry to the group `dusttrack-deployers`, which has the built-in `edit` ClusterRole bound **in namespace `dusttrack` only** (plus a Role for the External Secrets objects). It cannot change nodes, other namespaces, RBAC, or the namespace's ResourceQuota and LimitRange; those are created by Terraform (`modules/platform`). `tests/k8s/validate_manifests.py` fails if a manifest contains a kind the CI role cannot apply. Check it live with `kubectl apply --dry-run=server --as=ci --as-group=dusttrack-deployers -f rendered.yaml`.

## 5. Ollama initialisation on EKS

The Ollama pod has an **initContainer `model-init`** (same official image, same PVC) that runs `ensure-model.sh init`, the exact script Docker Compose uses:

1. start Ollama on `127.0.0.1` inside the init container;
2. wait for the API;
3. if `qwen2.5vl:3b-q4_K_M` is already on the PVC → skip the download;
4. otherwise pull it (≈ 3.2 GB, up to 5 attempts with backoff);
5. verify it, stop the server, exit 0.

Only then does the main `ollama` container start. Its **readiness probe** runs `ollama show $OLLAMA_MODEL`, so the `ollama-inference` Service gets an endpoint only when the model is present. The AI pods' readiness (`GET /ready`) in turn requires Ollama + model, so the backend's calls never reach an AI pod that cannot infer; if that happens anyway, the inspection is stored as `FAILED` (`OLLAMA_UNAVAILABLE`, retryable), never with a fake result.

```bash
kubectl -n dusttrack logs deploy/ollama -c model-init -f     # first start: download progress
kubectl -n dusttrack get pods -w                             # ollama: Init:0/1 -> Running -> Ready
```

Pod restarts and rescheduling reuse the PVC: the init container logs `already present in persistent storage; no download` and finishes in seconds. Because the EBS volume is zonal, a rescheduled pod stays in the volume's AZ.

To change the model: edit `OLLAMA_MODEL` in `k8s/configmap.yaml`, `scripts/eks/deploy.sh`, then `kubectl -n dusttrack rollout restart deploy/ollama deploy/ai-service`. The old model stays on the PVC until removed (`kubectl exec deploy/ollama -- ollama rm <old>`).

## 6. Storage

| PVC | Class | Mode | Size | Used by |
| --- | --- | --- | --- | --- |
| `ollama-models` | gp3 (EBS) | RWO | 20 Gi | ollama (+ init container) |
| `dusttrack-db` | gp3 (EBS) | RWO | 5 Gi | backend (SQLite) |
| `dusttrack-uploads` | efs-sc (EFS) | RWX | elastic | backend (rw), ai-service (ro) |

The StorageClasses are created by Terraform (`infra/eks/modules/platform`) with `reclaimPolicy: Delete`, so deleting the app removes its volumes (clean-up after the demo). For a long-lived environment switch to `Retain` and snapshot the database volume (AWS Backup).

## 7. Internal networking and security

* All Services are **ClusterIP**. Only the frontend is published, through the HTTPS ALB Ingress (`k8s/ingress.yaml`). Ollama is never exposed through a LoadBalancer, NodePort or Ingress.
* `networkpolicies.yaml`: default-deny ingress; frontend ← anywhere on 8080; backend ← frontend; ai-service ← backend; **ollama ← ai-service only** (backend and frontend cannot call Ollama). Enforced by the VPC CNI (`enableNetworkPolicy`, set by Terraform).
* The AI service reaches Ollama by Service DNS `http://ollama-inference:11434` from the ConfigMap. The same `dusttrack-ai` image runs locally with `http://ollama:11434`; only configuration differs.
* No AWS credentials are needed by any pod: Ollama is self-hosted inference. `automountServiceAccountToken: false` everywhere.
* App pods run as non-root (10001 / 101) with dropped capabilities, `allowPrivilegeEscalation: false` and a read-only root filesystem (backend, AI). The official Ollama image runs as root inside the container; it has no capabilities, no privilege escalation and only the model PVC.
* Secrets come from `dusttrack-secrets`, synced from AWS Secrets Manager by the External Secrets Operator; the ConfigMap holds only non-sensitive values.

## 8. Demonstrations (UC07)

```bash
scripts/eks/demo.sh status
scripts/eks/demo.sh rollout frontend sha-abc1234     # rolling update with kubectl set image
scripts/eks/demo.sh rollback frontend                # kubectl rollout undo
scripts/eks/demo.sh hpa-load 4 ; scripts/eks/demo.sh hpa-stop
scripts/eks/demo.sh self-heal backend                # delete a pod -> replaced
scripts/eks/demo.sh crash ai-service                 # kill PID 1 -> restart -> CloudWatch alarm
scripts/eks/demo.sh secrets                          # synced key names (no values)
```

Checks after a deploy:

```bash
kubectl -n dusttrack get deploy,po,svc,pvc,hpa,ingress,networkpolicy
kubectl -n dusttrack exec deploy/ollama -- ollama list                          # model present
kubectl -n dusttrack exec deploy/ai-service -- python -c \
  "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8001/ready').read().decode())"
# NetworkPolicy: the backend must NOT reach Ollama directly (expect a timeout)
kubectl -n dusttrack exec deploy/backend -- python -c \
  "import urllib.request;urllib.request.urlopen('http://ollama-inference:11434/api/version',timeout=5)"
```

## 9. Scaling and operations

* **Inference is the bottleneck.** One Ollama pod processes one request at a time (`OLLAMA_NUM_PARALLEL=1`); CPU inference takes about 2 minutes per photo on the Free Tier nodes (measured, DEVELOPMENT_DECISIONS D20). Inspections are asynchronous, so users are not blocked, but throughput is roughly one photo per inference time.
* **Scale Ollama vertically first** (more vCPUs on the inference node, raise the CPU limit) or move to a GPU node.
* **Scaling Ollama horizontally**: each replica needs the model on its own storage. Convert the Deployment to a StatefulSet with `volumeClaimTemplates` (one gp3 PVC per replica, each initialised by the same init container), or put the models on EFS (slower model load). Raise `OLLAMA_NUM_PARALLEL` only with matching memory.
* **AI service and frontend** are stateless and have HPAs (`k8s/hpa.yaml`); the AI HPA adds availability, not inference capacity.
* **Backend** stays at 1 replica while it uses SQLite (RWO EBS, `Recreate`). Moving to DynamoDB/RDS and S3 removes this limit.
* **Timeouts**: keep `AI_SERVICE_TIMEOUT_SECONDS (300) > OLLAMA_TOTAL_DEADLINE_SECONDS (280) > OLLAMA_TIMEOUT_SECONDS (240)` when tuning.
* **Upgrades**: bump the Ollama tag in `kustomization.yaml` and `docker-compose.yml` together (the validator checks they match). `Recreate` strategy means a short inference outage during an Ollama rollout; inspections submitted meanwhile become `FAILED` and can be retried.
* **Observability**: all services log JSON to stdout (provider, model, category, durations; never images or secrets). Container Insights (Terraform add-on) ships logs and metrics to CloudWatch; dashboard and alarms in `infra/eks/modules/monitoring`.

## 10. Tear down (same day)

```bash
scripts/eks/down.sh
```

Deletes the app first (so the controllers remove the ALB, EBS volumes and EFS access points), waits for the load balancer to disappear, runs `terraform destroy` (this also deletes the ECR repositories and their images), and writes a check of leftover resources to `docs/evidence/13-cleanup/cleanup-<time>.txt`. Set `EKS_DEPLOY_ENABLED=false` in GitHub afterwards.

## 11. Validation performed

* **Offline, on every push (GitHub Actions):** unit tests of all three services, `terraform validate`, Checkov on Terraform and on the rendered manifests, kubeconform (strict), `tests/k8s/validate_manifests.py` (103 checks), Trivy, actionlint.
* **Live on EKS (2026-12-11):** Cognito sign-in for both roles, a photo assessed end to end by Ollama, rolling update / rollback / self-healing with **zero failed requests**, crash restart, HPA 2 → 5 → 2, CloudWatch alarms in `OK`, clean-up check after `terraform destroy`. Output in [docs/evidence/](evidence/).
* **CI/CD:** test, security and Terraform-check jobs pass on GitHub (2026-12-11). A server-side dry-run of the full deployment as the CI identity (`dusttrack-deployers`) accepted every object. The pipeline's build and deploy jobs run once the repository variables are set; see [evidence/05-cicd](evidence/05-cicd/README.md).

