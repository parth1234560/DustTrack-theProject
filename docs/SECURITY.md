# Security and DevSecOps

What protects DustTrack, how each control was verified, and what is still open. Status words:
**VERIFIED** (tested or inspected on the live system or in CI), **PARTIALLY VERIFIED**, **NOT VERIFIED**, **MISSING**.
Checked on 2026-12-11/12 (UTC) against account 862994312911, cluster `dusttrack-dev`.

## 1. Summary

| Control (rubric criterion 5) | Implementation | Status | Evidence |
| --- | --- | --- | --- |
| No hard-coded AWS keys | GitHub OIDC for CI, IRSA for pods; full git-history scan (gitleaks + pattern scan, 93-95 commits, all branches): **0 credentials** | VERIFIED | [git-history-secret-scan](evidence/06-security/2026-12-12-git-history-secret-scan.txt) |
| No root credentials | root account: **0 access keys, MFA enabled**; Terraform runs as IAM user `parth-terraform` | VERIFIED | [aws-inventory](evidence/13-cleanup/2026-12-12-aws-inventory.txt) |
| Least-privilege IAM (CI, pods) | one role per component, trust limited by OIDC subject (§3) | VERIFIED (inspected) | §3 |
| Least-privilege IAM (Terraform) | today an **IAM user with AdministratorAccess**; scoped role written in `infra/bootstrap`, not yet applied | PARTIALLY VERIFIED | [policy validation](evidence/06-security/2026-12-12-terraform-role-policy-validation.txt), §4 |
| Secrets in Secrets Manager | `dusttrack/dev/app` (KMS CMK) → External Secrets Operator (IRSA, this one secret only) → Kubernetes Secret | VERIFIED | ExternalSecret synced; [LIVE_DEPLOYMENT_REPORT §5](LIVE_DEPLOYMENT_REPORT.md) |
| Encryption at rest | EKS Secrets envelope-encrypted with KMS CMK; EBS volumes encrypted; EFS (CMK); Secrets Manager (CMK); Container Insights log groups (CMK); SNS (CMK); CloudTrail (CMK); ECR and Terraform state SSE-S3 (AES-256) | VERIFIED (inspected) | §5 |
| Encryption in transit | WAF + ALB HTTPS 443 with `ELBSecurityPolicy-TLS13-1-2-2021-06`, HTTP 80 → 443 redirect; Cognito, Secrets Manager, ECR over TLS | VERIFIED | §5 |
| Restricted security groups | only the ALB security group is open to the internet (80/443); nodes, cluster and EFS accept traffic only from each other; no SSH on nodes | VERIFIED | §6 |
| Security scanning | gitleaks (history), Trivy (secrets, dependencies, images: fixable CRITICAL blocks the build), SBOM, Checkov (Terraform 151 passed / 0 failed; Kubernetes), ECR scan on push | VERIFIED | §7 |
| Audit logging | CloudTrail multi-region trail, log-file validation, KMS; EKS control-plane logs `api`, `audit`, `authenticator` | VERIFIED (inspected) | [aws-inventory](evidence/13-cleanup/2026-12-12-aws-inventory.txt) |

**Rubric rule 5** ("any hard-coded AWS access keys found in the repository cap criterion 5 at 2 marks"): **not triggered**.

## 2. Secret scanning

* **Whole git history:** gitleaks v8.24.3 over all refs found 3 matches, all the same line in
  `tests/integration/test_backend_ai_integration.py` (`auth_secret="integration-secret-…"`), a fixed value for an in-process test client,
  not a credential of any system. Reviewed as false positives and recorded in [`.gitleaksignore`](../.gitleaksignore) by fingerprint
  (so a *new* finding on that line would still fail). After that: **no leaks**, exit 0.
* **Independent pattern scan** of every patch on every branch: AWS key ids, AWS secret keys, private keys, OpenRouter/OpenAI/GitHub/
  Google/Hugging Face/Slack/Bedrock tokens, JWTs, the demo passwords: **0**. No `.env`, `*.tfvars`, `*.tfstate`, `*.pem` or credential
  file was ever committed (`.gitignore` covers them).
* **In CI on every push/PR:** gitleaks over the full history (`fetch-depth: 0`) **and** Trivy secret scan of the working tree; both fail
  the pipeline on a finding, before anything is built.

## 3. IAM roles (inspected 2026-12-11)

| Role | Used by | Trust (who can assume) | Permissions |
| --- | --- | --- | --- |
| `dusttrack-dev-cluster-…` | EKS control plane | `eks.amazonaws.com` | `AmazonEKSClusterPolicy`, `AmazonEKSVPCResourceController`, KMS use for secret encryption |
| `general-eks-node-group-…` | worker nodes (EC2) | `ec2.amazonaws.com` | `AmazonEKSWorkerNodePolicy`, `AmazonEC2ContainerRegistryReadOnly`, `AmazonEKS_CNI_Policy` |
| `dusttrack-dev-aws-lb-controller` | AWS Load Balancer Controller | EKS OIDC, only `system:serviceaccount:kube-system:aws-load-balancer-controller` | the controller's published policy |
| `dusttrack-dev-external-secrets` | External Secrets Operator | EKS OIDC, only its service account | read **one** secret (`dusttrack/dev/app`) + decrypt with its key |
| `dusttrack-dev-ebs-csi`, `dusttrack-dev-efs-csi` | storage drivers | EKS OIDC, their service accounts | AWS-published CSI policies |
| `dusttrack-dev-cloudwatch-agent` | CloudWatch Observability add-on | EKS OIDC, its service account | `CloudWatchAgentServerPolicy`, `AWSXrayWriteOnlyAccess` |
| `vpc-flow-log-role-…` | VPC flow logs | `vpc-flow-logs.amazonaws.com` | write to its log group |
| `dusttrack-dev-github-actions` | CI/CD pipeline | GitHub OIDC; `aud = sts.amazonaws.com`; `sub` = this repository **pinned by owner id 71459513 and repository id 1410885009** (`repo:parth1234560@71459513/DustTrack-theProject@1410885009:...`), branches `dusttrack-eks-deployment`, `main` and environment `eks-dev` only; name-only subjects are not trusted (changed 2026-12-12) | ECR login; push/pull **only** the 3 DustTrack repositories; `eks:DescribeCluster` on `dusttrack-dev` only. In Kubernetes: group `dusttrack-deployers` → `edit` **in namespace `dusttrack` only** (cannot change RBAC, quotas, nodes or other namespaces; verified with `kubectl auth can-i` and a server-side dry-run) |
| `dusttrack-terraform-deployer` | Terraform (planned) | the operator user(s); optional MFA | see §4 |

Application pods do not use AWS at all except through the backend's HTTPS calls to Cognito (public endpoints, no IAM), and their service
account tokens are not mounted (`automountServiceAccountToken: false`).

**Improvements not made (low risk, documented):** the VPC CNI permissions sit on the node role instead of an IRSA role for `aws-node`;
the CloudWatch agent role carries the add-on's default X-Ray write policy, which DustTrack does not use.

## 4. The Terraform IAM user and its access key

Facts (read-only checks):

| Item | Value |
| --- | --- |
| User | `parth-terraform`, policy `AdministratorAccess`, **MFA device enabled 2026-12-12** (protects console sign-in; the access key below is still a long-lived credential) |
| Access keys | **one**, `AKIA…V2SH`, Active, created 2026-10-08, **last used 2026-12-11 19:35 UTC (sts, ap-south-1)**: it is the key every Terraform, AWS CLI and kubectl command on this laptop uses today |
| Where it is configured | the local AWS CLI profile on the operator's laptop (`~/.aws/credentials`); not in the repository, not in GitHub (CI uses OIDC) |
| Earlier exposure | a downloaded access-key CSV existed on the laptop and was deleted; it was never committed (history scan) |

**Do not deactivate this key now**: it is in use, and deactivating it would stop Terraform, kubectl (the EKS token is signed with it)
and the clean-up. Safe rotation, when convenient (for example right after the exam):

1. ~~Enable MFA on `parth-terraform`~~ done 2026-12-12 (verified with `aws iam list-mfa-devices`).
2. Create a **second** access key (a user can have two), configure it locally (`aws configure`), and check: `aws sts get-caller-identity`,
   `kubectl get nodes`, `terraform -chdir=infra/eks plan -var-file=../environments/dev/terraform.tfvars` (must say *No changes*).
3. Deactivate the old key: `aws iam update-access-key --user-name parth-terraform --access-key-id <old-id> --status Inactive`.
4. Wait a day; check `aws iam get-access-key-last-used --access-key-id <old-id>` shows no new use; then delete it.
   If something breaks, re-activate the old key (`--status Active`) - nothing is lost.

**Removing AdministratorAccess** is done only after the scoped role works: [infra/bootstrap/README.md](../infra/bootstrap/README.md)
gives the order (apply bootstrap → add the role as EKS cluster admin → prove `plan` with the role → full create/destroy → then reduce
the user). The scoped policy passed IAM Access Analyzer (0 findings) and 22/22 simulator checks, but **a full apply/destroy under the
role has not been run**, so the policy may still miss an action; the error message would name it.

## 5. Encryption

| Data | At rest | In transit |
| --- | --- | --- |
| Kubernetes Secrets (etcd) | envelope encryption with a KMS CMK (`alias/eks/dusttrack-dev`, rotation on). A Kubernetes Secret is only base64 in the API; the protection is the KMS envelope encryption in etcd plus RBAC (the CI role can read it in its namespace; app pods have no token) | TLS to the API server |
| Application secret | Secrets Manager with CMK `alias/dusttrack-dev-data` | TLS (External Secrets → Secrets Manager) |
| Photos | EFS encrypted with the CMK | EFS mount (NFS) inside the VPC; **not** TLS-wrapped (`tls` mount option not set) |
| SQLite DB, model, node disks | EBS gp3, encrypted (all 4 volumes `Encrypted=True`) | local disk |
| Logs | Container Insights log groups: CMK; EKS control-plane log group and others: CloudWatch default encryption | TLS |
| Images | ECR AES-256 (SSE-S3); switching to KMS would recreate the repositories | TLS |
| Terraform state | S3 SSE-S3, versioned, public access blocked; bootstrap adds a deny-non-TLS policy | TLS |
| User traffic | - | HTTPS at the ALB (TLS 1.2/1.3); **inside the cluster pod-to-pod traffic is plain HTTP** on private IPs, limited by NetworkPolicies (a service mesh with mTLS would close this; not used) |

The ACM certificate is self-signed (no domain), so browsers warn; traffic is still encrypted.

## 6. Network exposure

| Security group | Inbound |
| --- | --- |
| ALB (`k8s-dusttrac-dusttrac-…`) | TCP 80 and 443 from 0.0.0.0/0 (the only internet-facing rule of the platform) |
| Nodes (`dusttrack-dev-node-…`) | 8080 from the ALB's shared backend SG (frontend pods only), kubelet/webhooks/443 from the cluster SG, DNS from nodes |
| Cluster (`dusttrack-dev-cluster-…`) | 443 from the node SG |
| EFS (`dusttrack-dev-efs`) | NFS 2049 from the node SG only |

* **No SSH**: the node group has no remote access configured; nodes are in private subnets without public IPs (IMDSv2 required).
* **No database port** is exposed: SQLite is a file on an EBS volume inside the backend pod; there is no network database.
* **Inside the cluster** NetworkPolicies deny all ingress and egress by default and allow only frontend → backend → ai-service → Ollama,
  DNS, backend → Cognito (HTTPS) and Ollama → model registry (HTTPS); live test: 3 allowed paths connect, 5 denied paths are blocked
  ([evidence](evidence/06-security/2026-12-11-redeploy-networkpolicy-test.txt)).
* **EKS API endpoint**: public **and** private, public CIDR `0.0.0.0/0`, every request authenticated by IAM + EKS access entries. Accepted
  trade-off: GitHub-hosted runners use too many IP ranges to allow-list. Stricter options: your IP only + local deploys, or a
  self-hosted runner in the VPC with a private-only endpoint.
* **Finding outside the platform:** security group `launch-wizard-1` in the default VPC allows SSH from 0.0.0.0/0. It is attached to
  nothing (0 network interfaces), so nothing is exposed today; delete it ([RESOURCE_CLEANUP.md §6](RESOURCE_CLEANUP.md#6-not-dusttrack-group-d-your-decision)).

## 7. Workloads and supply chain

| Control | Where | Status |
| --- | --- | --- |
| Pod Security Admission | namespace `dusttrack`: enforce `baseline`, warn + audit `restricted` | VERIFIED (labels) |
| Non-root, no privilege escalation, `drop: ALL` capabilities | frontend, backend, ai-service; read-only root FS on backend and ai-service | VERIFIED (live spec) |
| Ollama | official image runs as root with a writable FS (accepted; capabilities dropped, no privilege escalation, only the AI service may reach it) | accepted risk |
| Image scanning | Trivy in CI blocks fixable CRITICAL; ECR scan on push: frontend 0 findings, backend/AI 5 HIGH each in Debian `util-linux`/`perl` **with no fix available** | VERIFIED ([evidence](evidence/06-security/2026-12-11-redeploy-ecr-scan-on-push.txt)) |
| SBOM | CycloneDX per image, artifact kept 90 days | VERIFIED: produced for the 3 images in run 48939842573 |
| IaC scanning | Checkov on `infra/` (platform + bootstrap): 151 passed, 0 failed, 29 skipped with written reasons | VERIFIED (local run, same version as CI) |
| Pinned dependencies | GitHub Actions pinned to commit SHAs; gitleaks image pinned by digest; Terraform providers locked; Dependabot for actions, images, pip, npm, Terraform | VERIFIED (inspected) |

## 8. Open items

| Item | Owner action |
| --- | --- |
| Terraform still runs with AdministratorAccess | apply `infra/bootstrap`, switch to the role, then reduce the user (§4) |
| MFA on the Terraform user | **done 2026-12-12**; when switching to the bootstrap role, set `require_mfa = true` |
| Access key rotation | §4 procedure, after the exam |
| `launch-wizard-1` SSH 0.0.0.0/0 (unattached) | delete |
| Old prototype secrets `dusttrack/huggingface-token`, `dusttrack/gemini-api-key` | revoke at the providers, then delete ([RESOURCE_CLEANUP.md §4](RESOURCE_CLEANUP.md)) |
