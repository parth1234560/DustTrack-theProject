# DustTrack presentation guide

How to understand, explain and demo DustTrack, in the order you would present it. Read it top to bottom once; before the
presentation, re-read **§2 (the story)**, **§9 (numbers to remember)** and **§10 (problems we solved)**.
For 59 examiner questions with answers, see [VIVA_QUESTIONS.md](VIVA_QUESTIONS.md).

---

## 1. The project in one minute

> **DustTrack** lets a road inspector photograph a road. An AI vision model running *inside our own Kubernetes cluster* describes the
> dust and debris it sees, a transparent rule turns that into a 0–100 cleaning priority, and a supervisor reviews the result.
> The whole system (network, cluster, security, monitoring, pipeline) is built from code on **Amazon EKS** and was deployed,
> load-tested, broken on purpose and rebuilt from zero with recorded evidence.

The brief (UC07, *Microservice Deployment on Amazon EKS*) asks for five things. Say them, then show each one:

| UC07 task | DustTrack's answer | Show |
| --- | --- | --- |
| 1. Containerise the microservices | 3 services, multi-stage Dockerfiles, non-root | `services/*/Dockerfile` |
| 2. Push images to ECR | `push-images.sh` and the CI `build` job | ECR console / `aws ecr describe-images` |
| 3. Create the EKS cluster with IaC | Terraform, 13 modules, 152 resources | `infra/eks/` |
| 4. Deploy with Deployments, Services, Ingress | `k8s/` with Kustomize, ALB Ingress | `kubectl get all,ingress -n dusttrack` |
| 5. Rolling update and rollback | `maxSurge 1 / maxUnavailable 0`, `rollout undo`, auto-rollback in CI | `docs/evidence/09-rolling-update/` |

## 2. The story (use it as your slide order)

1. **Problem.** Road dust is checked by eye and written down on paper; there is no consistent priority and no record.
2. **Solution.** Photo → AI description → transparent priority score → human review. The AI only *assists*: a photo cannot measure
   PM2.5, so every result is reviewed by a supervisor.
3. **Why microservices.** Each part has one job and scales separately: the web app scales with users, the AI service with photos,
   and the model server is isolated so only one service can reach it.
4. **Why EKS.** The brief asks for Kubernetes; EKS runs the control plane for us, and we get autoscaling, self-healing,
   rolling updates, NetworkPolicies and the AWS integrations (load balancer, IAM, storage).
5. **Everything is code.** One command builds the whole platform, one destroys it. Nothing was clicked together in the console.
6. **Security by default.** No passwords or AWS keys in code; private nodes; firewall in front; pods may only talk to their next hop.
7. **Proof.** Live demo + recorded evidence: zero failed requests during updates, autoscaling 2 → 5 → 2, self-healing, rollback.
8. **Honest limits and next steps.** AI is slow on CPU (no GPU allowed on the account), SQLite allows one backend replica.

## 3. How a request flows (draw this on the board)

```
Browser ──HTTPS──▶ AWS WAF ──▶ Application Load Balancer ──▶ frontend pod (Nginx + React)
                                                                    │  /api/*
                                                                    ▼
                         Amazon Cognito ◀── verify token ── backend pod (FastAPI) ──▶ EFS (photos), EBS (SQLite)
                                                                    │  "assess this photo"
                                                                    ▼
                                                     ai-service pod (FastAPI) ──▶ Ollama pod (Qwen2.5-VL-3B)
```

Say it in words:

1. The user signs in. **Cognito** checks the password and returns a signed token (JWT).
2. The browser uploads a photo over **HTTPS**. **WAF** filters bad traffic, the **ALB** ends TLS and sends the request straight to a
   frontend pod.
3. **Nginx** in the frontend pod forwards `/api/*` to the **backend**. The browser only ever talks to one address.
4. The backend **verifies the token** (signature, issuer, audience, expiry, role), checks that the file is a real image, saves it on
   **EFS** and creates an inspection in **SQLite** with status *PROCESSING*.
5. The backend asks the **AI service** to assess it. The AI service reads the photo from EFS (shared storage) and sends it to
   **Ollama**, which runs the vision model and answers in JSON.
6. The AI service validates the JSON against a schema. The backend computes the **priority score** (a fixed, explainable formula) and
   stores the result. The browser polls until it is *COMPLETED*.
7. The **supervisor** sees all inspections and approves or changes the priority.

**Who may talk to whom** is enforced by Kubernetes NetworkPolicies: internet → frontend → backend → ai-service → Ollama, nothing else.

## 4. The AWS platform (what Terraform builds)

Explain it from the outside in:

| Layer | What we built | Why |
| --- | --- | --- |
| Network | VPC over **2 Availability Zones**; public subnets (ALB, NAT gateway), private subnets (nodes) | nodes are not reachable from the internet; if one AZ fails the other keeps running |
| Compute | EKS 1.36 control plane (AWS-managed) + managed node group **2 × m7i-flex.large** (one per AZ, scales to 3) | AWS patches the control plane; Free Tier node type because the account allows nothing bigger |
| Entry point | ALB with HTTPS (ACM certificate), HTTP → HTTPS redirect, **WAF** (IP reputation, common exploits, bad inputs, rate limit) | one controlled door into the system |
| Identity | **Cognito** user pool with `inspector` and `supervisor` groups | real sign-in, roles come from groups |
| Secrets | **Secrets Manager** + **External Secrets Operator** → Kubernetes Secret | no secrets in Git or in images |
| Encryption | **KMS** customer-managed keys for Kubernetes secrets, Secrets Manager, EFS, logs, CloudTrail, SNS | everything at rest is encrypted with keys we control |
| Storage | **EFS** (photos, shared by backend and AI service), **EBS gp3** (SQLite 5 GiB, model 20 GiB) | EFS can be mounted by many pods; EBS by one |
| Images | **ECR**, 3 repositories, immutable tags, scan on push | a tag always means the same image |
| Observability | **CloudWatch** Container Insights, dashboard, 8 alarms → **SNS** e-mail; **CloudTrail**; **AWS Budget** | we see problems and costs before users do |
| Permissions | IAM: node role, **IRSA** role per controller, **GitHub OIDC** role for CI | each component gets only the permissions it needs, no stored keys |

**IaC details to mention:** Terraform with 13 modules (`network, ecr, cicd, kms, cognito, secrets, cluster, storage, waf, tls,
platform, monitoring, governance`), 24 input variables with validation, remote state in S3 (encrypted, versioned, locked).
`scripts/eks/up.sh` creates everything in about 15 minutes; `scripts/eks/down.sh` destroys everything and checks for leftovers.

## 5. Kubernetes objects (what each one does)

| Object | In DustTrack | One-line explanation |
| --- | --- | --- |
| Deployment | frontend, backend, ai-service, ollama | keeps N copies of a pod running; does rolling updates |
| Service (ClusterIP) | one per Deployment | a stable internal name and IP for a group of pods |
| Ingress | `dusttrack` | tells the AWS Load Balancer Controller to build the ALB |
| HorizontalPodAutoscaler | frontend 2–6, ai-service 2–4, target 60 % CPU | adds pods under load, removes them after |
| Probes | startup, readiness, liveness on every container | readiness = "send me traffic", liveness = "restart me if stuck" |
| PodDisruptionBudget | frontend, ai-service: `minAvailable: 1` | node maintenance can never take the last pod |
| NetworkPolicy | 13 policies, default deny in and out | a firewall between pods |
| PersistentVolumeClaim | db (EBS), uploads (EFS), models (EBS) | asks for storage; the CSI driver creates the disk |
| ResourceQuota + LimitRange | managed by **Terraform** (platform module) | caps the namespace's CPU/memory and sets default limits |
| Pod Security Admission | namespace label: enforce `baseline`, audit `restricted` | rejects privileged pods |

**Update strategies:** frontend and ai-service use `RollingUpdate`; backend and Ollama use `Recreate`, because their EBS volume
(ReadWriteOnce) can be attached to only one pod at a time, so an update of those two has a short gap.

**Zero-downtime updates of the frontend needed four things** (a strong point to explain):
1. `maxSurge 1, maxUnavailable 0`: a new pod starts before an old one stops;
2. the **ALB pod readiness gate**: a new pod counts as ready only after the ALB says it is healthy;
3. a **preStop** pause: the old pod keeps serving while the ALB removes it;
4. a short **deregistration delay** and pods spread over both nodes.

## 6. CI/CD: what happens when you `git push`

Tool: **GitHub Actions**, file [`.github/workflows/pipeline.yml`](../.github/workflows/pipeline.yml). Four jobs:

| # | Job | What it does | If it fails |
| --- | --- | --- | --- |
| 1 | **Test** | unit + integration tests of all 3 services in Docker, frontend build, Kubernetes manifest checks (kubeconform + 103 project rules) | nothing is built |
| 2 | **Security scans** | Trivy (leaked secrets, vulnerable dependencies), Checkov on the rendered Kubernetes manifests | nothing is built |
| 3 | **Build, scan and push** (×3) | builds each image, Trivy blocks any fixable CRITICAL vulnerability, creates an SBOM, pushes `sha-<commit>` to ECR | nothing is deployed |
| 4 | **Rolling deploy to EKS** | renders the manifests with the new tag, `kubectl apply`, waits for the rollouts, smoke-tests `/healthz` and `/api/health` through the ALB | **automatic `kubectl rollout undo`** to the last good version |

Plus `infra.yml` (Terraform fmt, validate, Checkov) on every infra change, and `rollback.yml` (one-click manual rollback).

**How the pipeline logs in to AWS without a password (OIDC):**
GitHub gives every run a signed token saying "this is repo X, branch Y". AWS IAM trusts GitHub's token issuer and lets **only this
repository, its two deployment branches and the `eks-dev` environment** assume the role `dusttrack-dev-github-actions`. The run gets
credentials that expire after about an hour. There is no AWS key stored anywhere in GitHub.

**What the pipeline is allowed to do (least privilege):**
- in AWS: push to the 3 ECR repositories and `eks:DescribeCluster`, nothing else;
- in Kubernetes: the built-in `edit` role, **only in namespace `dusttrack`**. It cannot touch other namespaces, nodes, RBAC or
  its own ResourceQuota. That is why the quota and LimitRange are owned by Terraform (see §10, problem 6).

**One-time GitHub setup** (Settings → Secrets and variables → Actions → **Variables** tab → *Repository variables*):
`AWS_DEPLOY_ROLE_ARN`, `EKS_CLUSTER_NAME`, `ACM_CERTIFICATE_ARN`, `WAF_ACL_ARN`, `EKS_DEPLOY_ENABLED=true`, and an environment named
`eks-dev`. The values come from `terraform -chdir=infra/eks output`. They must be **repository** variables, not environment
variables: the pipeline decides whether to build before it enters the environment.

## 7. Security in five sentences

1. **No long-lived keys:** CI uses GitHub OIDC, pods use IRSA, app secrets live in Secrets Manager.
2. **Identity:** Cognito sign-in; the backend verifies every token and checks the role (inspector vs supervisor → 401/403).
3. **Network:** private nodes, WAF + HTTPS at the edge, default-deny NetworkPolicies so each pod reaches only its next hop.
4. **Workloads:** non-root containers, dropped Linux capabilities, read-only filesystems where possible, Pod Security Admission.
5. **Supply chain:** actions pinned to commit SHAs, Trivy + Checkov in CI, SBOM per image, Dependabot, immutable image tags.

## 8. Live demo script (about 8 minutes)

Run in a terminal with kubeconfig set (`aws eks update-kubeconfig --name dusttrack-dev --region ap-south-1`).

| Step | Command / action | What to say |
| --- | --- | --- |
| 1 | `kubectl get nodes -o wide` | "Two worker nodes, one per Availability Zone, private IPs only." |
| 2 | `kubectl get deploy,pods,svc,hpa,ingress -n dusttrack` | "Four Deployments; only the Ingress is public; the HPA watches CPU." |
| 3 | Open the ALB URL, sign in as inspector, upload a photo | "Cognito sign-in, HTTPS through WAF. The AI runs inside our cluster; on CPU it takes ~2–3 minutes." |
| 4 | While it runs: `kubectl logs deploy/ai-service -n dusttrack --tail=5` | "Structured JSON logs; CloudWatch collects them." |
| 5 | Sign in as supervisor, review the result | "Role-based access: an inspector gets 403 on this page." |
| 6 | `kubectl get pods -n dusttrack -l app.kubernetes.io/name=frontend`, then delete **one** of them: `kubectl delete pod -n dusttrack <frontend-pod-name>`, then `kubectl get pods -n dusttrack -w` | "Self-healing: the Deployment replaces the pod; the site stays up." |
| 7 | `kubectl rollout history deploy/frontend -n dusttrack` then `kubectl rollout undo deploy/frontend -n dusttrack` | "Every rollout is recorded with its cause; undo goes back one version with zero downtime." |
| 8 | GitHub → Actions → latest CI/CD run | "Test → scan → build → deploy, with automatic rollback." |
| 9 | CloudWatch dashboard `dusttrack-dev` | "Nodes, pods, ALB traffic and errors, AI latency; alarms e-mail us." |
| 10 | `scripts/eks/ese-demo.sh` | "A read-only snapshot of the whole platform for the record." |

If the live system misbehaves, switch to the recorded evidence in [docs/evidence/](evidence/README.md): each scenario has a file with
every request's status code.

## 9. Numbers to remember

| | |
| --- | --- |
| Terraform | 13 modules, **152** AWS resources, 24 variables, ~15 min to create |
| Cluster | EKS **1.36**, 2 × m7i-flex.large (2 vCPU / 8 GiB), 2 AZs, 8 add-ons |
| App | 3 microservices + Ollama; model **Qwen2.5-VL-3B** Q4_K_M (3.2 GB) |
| Autoscaling | frontend 2–6, ai-service 2–4 at 60 % CPU; proven **2 → 5 → 2** |
| Rolling update / rollback / self-heal (frontend) | **18/18, 42/42, 17/17** requests OK (redeployment) |
| End-to-end test | **22/22** checks on the live cluster |
| Tests | 103 manifest checks, kubeconform, pytest in Docker, Checkov Terraform 130 passed / 0 failed |
| Monitoring | 8 alarms → SNS e-mail, dashboard, Container Insights, CloudTrail |
| AI time | ~2–3 min per photo on CPU (seconds on a GPU) |
| Cost | ≈ **USD 0.48/hour** (~$11.5/day) while running, $0 after `down.sh` |

## 10. Problems we hit and how we solved them

Examiners love these. Each one shows you understand the system, not only that it works.

| # | Problem | Why it happened | Fix |
| --- | --- | --- | --- |
| 1 | First apply failed with `InvalidParameterCombination` | the account allows only Free Tier instance types | switched nodes to m7i-flex.large; tuned resource requests so everything fits |
| 2 | About 1 request failed per rolling update or rollback (first build) | the ALB still sent traffic to pods that were stopping, and to new pods before it saw them healthy | readiness gate + preStop + short deregistration delay + spread → zero failed requests |
| 3 | Trivy blocked the images (1 CRITICAL, 70 HIGH) | outdated base-image packages; pip left in the runtime image | upgrade packages in the Dockerfile, remove pip from the runtime stage → 0 fixable HIGH/CRITICAL |
| 4 | A frontend pod crash-looped after that fix | Nginx's IPv6 helper tried to reach the internet; our default-deny egress policy blocked it; startup stalled until the liveness probe killed it | removed the unneeded helper; released 1.4.0 |
| 5 | Alarm e-mails were never delivered | the SNS topic used the AWS-managed key, which CloudWatch alarms cannot use | customer-managed KMS key with a policy for CloudWatch; delivery verified |
| 6 | The CI deploy job would have been rejected | the pipeline's Kubernetes role (`edit` in the namespace) may not change ResourceQuota/LimitRange, but they were in the app manifests | moved them into Terraform (adopted with an import, no change to the cluster); a test now fails if a manifest needs more than `edit`; a server-side dry-run as the CI identity accepts every object |
| 7 | Build/deploy jobs were skipped on GitHub | the variables were set on the `eks-dev` environment only; the job's `if:` runs before the environment is loaded | set them as **repository** variables |
| 8 | CI could not sign in to AWS (`AssumeRoleWithWebIdentity` denied) | GitHub now sends the owner and repository **ids** in the OIDC subject; the role only trusted the name form | found the real subject in CloudTrail, changed the trust (Terraform, 1 change) to the id-pinned form; re-run deployed green |

## 11. Honest limits (say them before you are asked)

- **AI is slow (~2–3 min/photo)**: CPU-only nodes; a GPU node would take seconds but is not allowed on this account.
- **Backend and Ollama are single replicas**: SQLite allows one writer; the code already has the adapter interfaces for DynamoDB/RDS + S3.
- **Self-signed certificate**: there is no domain name, so the browser shows a warning.
- **One environment** (`dev`); production would add staging/prod, a private API endpoint and image signing.
- **The model gives a visual assessment only**, never a PM2.5 or air-quality measurement.

## 12. Glossary

| Term | Meaning |
| --- | --- |
| **AZ** | Availability Zone: a separate data centre in a region; we use two. |
| **Control plane** | The Kubernetes "brain" (API server, etcd, scheduler). EKS runs it for us. |
| **Node group** | The EC2 instances that run our pods. |
| **Pod** | One or more containers scheduled together; the smallest thing Kubernetes runs. |
| **CSI driver** | Plugin that creates real disks (EBS) or file systems (EFS) for a PVC. |
| **IRSA** | IAM Roles for Service Accounts: a pod gets AWS permissions without keys. |
| **OIDC** | A standard for signed identity tokens; lets GitHub Actions log in to AWS without stored keys. |
| **Kustomize** | Combines Kubernetes YAML files and sets image names/tags without templates. |
| **Helm** | Package manager for Kubernetes; Terraform uses it to install the controllers. |
| **SBOM** | Software Bill of Materials: the list of every package inside an image. |
| **Trivy / Checkov** | Scanners: Trivy for vulnerabilities and secrets, Checkov for insecure configuration. |
| **NAT gateway** | Lets private nodes make outbound connections without being reachable from outside. |
| **WAF** | Web Application Firewall in front of the load balancer. |
| **Terraform state** | Terraform's record of what it created; stored in S3 with a lock so two runs cannot clash. |
