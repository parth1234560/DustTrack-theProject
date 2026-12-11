# AWS cost estimate (ap-south-1)

**This is an estimate, not a bill.** Unit prices were read from the AWS Price List API (`aws pricing get-products`) on 2026-12-11
for Asia Pacific (Mumbai), on-demand, USD, excluding tax. The EKS control-plane price is the published standard-support rate.
Re-check in the [AWS Pricing Calculator](https://calculator.aws/) before relying on it; prices change.

## Assumptions

* Region ap-south-1, 2 Availability Zones, one environment (`dev`).
* 2 × `m7i-flex.large` worker nodes (2 vCPU, 8 GiB), on-demand, Linux. The account only allows Free Tier instance types;
  usage of eligible types may be offset by Free Tier credits; the figures below are the full on-demand price.
* 1 NAT gateway (`single_nat_gateway = true`), 1 ALB, 3 public IPv4 addresses (NAT EIP + ALB in 2 AZs).
* EBS gp3: 2 × 50 GB node volumes + 5 GiB (SQLite) + 20 GiB (model) = 125 GB.
* EFS: < 1 GB of photos. ECR: ≈ 1.5 GB of images.
* Light demo traffic (< 1 LCU, < 1 million WAF requests, < 1 GB/day of logs).
* Hours: a demo day = 8 h; "always on" = 730 h/month.

## Hourly estimate while running

| Service | Unit price (source) | Quantity | USD / hour |
| --- | --- | --- | --- |
| EKS control plane | 0.10 / cluster-hour (standard support) | 1 | 0.100 |
| EC2 m7i-flex.large | 0.10075 / hour (Price List API) | 2 | 0.202 |
| NAT gateway | 0.056 / hour + 0.056 / GB processed | 1 | 0.056 + data |
| Application Load Balancer | 0.0239 / hour + 0.008 / LCU-hour | 1, ≈ 1 LCU | 0.032 |
| EBS gp3 | 0.0912 / GB-month | 125 GB | 0.016 |
| Public IPv4 | 0.005 / address-hour | 3 | 0.015 |
| AWS WAF | 5 / web ACL-month + 1 / rule-month + 0.60 / million requests | 1 ACL, 4 rules | 0.012 |
| CloudWatch | dashboard 3 / month, alarms 0.10 / month each, log ingestion per GB, Container Insights metrics | 1 + 8 alarms + logs | ≈ 0.04 |
| KMS | 1 / key-month | 2 keys | 0.003 |
| Secrets Manager | 0.40 / secret-month | 1 | 0.001 |
| EFS, ECR storage, CloudTrail (first trail of management events free) + S3, Cognito (free tier MAU) | small | | < 0.005 |
| **Total** | | | **≈ 0.48** |

| Period | Estimate |
| --- | --- |
| One demo day (8 h) | ≈ USD 4 |
| 24 hours | ≈ USD 11.5 |
| 30 days always on (730 h) | ≈ USD 350 |
| One-off on each rebuild: Ollama image (≈ 3.5 GB per node) + model (3.2 GB) + app images through the NAT gateway | ≈ USD 0.5 |
| After `scripts/eks/down.sh` | ≈ USD 0 (S3 state bucket: a few cents/month) |

The largest items are the two nodes (42 %), the EKS control plane (21 %) and the NAT gateway (12 %).

## Costs while the application is idle

An idle cluster costs the same as a busy one: the control plane, nodes, NAT gateway, ALB, public IPv4 addresses, EBS volumes,
WAF web ACL and KMS keys are billed per hour or month, regardless of traffic. **Only destroying the stack stops the charges.**

## Right-sizing decisions

| Decision | Why |
| --- | --- |
| 2 × m7i-flex.large instead of larger nodes | largest Free Tier eligible type; Ollama needs ≈ 5 GiB of RAM for the 3B model, so 8 GiB nodes are the minimum |
| Single NAT gateway | saves ≈ USD 41/month; trade-off: an AZ outage of that AZ stops outbound traffic (accepted for dev) |
| CPU inference, no GPU | a g4dn.xlarge (not allowed on this account) would cost ≈ 0.6 USD/hour more; the slow inference is documented |
| HPA min 2 / max 6 (frontend), 2 / 4 (AI) | capacity follows load instead of being provisioned for the peak |
| 7-day log retention, 30-day CloudTrail lifecycle | limits storage cost |
| ECR lifecycle policy | old images are expired automatically |
| ResourceQuota + LimitRange | a runaway Deployment cannot claim more than the nodes can give |

## Cheaper alternatives (not used, with trade-offs)

| Alternative | Saving | Trade-off |
| --- | --- | --- |
| VPC endpoints for ECR/S3 instead of NAT for image pulls | NAT data charges | interface endpoints cost ≈ 0.01 USD/hour each × AZ; pays off only with heavy pulls |
| Spot node group | up to ≈ 60-70 % on EC2 | interruptions; Ollama's model reload takes minutes |
| Fargate for the frontend | no idle node capacity | no DaemonSets, slower start, more per-vCPU cost |
| Run only during the demo (current practice) | everything outside demo hours | ≈ 45-50 min rebuild before each demo |

## Guard-rails and hygiene

* **AWS Budget** `dusttrack-dev-monthly`: USD 50/month, e-mail at 50 %, 80 %, 100 % actual and 100 % forecast (`infra/eks/modules/governance`).
* **Tags** on every Terraform resource through `default_tags`: `Project=dusttrack`, `Environment=dev`, `Owner`, `UseCase=UC07`,
  `ManagedBy=terraform`, `Repository`. The ALB gets `Project`, `UseCase`, `ManagedBy` from the Ingress annotation. Use the tags
  in Cost Explorer (activate them as cost allocation tags once).
* **Cleanup:** `scripts/eks/down.sh` deletes the app first (so controllers remove the ALB and EBS volumes), runs `terraform destroy`
  and writes a leftover check to `docs/evidence/13-cleanup/`. The previous run destroyed 152 resources
  ([evidence](evidence/13-cleanup/2026-12-11-first-build-cleanup-105224.txt)).
