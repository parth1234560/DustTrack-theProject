# UC07 viva preparation

Short, accurate answers, tied to what DustTrack actually does. "In DustTrack" points to the file or evidence to show.

## EKS and Kubernetes architecture

**1. What does EKS manage, and what do you manage?**
AWS runs the control plane (API server, etcd, scheduler, controller manager) across multiple AZs, patches it and backs up etcd.
I manage the worker nodes (through a managed node group), add-ons, workloads, networking policy and IAM.

**2. Control plane vs worker nodes?**
The control plane stores desired state and makes decisions (scheduling, reconciliation). Worker nodes run the kubelet, kube-proxy and the
container runtime and actually run pods. In DustTrack: 2 × m7i-flex.large nodes in private subnets, one per AZ.

**3. Managed node group vs self-managed nodes vs Fargate?**
Managed node group: AWS creates the Auto Scaling group and launch template, drains nodes on upgrades. Self-managed: you do all of that.
Fargate: no nodes, one micro-VM per pod, but no DaemonSets, no EBS volumes. I need EBS (model, SQLite) and DaemonSets (CloudWatch agent), so managed nodes.

**4. Pod, ReplicaSet, Deployment?**
A pod is one or more containers sharing network and volumes. A ReplicaSet keeps N identical pods running. A Deployment manages
ReplicaSets: each template change creates a new ReplicaSet and the Deployment shifts pods from the old to the new one (rolling update).

**5. What happens when you delete a pod?**
The ReplicaSet controller sees fewer pods than desired and creates a new pod (new name, maybe another node). That is reconciliation.
Recorded: `evidence/11-self-healing/` (15/15 requests OK).

**6. Container restart vs pod replacement?**
If a container's process dies or its liveness probe fails, the kubelet restarts the container in the same pod (restart count +1, same
pod name). If the pod itself is deleted or its node fails, the controller creates a new pod. `evidence.sh crash` vs `self-heal` shows both.

## Services, Ingress and networking

**7. Service types and which you use?**
ClusterIP (internal virtual IP), NodePort, LoadBalancer. All DustTrack Services are ClusterIP; the only public entry is the Ingress.
The manifest validator fails the build if any Service is NodePort or LoadBalancer.

**8. How does traffic reach a pod?**
Browser → WAF → ALB (public subnets) → directly to frontend pod IPs (target type `ip`, possible because the VPC CNI gives pods VPC IPs)
→ Nginx proxies `/api` to the `backend` ClusterIP Service → kube-proxy routes to the backend pod.

**9. What does the AWS Load Balancer Controller do?**
It watches Ingress objects and creates/updates the ALB, listeners, rules, target groups and the WAF association, and registers pod IPs as
targets. It runs with an IRSA role scoped to ELB/EC2 APIs.

**10. What is the pod readiness gate and why do you need it?**
With it, a new pod only counts as Ready once the ALB reports it healthy. Without it, Kubernetes could remove old pods before the ALB
sends traffic to new ones, which causes failed requests during a rollout. Together with `preStop` and a 30 s deregistration delay this gave 0 failed requests.

**11. Public vs private subnets?**
Public subnets route to an internet gateway (ALB, NAT gateway). Private subnets route outbound through the NAT gateway and have no inbound
path from the internet: the nodes live there.

**12. Why a NAT gateway, and why only one?**
Nodes need outbound access (ECR, Docker Hub for Ollama, Cognito, AWS APIs). One NAT saves ≈ USD 41/month; the trade-off is that an
outage in that AZ stops outbound traffic. For production: one per AZ (`single_nat_gateway = false`).

**13. What do your NetworkPolicies enforce?**
Default deny ingress and egress for the namespace, then only: ALB → frontend, frontend → backend, backend → AI service, AI service → Ollama,
DNS to CoreDNS, backend → Cognito (HTTPS), Ollama → internet (model download), and the HPA demo's load generator → frontend.
Nothing else can talk to Ollama (`k8s/networkpolicies.yaml`, 13 policies).

## Scaling, probes and rollouts

**14. How does HPA work?**
Every 15 s it reads pod CPU from metrics-server and computes `desired = ceil(current × currentUtil / target)`, within min/max. Frontend:
60 % target, 2-6 replicas; AI service: 2-4. Scale-down has a 120 s stabilisation window to avoid flapping. Recorded: 2 → 5 → 2.

**15. Why doesn't HPA scale the backend or Ollama?**
Backend uses SQLite on a ReadWriteOnce EBS volume: one writer only. Ollama loads one model per pod from a RWO volume and is CPU-bound;
more replicas would need more nodes (or GPUs). Both are documented limitations with a clear next step (RDS/DynamoDB + S3).

**16. Why do requests matter for HPA?**
HPA utilisation is measured against the CPU **request**. Without requests the HPA cannot compute utilisation.

**17. Startup vs readiness vs liveness probes?**
Startup: holds off the other probes until the app has started (Ollama loading a model). Readiness: if failing, the pod is removed from
Service endpoints but not restarted. Liveness: if failing, the kubelet restarts the container. DustTrack's Ollama readiness requires the model to be present.

**18. How does a rolling update work with maxSurge 1, maxUnavailable 0?**
Kubernetes creates one extra new pod, waits until it is Ready, then removes one old pod, and repeats. Capacity never drops below the desired count.

**19. How do you roll back?**
`kubectl rollout undo deployment/<name>` scales the previous ReplicaSet back up (rolling). The pipeline does this automatically if
rollout status or the smoke test fails. Recorded: `evidence/09-rolling-update/` and `evidence/10-rollback/`.

**20. What happens if you deploy an image tag that does not exist?**
New pods get ImagePullBackOff and never become Ready, so with `maxUnavailable: 0` no old pod is removed: users are unaffected. Then
`rollout undo`. Recorded by `evidence.sh failed-rollout`.

**21. What does a PodDisruptionBudget protect against?**
Voluntary disruptions (node drain, upgrade): `minAvailable: 1` for frontend and AI service means a drain cannot evict the last pod. It
does not protect against crashes; replicas and probes do.

## AWS services, IAM and security

**22. ECR: why immutable tags?**
A tag always means the same image digest, so a rollout or rollback is reproducible and nobody can overwrite a deployed version. CI tags
images `sha-<commit>`; scan on push and lifecycle policies are on.

**23. What is IRSA?**
IAM Roles for Service Accounts: the cluster's OIDC provider lets a pod's service-account token be exchanged for temporary credentials of
one IAM role (STS AssumeRoleWithWebIdentity). Each controller gets only its own permissions; nodes do not need broad IAM rights.

**24. How does GitHub Actions authenticate to AWS?**
GitHub's OIDC token is exchanged for a short-lived role session. The role trust policy only accepts this repository, two branches and the
`eks-dev` environment. No AWS keys are stored in GitHub.

**25. How do users authenticate?**
Amazon Cognito user pool (admin-created users, no self sign-up). The backend calls `InitiateAuth`, returns the ID token, and on every
request verifies the RS256 signature against the pool's JWKS, issuer, audience, `token_use` and expiry. Groups map to roles: inspector
uploads, supervisor reviews (wrong role → 403).

**26. How are secrets delivered?**
Secrets Manager (KMS-encrypted) → External Secrets Operator (IRSA, read-only on that one secret) → Kubernetes Secret → env vars. EKS
encrypts Kubernetes Secrets in etcd with its own KMS key.

**27. Where is data encrypted?**
In transit: TLS 1.2/1.3 at the ALB. At rest: KMS for EKS secrets, Secrets Manager, EFS, CloudWatch logs and CloudTrail; EBS volumes encrypted.

**28. Why is the certificate self-signed?**
There is no domain. ACM can only issue public certificates for domains I control, so Terraform imports a self-signed certificate. Traffic
is encrypted; browsers warn because no public CA vouches for it.

**29. What does WAF block?**
AWS managed rule groups (IP reputation, known bad inputs, common rule set) and a rate limit of 2000 requests per 5 minutes per IP.

## Storage

**30. EFS vs EBS?**
EBS: block storage, one AZ, attached to one node (ReadWriteOnce), fast; used for SQLite and the model. EFS: NFS, multi-AZ, many pods
at once (ReadWriteMany); used for photos that the backend writes and the AI service reads.

## Terraform

**31. Why remote state and locking?**
State maps code to real resources. Remote (S3, encrypted, versioned) so it is shared and recoverable; locking (S3 lock file) so two applies
cannot corrupt it.

**32. How are modules structured?**
13 modules with inputs/outputs (network, ecr, cicd, kms, cognito, secrets, cluster, storage, tls, waf, platform, monitoring, governance).
Outputs flow between modules, for example `network.private_subnet_ids` → `cluster`.

**33. What does `terraform plan` guarantee?**
Only what Terraform intends to change. The apply can still fail (quotas, capacity, eventual consistency), which is why the deployment has verification gates.

## Monitoring

**34. What does Container Insights collect?**
Node, pod and container metrics (CPU, memory, restarts, running pods) through the CloudWatch agent add-on, plus container logs through
Fluent Bit into `/aws/containerinsights/<cluster>/application`.

**35. Which alarms exist?**
8: node CPU > 80 %, node memory > 85 %, failed nodes, container restarts per workload (4), Ollama not running. All notify SNS → e-mail.

## Well-Architected, cost and trade-offs

**36. Biggest cost drivers and how you control them?**
Nodes, EKS control plane, NAT gateway (≈ USD 0.48/hour in total). Controls: Free Tier node type, single NAT, Budget alerts, tags, and destroying the stack after the demo.

**37. Why is AI inference slow?**
3B vision model on 2 vCPUs (1 physical core) without a GPU: ≈ 1,600 prompt tokens and ≈ 5 tokens/s of output, ≈ 2 minutes. A GPU node
would cut it to seconds but is not available on this account. Image downscaling did not help because Ollama uses a fixed image-token budget.

**38. What would you change for production?**
RDS or DynamoDB + S3 instead of SQLite/EFS (then scale the backend), a GPU node group or a managed model endpoint, one NAT per AZ, a real
domain with an ACM certificate, a private API endpoint, image signing with admission control, and separate staging/prod environments.

**39. Why EKS rather than ECS for this?**
The brief asks for Kubernetes. It also gives portable manifests, HPA, PDBs, NetworkPolicies and a large ecosystem (LB controller,
External Secrets). ECS would be simpler for a small team but is AWS-specific.

**40. What did you personally do?**
Everything in the repository: the three services and their tests, Dockerfiles, Kubernetes manifests, Terraform modules, CI/CD, security
controls, monitoring, scripts, the live deployment, and the evidence.
