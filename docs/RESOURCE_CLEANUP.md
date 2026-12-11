# Resource inventory and cleanup plan

**Nothing in this document has been deleted.** It is the plan for the clean-up after the final ESE demonstration (rubric criterion 7:
"resources cleaned up after demo"; guideline 6: "students must delete all AWS resources after the final demo").

Source: read-only inventory of account 862994312911 taken on 2026-12-11 ~20:00 UTC
([evidence/13-cleanup/2026-12-12-aws-inventory.txt](evidence/13-cleanup/2026-12-12-aws-inventory.txt)). Re-run the inventory before
deleting anything; the account may have changed.

## 1. What is in the account

| Group | Managed by | Contents | Recurring cost | Action after the exam |
| --- | --- | --- | --- | --- |
| **A. DustTrack on EKS (current)** | Terraform, `infra/eks`, state `dusttrack-eks/terraform.tfstate` (210 entries) | EKS cluster, node group (2 EC2), VPC, NAT gateway + EIP, EFS, KMS keys, Cognito pool `dusttrack-dev`, Secrets Manager `dusttrack/dev/app`, WAF, ACM certificate, CloudTrail + bucket, SNS, alarms, dashboard, budget, ECR repositories, IAM roles | ≈ USD 0.48/hour ([COST_ESTIMATE.md](COST_ESTIMATE.md)) | **Delete** with `scripts/eks/down.sh` (§3) |
| **A'. Created by Kubernetes controllers** | AWS Load Balancer Controller, EBS CSI driver | ALB `dusttrack-dev-alb` + its security groups + target groups, EBS volumes of the PVCs (5 GiB, 20 GiB), EFS access points | included above | Deleted by `down.sh` **before** Terraform (it deletes the app first) |
| **B. Old serverless prototype** | Terraform, state `dusttrack/terraform.tfstate` (76 resources); its code was removed from the repo in commit `040e9a7` | see §2 | ≈ USD 2/month (alarms, secrets) | **Delete after your approval** (§4) |
| **C. Account foundations** | created on 2026-10-09 by an earlier bootstrap config kept **outside the repo** (`Desktop/dusttrack-legacy-terraform-backup/terraform/bootstrap`, local state, `force_destroy = true`); `infra/bootstrap` now adopts it by import (not yet applied) | S3 `dusttrack-terraform-state-parth-2026` | a few cents/month | **Keep** until the very end; delete last (§5). Never run `destroy` in the old bootstrap folder |
| **D. Not DustTrack** | created by hand | IAM users `BedrockAPIKey-dy59`, `MantleApiKey-su97lawr` (Bedrock service-specific credentials, one active); default VPC `172.31.0.0/16`; security group `launch-wizard-1` | USD 0 | Your decision (§6) |

## 2. Old serverless prototype (group B), verified inventory

All resources are in ap-south-1, tagged `Project=DustTrack, ManagedBy=Terraform, Environment=dev`, and recorded in the Terraform state
`s3://dusttrack-terraform-state-parth-2026/dusttrack/terraform.tfstate` (last written 2026-10-11).

| Resource | Type | ID / name | Part of current DustTrack? | Depends on / used by | Est. monthly cost | Recommended action |
| --- | --- | --- | --- | --- | --- | --- |
| 8 functions | Lambda | `dusttrack-dev-{api, analyse-image, validate-input, mark-failed, score-segment, fetch-weather, publish-work-list, update-cadence}` | no (0 invocations in the last 30 days) | HTTP API, Step Functions, 4 IAM roles | 0 (idle) | delete |
| 1 HTTP API | API Gateway v2 | `dusttrack-dev-http-api` (`4e7bzdbb6g`), stage `$default`, 7 routes, JWT authorizer | no | Lambda `dusttrack-dev-api`, Cognito `dusttrack-dev-users` | 0 (idle) | delete |
| 1 state machine | Step Functions | `dusttrack-dev-photo-processing` | no | Lambdas, EventBridge rule | 0 (idle) | delete |
| 1 rule | EventBridge | `dusttrack-dev-photo-created` | no | S3 photos bucket → Step Functions | 0 | delete |
| 4 tables (+3 seed items) | DynamoDB, on-demand | `dusttrack-dev-{inspections (10 items), segments (6), cleaning-events (2), image-hashes (2)}` | no | Lambdas | < 0.01 | **export first if you want the data**, then delete |
| 2 buckets | S3 | `dusttrack-dev-photos-parth-2026` (7 objects, 10 versions, versioned), `dusttrack-dev-frontend-parth-2026` (2 objects, website) | no | EventBridge notification, Lambdas | < 0.01 | **copy the photos first if wanted**, then delete (versions too) |
| 1 user pool | Cognito | `dusttrack-dev-users` (`ap-south-1_e7NPcfGE0`), 2 users, 2 groups, 1 client | no (the EKS app uses `dusttrack-dev`, `ap-south-1_ZTIvW12WC`) | HTTP API authorizer | 0 (2 MAU) | delete |
| 11 alarms | CloudWatch | `dusttrack-dev-{api-errors, api-4xx-errors, api-5xx-errors, step-functions-failed, *-errors per Lambda}`; all `OK`, **no actions** | no | none | ≈ 1.10 | delete |
| 8 log groups | CloudWatch Logs | `/aws/lambda/dusttrack-dev-*` (14-day retention) | no | Lambdas | ≈ 0 | delete |
| 4 roles (+5 inline, 2 attached policies) | IAM | `dusttrack-dev-{api-lambda-role, workflow-lambda-role, sfn-role, eventbridge-sfn-role}` | no | Lambdas, Step Functions | 0 | delete |
| 2 secrets | Secrets Manager | `dusttrack/huggingface-token`, `dusttrack/gemini-api-key` (last read 2026-10-11) | no (the EKS app reads only `dusttrack/dev/app`) | none found | 0.80 | delete; **revoke the tokens at Hugging Face / Google first** (they may still be valid) |

> The two secrets are not in the prototype's Terraform state (they were created by hand), so `terraform destroy` does not remove them.

**Not part of the prototype, do not delete with it:** the EventBridge rule `AutoScalingManagedRule` (AWS-managed, used by the EKS node
group), the KMS keys `4f4883f4…` and `bfec6a3a…` (already *PendingDeletion* until 2026-12-18 from the first EKS build), and every
resource in group A.

## 3. After the final demo: delete the EKS platform (group A)

Preserve evidence first, then destroy. About 25 minutes.

- [ ] Export what you want to keep: screenshots, `scripts/eks/ese-demo.sh` snapshot, GitHub Actions run summaries and SBOM artifacts
      (kept 90 days), the CloudWatch dashboard as an image.
- [ ] Optional: `aws logs create-export-task` for the application log group if you want the logs (they expire after 7 days anyway).
- [ ] In GitHub set the repository variable `EKS_DEPLOY_ENABLED=false` (stops the pipeline from trying to deploy to a deleted cluster).
- [ ] `scripts/eks/down.sh` and type `destroy`. It:
  1. deletes the application, so the controllers remove the ALB, its security groups, target groups and the EBS volumes;
  2. waits until no `dusttrack`/`k8s-` load balancer is left;
  3. runs `terraform destroy` with `environments/dev/terraform.tfvars` (this also deletes the ECR repositories and their images);
  4. writes a leftover check to `docs/evidence/13-cleanup/cleanup-<time>.txt`.
- [ ] Read the leftover check: every section must be empty. Then confirm by hand:

```bash
aws eks list-clusters --region ap-south-1                                   # []
aws ec2 describe-nat-gateways --region ap-south-1 --filter Name=state,Values=available --query 'NatGateways[].NatGatewayId'
aws ec2 describe-addresses --region ap-south-1 --query 'Addresses[].PublicIp'          # no DustTrack EIP
aws elbv2 describe-load-balancers --region ap-south-1 --query 'LoadBalancers[].LoadBalancerName'
aws ec2 describe-volumes --region ap-south-1 --filters Name=status,Values=available --query 'Volumes[].VolumeId'
aws resourcegroupstaggingapi get-resources --region ap-south-1 --tag-filters Key=UseCase,Values=UC07 --query 'ResourceTagMappingList[].ResourceARN'
```

  The tagging API can list resources for a few hours after deletion; re-check the next day.
- [ ] Commit the clean-up evidence file.

**Known leftovers that cost nothing or almost nothing:** KMS keys go to *PendingDeletion* (7 days, USD 0 while pending); CloudWatch
log groups created by AWS services after the destroy (delete them if they appear); the state bucket (group C).

## 4. Old prototype (group B): deletion plan for your approval

The prototype was built with Terraform, so the cleanest way is to destroy it **from its own state**, which removes exactly the 76
recorded resources and nothing else.

1. **Keep what you need:** `aws dynamodb scan --table-name dusttrack-dev-inspections > inspections.json` (and the other tables);
   `aws s3 sync s3://dusttrack-dev-photos-parth-2026 ./old-photos`. Revoke the Hugging Face and Gemini tokens at the providers.
2. Use the prototype's Terraform code: either the local copy `Desktop/dusttrack-legacy-terraform-backup/terraform` (root module,
   **not** its `bootstrap/` folder), or restore it from git in a separate folder: `git worktree add ../dusttrack-legacy 040e9a7~1`,
   then `cd ../dusttrack-legacy/infra/terraform` (its `backend "s3"` block uses key `dusttrack/terraform.tfstate`).
3. `terraform init` (same bucket, key `dusttrack/terraform.tfstate`), then **`terraform plan -destroy`** and read the list: it must
   show 76 resources to destroy, all with the names in §2, and nothing from the EKS platform.
4. Versioned S3 buckets must be empty (all versions) before deletion; if `destroy` stops on `BucketNotEmpty`, empty them with
   `aws s3api delete-objects` over `list-object-versions`, then re-run.
5. `terraform destroy`. Then delete by hand the two secrets that are not in the state:
   `aws secretsmanager delete-secret --secret-id dusttrack/huggingface-token --recovery-window-in-days 7` (same for
   `dusttrack/gemini-api-key`).
6. Delete the now-empty state object `dusttrack/terraform.tfstate` (its old versions expire with the lifecycle rule from
   `infra/bootstrap`).
7. Re-run the inventory and commit it as evidence.

**Fallback if the old code no longer initialises:** delete with the AWS CLI in dependency order (EventBridge rule → Step Functions →
API Gateway → Lambdas → log groups → alarms → DynamoDB → S3 (all versions) → Cognito pool → IAM roles), then `terraform state rm` is
not needed because the state object itself is deleted in step 6.

## 5. At the very end: account foundations (group C)

After both stacks are gone and you no longer need their history:

1. `cd infra/bootstrap`; temporarily remove `prevent_destroy` from `aws_s3_bucket.state` (it blocks deletion by design).
2. Empty all object versions of `dusttrack-terraform-state-parth-2026`, then `terraform destroy` (also removes the Terraform role).

## 6. Not DustTrack (group D): your decision

| Item | Finding | Suggestion |
| --- | --- | --- |
| Security group `launch-wizard-1` (`sg-0c46d22ebe9f6d1b0`, default VPC) | **SSH 22 open to 0.0.0.0/0**, attached to nothing (0 network interfaces) | delete it: it does nothing today but would expose SSH if reused (`aws ec2 delete-security-group --group-id sg-0c46d22ebe9f6d1b0`) |
| IAM users `BedrockAPIKey-dy59`, `MantleApiKey-su97lawr` | Bedrock service-specific credentials, one expired, one active since 2026-12-10; no access keys | keep if you use Bedrock; otherwise delete the credential and user |
| Default VPC `172.31.0.0/16` | AWS default, free | keep |
| IAM user `parth-terraform` | AdministratorAccess, 1 access key (in use) | see [SECURITY.md §4](SECURITY.md#4-the-terraform-iam-user-and-its-access-key) |
