# Live deployment plan: rebuild DustTrack on Amazon EKS from zero

**Prepared:** 2026-12-11, before any billable action. **Region:** ap-south-1 (Mumbai). **Account:** the `parth-terraform` IAM user.
The outcome of the deployment is recorded separately in [LIVE_DEPLOYMENT_REPORT.md](LIVE_DEPLOYMENT_REPORT.md).

> **As executed:** this plan was approved and applied unchanged (152 added). The image tags planned below (1.3.0 / 1.3.1) became
> **1.4.0 / 1.4.1** after a frontend startup fix, and two small in-place Terraform fixes followed (dashboard, SNS encryption);
> see the report, section 6.

## 1. Pre-deployment audit (read-only checks, all run on 2026-12-11)

| Check | Command / source | Result |
| --- | --- | --- |
| Terraform state | `terraform state list` (S3 backend `dusttrack-terraform-state-parth-2026`, key `dusttrack-eks/terraform.tfstate`) | **0 resources**: clean create, nothing to import or reconcile |
| State bucket | `aws s3api get-bucket-versioning` | Exists, versioning **Enabled**; locking uses the S3 lock file (`use_lockfile`) |
| EKS clusters | `aws eks list-clusters` | none |
| ECR repositories / images | `aws ecr describe-repositories` | none: repositories are created by Terraform, images must be rebuilt and pushed |
| Name collisions | Secrets Manager `dusttrack/dev/app`, IAM OIDC providers, `/aws/eks/*` and `/aws/containerinsights/*` log groups, WAF ACLs, ACM certificates, CloudTrail trails, IAM policies | none: no leftover blocks a create |
| KMS | `aws kms describe-key` | 2 keys from the previous build in `PendingDeletion` until 2026-12-18; no conflict (Terraform creates new keys and aliases) |
| Unrelated resources | tagging API | the retired serverless prototype (`dusttrack-dev-*` Lambdas, DynamoDB, API Gateway, 2 S3 buckets, a Cognito pool `dusttrack-dev-users`) still exists. **Not touched by this plan**; no name overlaps with the EKS stack |
| Instance type | `describe-instance-types --filters free-tier-eligible=true` | the account is limited to Free Tier types; `m7i-flex.large` (2 vCPU, 8 GiB) is the largest eligible type and is offered in ap-south-1a/b/c |
| EC2 vCPU quota | Service Quotas `L-1216C47A` | 16 standard vCPUs; the plan needs 4 (2 nodes) and at most 6 (node max 3) |
| Elastic IPs | quota `L-0263D0A3` / `describe-addresses` | 5 allowed, 0 used; the plan needs 1 (NAT gateway) |
| VPCs | `describe-vpcs` | 1 (default) of 5 |
| `terraform validate` / `fmt -check` | local | pass |
| `terraform plan` | saved as `infra/eks/live.tfplan` (git-ignored) | **152 to add, 0 to change, 0 to destroy**. Full text: [evidence/03-terraform/2026-12-11-terraform-plan-redeploy.txt](evidence/03-terraform/2026-12-11-terraform-plan-redeploy.txt) (alarm e-mail redacted) |

A valid plan does not guarantee a successful apply: capacity, eventual consistency (IAM, ACM), Helm chart downloads and
Docker Hub rate limits for the Ollama image can still fail at apply time. Each step below has a verification gate.

## 2. What will be created (152 resources, 13 modules)

| Module | Resources | Key facts |
| --- | --- | --- |
| `network` | VPC `10.40.0.0/16`, 2 public `/24` (10.40.200.0/24, .201.0/24), 2 private `/20` (10.40.0.0/20, .16.0/20) in ap-south-1a/b, IGW, **1 NAT gateway** + EIP, route tables, flow logs → CloudWatch | nodes have no public IPs |
| `ecr` | `dusttrack-frontend`, `dusttrack-backend`, `dusttrack-ai` + lifecycle policies | immutable tags, scan on push |
| `cicd` | GitHub OIDC provider, role `dusttrack-dev-github-actions` | trust limited to the repo, 2 branches and environment `eks-dev`; ECR push to 3 repos + `eks:DescribeCluster` |
| `kms` | 1 customer-managed key + alias | Secrets Manager, EFS, logs, CloudTrail; rotation on |
| `cognito` | user pool, app client, groups `inspector`/`supervisor`, 2 demo users | no self sign-up, password policy 14+, optional TOTP MFA |
| `secrets` | secret `dusttrack/dev/app` (KMS) | JWT secret + Cognito IDs; synced into the cluster by External Secrets |
| `cluster` | EKS **1.36**, managed node group **2 × m7i-flex.large** (min 2, max 3, AL2023, on-demand, 50 GB gp3), cluster KMS key, 8 add-ons (vpc-cni, coredns, kube-proxy, eks-pod-identity-agent, metrics-server, aws-ebs-csi-driver, aws-efs-csi-driver, amazon-cloudwatch-observability), IRSA roles, access entries | API endpoint public + private, IAM-authenticated; control-plane logs api/audit/authenticator |
| `storage` | EFS (encrypted, KMS) + 2 mount targets + SG (NFS from nodes only) | shared photo uploads |
| `tls` | self-signed certificate imported into ACM | no domain is available |
| `waf` | regional web ACL: IP reputation, known bad inputs, common rule set, rate limit 2000/5 min/IP; logging | attached to the ALB by the Ingress |
| `platform` | namespace (Pod Security Admission: enforce `baseline`, warn + audit `restricted`; ALB readiness-gate label), gp3 + EFS storage classes, Helm: AWS Load Balancer Controller 3.7.1, External Secrets 2.15.0, deployer RBAC | |
| `monitoring` | 4 Container Insights log groups (7-day retention), SNS topic + e-mail subscription, **8 alarms**, dashboard (nodes, pods, restarts, alarms, ALB, AI latency, app errors) | |
| `governance` | CloudTrail (multi-region, log validation, KMS) + S3 bucket, AWS Budget USD 50/month | |

Created **later by Kubernetes controllers** (not in the plan, removed by `scripts/eks/down.sh`): the ALB `dusttrack-dev-alb` and its target group,
EBS volumes for the 2 RWO PVCs (5 Gi backend SQLite, 20 Gi Ollama model), EFS access point for the uploads PVC.

## 3. Sequence, time and verification gates

| # | Step | Command | Time | Gate (must pass before the next step) |
| --- | --- | --- | --- | --- |
| 1 | Apply the reviewed plan | `terraform -chdir=infra/eks apply live.tfplan` | ~20 min | apply exit 0; `aws eks describe-cluster` ACTIVE; 2 nodes Ready |
| 2 | kubectl access | `aws eks update-kubeconfig --name dusttrack-dev --region ap-south-1` | 1 min | `kubectl get nodes`; LB controller and External Secrets pods Running; metrics API available |
| 3 | Tests and images | `sh scripts/run-tests.sh`; `IMAGE_TAG=1.3.0 scripts/eks/push-images.sh`; a second tag `1.3.1` for the rollout demo | ~10 min | tests pass; Trivy (fixable CRITICAL) clean; `aws ecr describe-images` shows both tags, scan COMPLETE |
| 4 | Deploy the app | `IMAGE_TAG=1.3.0 scripts/eks/deploy.sh` | ~10-15 min (3.2 GB model download) | ExternalSecret Ready; all rollouts complete; Ingress has an ALB hostname; targets healthy |
| 5 | End-to-end test | Cognito login (both roles), bad password, no token, wrong role, upload, AI result, supervisor review | ~5 min | every check passes or the failure is diagnosed and reported |
| 6 | Evidence | `scripts/eks/evidence.sh probes / targets / rollout / failed-rollout / self-heal / crash / hpa`; `scripts/eks/ese-demo.sh` | ~25 min | files written under `docs/evidence/` |
| 7 | Monitoring check | dashboard widgets show data; alarm states; SNS subscription confirmed | 5 min | marked verified or "needs further testing" in the report |

Total: about **75-90 minutes** to a verified, documented environment.

## 4. Permissions required

The `parth-terraform` IAM user (AdministratorAccess attached; an IAM user, not root) creates everything.
Least-privilege alternative for a real team: a dedicated Terraform role with permissions scoped to the 13 modules' services. No root credentials are used.
At runtime nothing uses long-lived keys: GitHub Actions uses the OIDC role, pods use IRSA roles (LB controller, External Secrets,
EBS/EFS CSI, CloudWatch agent), nodes use the node instance role.

## 5. Cost

Estimate (not a bill): **about USD 0.48 per hour ≈ USD 11.5 per day ≈ USD 350 per 30 days** if left running.
Breakdown, assumptions and alternatives: [AWS_COST_ESTIMATE.md](AWS_COST_ESTIMATE.md). One-off: model and image downloads through the NAT
gateway (≈ 6-8 GB, ≈ USD 0.5). The account is on Free Tier instance types; charges may be offset by Free Tier credits, check the Billing console.
The AWS Budget (USD 50/month) e-mails at 50/80/100 % actual and 100 % forecast.

**Charges continue until `scripts/eks/down.sh` is run.** As requested, the environment stays up after the deployment until cleanup is explicitly requested.

## 6. Risks and blockers

| Risk | Likelihood | Mitigation |
| --- | --- | --- |
| Ollama + app pods do not fit on 2 × 8 GiB nodes | low (fitted in the previous build) | requests tuned (Ollama 500m/5Gi); ResourceQuota; node max 3 |
| Docker Hub rate limit pulling `ollama/ollama` | low | retry; one pull per node |
| AI inference slow (~2 min/photo on CPU) | certain | documented limitation; timeouts sized for it |
| SNS e-mail subscription not confirmed | medium | must click the AWS confirmation mail once, otherwise alarms do not e-mail |
| GitHub Actions deploy needs repo variables (role ARN, cluster, ACM and WAF ARNs change on every rebuild) | certain | manual step in GitHub settings (below) |
| Self-signed certificate → browser warning | certain | documented; TLS still encrypts traffic |

## 7. Manual steps that cannot be automated here

1. **Confirm the SNS subscription** e-mail ("AWS Notification - Subscription Confirmation").
2. **GitHub repository settings** (no `gh` CLI on this machine): variables `AWS_DEPLOY_ROLE_ARN`, `EKS_CLUSTER_NAME`, `ACM_CERTIFICATE_ARN`,
   `WAF_ACL_ARN`, `EKS_DEPLOY_ENABLED=true`; environment `eks-dev` with a required reviewer. Values come from `terraform output`.
3. **Browser screenshots** of the app and the CloudWatch dashboard (taken by a person).

## 8. Irreversible or destructive actions

None in this plan: 0 resources change or are destroyed, Terraform state is only added to, and the serverless prototype is not touched.
The demo users get the passwords from the git-ignored `terraform.tfvars` (never committed).
