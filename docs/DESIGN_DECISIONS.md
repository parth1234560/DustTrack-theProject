# Design decisions (platform)

The architecture-level decisions behind the EKS deployment: what was chosen, what else was considered, and the trade-off accepted.
Application-level decisions (AI provider, prompt, storage adapters, inference measurements) are in
[DEVELOPMENT_DECISIONS.md](DEVELOPMENT_DECISIONS.md) (D1-D20). Architecture: [ARCHITECTURE.md](ARCHITECTURE.md).

| # | Decision | Alternatives considered | Why this one | Trade-off accepted |
| --- | --- | --- | --- | --- |
| P1 | **Amazon EKS** for the containers | EC2 + Docker Compose; ECS on Fargate | the brief asks for Kubernetes; self-healing, HPA, rolling updates, NetworkPolicies and portable manifests come built in | control-plane fee (USD 0.10/h) and more concepts than ECS |
| P2 | **Managed node group** (EC2), not Fargate | Fargate profiles; self-managed nodes; Karpenter | DaemonSets (CloudWatch agent, Fluent Bit, CSI drivers) need nodes; Ollama needs 5+ GiB RAM and a persistent model volume; AWS patches the node AMI lifecycle | we size and pay for idle node capacity |
| P3 | **2 × m7i-flex.large**, 2 AZs, max 3 | larger or GPU nodes | the account allows Free Tier instance types only; 8 GiB is the minimum for the model | CPU inference ~2-3 min per photo |
| P4 | **Terraform** with 13 modules, remote S3 state, per-environment files | eksctl; CloudFormation; one flat file | the whole stack (VPC → cluster → controllers → monitoring) in one tool, reviewed with `plan`, destroyable with one command | Terraform must reach the cluster API for Helm/Kubernetes resources |
| P5 | **S3 state with native locking** (`use_lockfile`), versioned, encrypted | DynamoDB lock table | Terraform ≥ 1.10 supports S3 locking; one resource fewer | requires Terraform ≥ 1.10 |
| P6 | **dev deployed, prod defined** (`infra/environments/`) with the same modules | Terraform workspaces; a second deployed cluster | environment parity is proven by `plan` (prod: 160 to add, 3 NAT gateways, 3 AZs) without doubling the bill | prod is planned, not run |
| P7 | **ECR shared by all environments** ("build once, promote") | one set of repositories per environment | the image digest that passed dev is exactly what prod runs; ECR names are account-wide | dev owns the repositories (`create_ecr_repositories`) |
| P8 | **ALB via the AWS Load Balancer Controller**, target type `ip`, pod readiness gate | NodePort + classic ELB; NGINX ingress controller behind an NLB | native WAF/ACM integration; traffic goes straight to pod IPs; the readiness gate made rollouts lossless | the ALB is created by Kubernetes, not Terraform, so `down.sh` must delete the app first |
| P9 | **One public entry point** (frontend), everything else ClusterIP + NetworkPolicies | a public API endpoint | smallest attack surface; the browser talks to one origin | the frontend's Nginx is in the request path for every API call |
| P10 | **EFS for photos, EBS for SQLite and the model** | S3 for photos; one EBS volume | two pods on different nodes need the same photo (RWX → EFS); SQLite and the model need a fast local disk | EBS volumes pin backend and Ollama to one AZ |
| P11 | **Backend and Ollama: 1 replica, `Recreate`** | RDS/DynamoDB + several backends; several Ollama pods | SQLite allows one writer; a 3.2 GB model per replica would not fit the nodes; the code already has storage interfaces for DynamoDB/S3 | not fully highly available: short outages on restart, AZ-bound |
| P12 | **Frontend and AI service: ≥ 2 replicas, HPA, PDB, spread over nodes** | fixed replicas | stateless parts get the reliability and scaling | HPA uses CPU only |
| P13 | **Cognito** for sign-in | app-local users; IAM Identity Center | managed users and groups, standard JWTs verified with JWKS | self-signed certificate (no domain) shows a browser warning |
| P14 | **Secrets Manager + External Secrets Operator** | Kubernetes Secrets in Git (sealed); SSM Parameter Store | secrets never in Git or images; rotation possible in one place; IRSA limits ESO to one secret | one more controller to run |
| P15 | **GitHub Actions + OIDC** | AWS CodePipeline/CodeBuild; Jenkins | code and pipeline in one place; no stored AWS keys; free for this repository | the EKS endpoint must be reachable from GitHub runners (public, IAM-authenticated) |
| P16 | **Rolling update** (`maxSurge 1`, `maxUnavailable 0`) + `rollout undo` | blue/green; canary (Argo Rollouts) | built into Kubernetes, matches the brief; recorded with zero failed requests on the frontend | a bad version briefly serves part of the traffic before the smoke test |
| P17 | **CloudWatch Container Insights** (EKS add-on) | Prometheus + Grafana | managed, no extra servers; alarms and SNS in the same service | per-metric cost; less flexible queries than PromQL |
| P18 | **Single NAT gateway** in dev | one per AZ (prod config) | saves ≈ USD 41/month | if AZ 1a fails, nodes in 1b lose outbound access |
| P19 | **Add-on versions pinned** | `most_recent = true` | the same code installs the same versions; found during the audit when a new CoreDNS build changed the plan | versions must be bumped on purpose |
| P20 | **Scoped Terraform role** (`infra/bootstrap`) | keep the admin user | least privilege for the identity that changes infrastructure | written and validated, not yet applied |
