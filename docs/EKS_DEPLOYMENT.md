# Deploying DustTrack to Amazon EKS

> **Status: prepared, not deployed.** The manifests in `k8s/` are rendered and validated offline (strict Kubernetes 1.32 schema check plus 74 cross-reference checks; see §10). Nothing has been applied to a cluster, no image has been pushed to ECR, and no AWS resource was created. Every command below is for future execution and uses placeholders.

## 1. What runs in the cluster

Namespace `dusttrack`, four Deployments:

| Deployment | Image | Replicas | Service (ClusterIP) | Storage |
| --- | --- | --- | --- | --- |
| `frontend` | `<ECR>/dusttrack-frontend` | 2 | `frontend:80 → 8080` | none |
| `backend` | `<ECR>/dusttrack-backend` | 1 (SQLite) | `backend:8000` | PVC `dusttrack-db` (EBS, RWO); PVC `dusttrack-uploads` (EFS, RWX) |
| `ai-service` | `<ECR>/dusttrack-ai` | 2 | `ai-service:8001` | PVC `dusttrack-uploads` read-only |
| `ollama` (inference) | `ollama/ollama:0.40.21` (official) | 1 | **`ollama-inference:11434`** | PVC `ollama-models` (EBS gp3, RWO, 20 Gi) |

Only three images are built and pushed (frontend, backend, AI). Ollama uses the official image; mirroring it to ECR is optional (§3.4).

```
internet ─▶ ALB (optional ingress.example.yaml) ─▶ frontend ─▶ backend ─▶ ai-service ─▶ ollama-inference ─▶ Qwen2.5-VL (PVC)
```

## 2. Prerequisites

| Item | Requirement |
| --- | --- |
| EKS | Kubernetes 1.30 or newer (manifests validated against 1.32) |
| Add-ons | **Amazon EBS CSI driver** (gp3 PVCs), **Amazon EFS CSI driver** + an EFS file system with mount targets in the node subnets (RWX uploads), **Amazon VPC CNI with network policy enabled** (`enableNetworkPolicy: "true"`) or Calico, AWS Load Balancer Controller (only if you publish the frontend) |
| StorageClasses | `gp3` and `efs-sc` (see `k8s/storageclasses.example.yaml`; set `fileSystemId`) |
| Egress | nodes running Ollama need HTTPS to `registry.ollama.ai` (and its CDN) for the first model pull, e.g. via a NAT gateway |
| Tools | AWS CLI v2, kubectl ≥ 1.30 (built-in kustomize), Docker with buildx |
| IAM | ECR push permissions for whoever builds; node role with `AmazonEC2ContainerRegistryReadOnly` |

### Worker-node sizing (CPU inference)

Qwen2.5-VL-3B-Instruct Q4_K_M is 3.2 GB on disk (3.8 B parameters including the vision encoder). In memory it needs the weights plus vision-encoder activations and an 8 k-token KV cache.

| Workload | Requests | Limits |
| --- | --- | --- |
| ollama | 2 vCPU, 6 Gi | 4 vCPU, 8 Gi |
| ollama init container (pull only) | 0.25 vCPU, 512 Mi | 1 vCPU, 1 Gi |
| backend | 0.25 vCPU, 256 Mi | 1 vCPU, 512 Mi |
| ai-service ×2 | 0.1 vCPU, 128 Mi each | 0.5 vCPU, 512 Mi each |
| frontend ×2 | 0.05 vCPU, 64 Mi each | 0.5 vCPU, 128 Mi each |
| **Total requests** | **≈ 2.65 vCPU, ≈ 6.8 Gi** | |

Recommended node groups:

* **Inference**: 1 × `m6i.2xlarge` / `m7i.2xlarge` (8 vCPU, 32 GiB) or the compute-optimised `c7i.2xlarge` (8 vCPU, 16 GiB). Label it `dusttrack.io/workload=inference` and uncomment the `nodeSelector` in `ollama-deployment.yaml`. More vCPUs shorten each inference roughly linearly; raise the CPU limit to match.
* **Applications**: 2 × `t3.medium` or `m6i.large` for frontend/backend/AI (spread across AZs).
* **Smallest single-node trial**: 1 × `m6i.xlarge` (4 vCPU, 16 GiB) fits everything, with slower inference.
* **GPU (optional, not configured)**: `g4dn.xlarge` / `g5.xlarge` with the NVIDIA device plugin and `nvidia.com/gpu: 1` on the Ollama container cuts inference to a few seconds. The official image already contains the CUDA runtime.

Root volume: at least 50 GiB on the inference node (the Ollama image is several GB).

## 3. Build and push the three application images (future execution)

```bash
export AWS_ACCOUNT_ID=<AWS_ACCOUNT_ID>
export AWS_REGION=<AWS_REGION>                 # e.g. ap-south-1
export TAG=1.0.0                               # or the git SHA
export ECR=${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com
```

### 3.1 Create the repositories (once)

```bash
for repo in dusttrack-frontend dusttrack-backend dusttrack-ai; do
  aws ecr create-repository --repository-name "$repo" --region "$AWS_REGION" \
    --image-scanning-configuration scanOnPush=true --image-tag-mutability IMMUTABLE
done
```

### 3.2 Build (EKS nodes are linux/amd64 unless you choose Graviton)

```bash
docker build --platform linux/amd64 -t dusttrack-frontend:$TAG services/frontend
docker build --platform linux/amd64 -t dusttrack-backend:$TAG  services/backend
docker build --platform linux/amd64 -t dusttrack-ai:$TAG       services/ai-service
```

Each Dockerfile runs its test suite in a `test` stage (`docker build --target test ...`); `sh scripts/run-tests.sh` runs all of them before you push. None of the images contains model weights or an Ollama binary.

### 3.3 Log in, tag, push

```bash
aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "$ECR"
for svc in frontend backend ai; do
  docker tag dusttrack-$svc:$TAG $ECR/dusttrack-$svc:$TAG
  docker push $ECR/dusttrack-$svc:$TAG
done
```

### 3.4 Ollama image reference

`k8s/kustomization.yaml` pins `ollama/ollama:0.40.21` from Docker Hub. To avoid Docker Hub rate limits or to keep all pulls inside AWS, mirror it:

```bash
aws ecr create-repository --repository-name ollama --region "$AWS_REGION"
docker pull ollama/ollama:0.40.21
docker tag  ollama/ollama:0.40.21 $ECR/ollama:0.40.21
docker push $ECR/ollama:0.40.21
# then in k8s/kustomization.yaml:  - name: ollama/ollama  newName: <ECR>/ollama  newTag: "0.40.21"
```

(An ECR pull-through cache rule for Docker Hub is an alternative.)

### 3.5 Point the manifests at your images

```bash
cd k8s
kubectl kustomize . >/dev/null   # sanity check
# edit the "images:" block by hand, or use the standalone kustomize binary
# (kubectl has the renderer built in, but not the "edit" subcommand):
kustomize edit set image \
  dusttrack-frontend=$ECR/dusttrack-frontend:$TAG \
  dusttrack-backend=$ECR/dusttrack-backend:$TAG \
  dusttrack-ai=$ECR/dusttrack-ai:$TAG
```

## 4. Deploy (future execution)

```bash
# 0. Storage classes (once per cluster; set fileSystemId first)
kubectl apply -f k8s/storageclasses.example.yaml

# 1. Namespace + secret (never commit real values)
kubectl apply -f k8s/namespace.yaml
kubectl -n dusttrack create secret generic dusttrack-secrets \
  --from-literal=AUTH_SECRET="$(openssl rand -base64 48)" \
  --from-literal=INTERNAL_API_TOKEN="$(openssl rand -base64 32)" \
  --from-literal=DEMO_INSPECTOR_PASSWORD='<choose>' \
  --from-literal=DEMO_SUPERVISOR_PASSWORD='<choose>'

# 2. Everything else (ConfigMap, PVCs, 4 Deployments, Services, NetworkPolicies)
kubectl apply -k k8s/

# 3. Optional: publish the frontend through an ALB
kubectl apply -f k8s/ingress.example.yaml
```

For production, sync `dusttrack-secrets` from AWS Secrets Manager with the External Secrets Operator instead of `create secret`.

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

To change the model: edit `OLLAMA_MODEL` in `k8s/configmap.yaml`, `kubectl apply -k k8s/`, then `kubectl -n dusttrack rollout restart deploy/ollama deploy/ai-service`. The old model stays on the PVC until removed (`kubectl exec deploy/ollama -- ollama rm <old>`).

## 6. Storage

| PVC | Class | Mode | Size | Used by |
| --- | --- | --- | --- | --- |
| `ollama-models` | gp3 (EBS) | RWO | 20 Gi | ollama (+ init container) |
| `dusttrack-db` | gp3 (EBS) | RWO | 5 Gi | backend (SQLite) |
| `dusttrack-uploads` | efs-sc (EFS) | RWX | elastic | backend (rw), ai-service (ro) |

`reclaimPolicy: Retain` in the example StorageClasses keeps data if a PVC is deleted by mistake. Snapshot EBS volumes (AWS Backup / VolumeSnapshots) for the database.

## 7. Internal networking and security

* All Services are **ClusterIP**. Only the frontend can be published (ALB ingress example). Ollama is never exposed through a LoadBalancer, NodePort or Ingress.
* `networkpolicies.yaml`: default-deny ingress; frontend ← anywhere on 8080; backend ← frontend; ai-service ← backend; **ollama ← ai-service only** (backend and frontend cannot call Ollama). Requires a NetworkPolicy engine (§2).
* The AI service reaches Ollama by Service DNS `http://ollama-inference:11434` from the ConfigMap. The same `dusttrack-ai` image runs locally with `http://ollama:11434`; only configuration differs.
* No AWS credentials are needed by any pod: Ollama is self-hosted inference. `automountServiceAccountToken: false` everywhere.
* App pods run as non-root (10001 / 101) with dropped capabilities, `allowPrivilegeEscalation: false` and a read-only root filesystem (backend, AI). The official Ollama image runs as root inside the container; it has no capabilities, no privilege escalation and only the model PVC.
* Secrets come from `dusttrack-secrets`; the ConfigMap holds only non-sensitive values.

## 8. Verify a deployment (future execution)

```bash
kubectl -n dusttrack get deploy,po,svc,pvc,networkpolicy
kubectl -n dusttrack rollout status deploy/ollama --timeout=60m
kubectl -n dusttrack rollout status deploy/ai-service deploy/backend deploy/frontend
kubectl -n dusttrack get svc ollama-inference -o jsonpath='{.spec.type}'         # ClusterIP
kubectl -n dusttrack exec deploy/ollama -- ollama list                          # model present
kubectl -n dusttrack exec deploy/ai-service -- python -c \
  "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8001/ready').read().decode())"
# NetworkPolicy check: the backend must NOT reach Ollama directly (expect a timeout)
kubectl -n dusttrack exec deploy/backend -- python -c \
  "import urllib.request;urllib.request.urlopen('http://ollama-inference:11434/api/version',timeout=5)"
# End to end through the frontend
kubectl -n dusttrack port-forward svc/frontend 8080:80 &
DUSTTRACK_URL=http://localhost:8080 DEMO_INSPECTOR_PASSWORD=... DEMO_SUPERVISOR_PASSWORD=... \
  python tests/e2e/smoke_test.py
```

## 9. Scaling and operations

* **Inference is the bottleneck.** One Ollama pod processes one request at a time (`OLLAMA_NUM_PARALLEL=1`); CPU inference takes tens of seconds per photo. Inspections are asynchronous, so users are not blocked, but throughput is roughly one photo per inference time.
* **Scale Ollama vertically first** (more vCPUs on the inference node, raise the CPU limit) or move to a GPU node.
* **Scaling Ollama horizontally**: each replica needs the model on its own storage. Convert the Deployment to a StatefulSet with `volumeClaimTemplates` (one gp3 PVC per replica, each initialised by the same init container), or put the models on EFS (slower model load). Raise `OLLAMA_NUM_PARALLEL` only with matching memory.
* **AI service** is stateless; an HPA on CPU is possible but does not add inference capacity.
* **Backend** stays at 1 replica while it uses SQLite (RWO EBS, `Recreate`). Moving to DynamoDB/RDS and S3 removes this limit (planned Phase 2 adapters).
* **Timeouts**: keep `AI_SERVICE_TIMEOUT_SECONDS (300) > OLLAMA_TOTAL_DEADLINE_SECONDS (280) > OLLAMA_TIMEOUT_SECONDS (240)` when tuning.
* **Upgrades**: bump the Ollama tag in `kustomization.yaml` and `docker-compose.yml` together (the validator checks they match). `Recreate` strategy means a short inference outage during an Ollama rollout; inspections submitted meanwhile become `FAILED` and can be retried.
* **Observability**: all services log JSON to stdout (provider, model, category, durations; never images or secrets). Ship with CloudWatch Container Insights or Fluent Bit.

## 10. Validation performed (offline only)

```bash
sh scripts/run-tests.sh      # step 6/6
```

* `kubectl kustomize k8s` renders 19 objects (no cluster contact).
* `kubeconform -strict -kubernetes-version 1.32.0`: all rendered objects plus the three example files valid.
* `tests/k8s/validate_manifests.py`: selectors, Service target ports, PVC/ConfigMap/Secret references, resource requests ≤ limits, probes, Ollama init container + shared PVC, readiness requiring the model, ClusterIP-only exposure, NetworkPolicy restricting Ollama to AI pods, ECR image placeholders, the same Ollama tag and model as Compose.

**Not verified:** behaviour on a real EKS cluster (scheduling, EBS/EFS provisioning, NetworkPolicy enforcement, ALB, model download from inside a VPC, inference speed on EC2).
