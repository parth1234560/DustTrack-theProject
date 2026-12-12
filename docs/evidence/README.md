# Evidence index

Apart from the architecture diagrams in 01, every file here is real output of a command or test run, saved by the scripts named below. Output is not edited; some files carry a header line or a short explanatory note at the end (e.g. Checkov, monitoring), and the alarm e-mail address is redacted.
Three sets exist and are kept apart:

* **First build, 2026-12-11 (morning):** recorded on the first cluster, which was then destroyed: files named `*-first-build-*`.
* **Live redeployment, 2026-12-11 (evening):** recorded on the rebuilt cluster: files named `*-redeploy-*` and everything in
  `14-live-redeployment/`; summary in [LIVE_DEPLOYMENT_REPORT.md](../LIVE_DEPLOYMENT_REPORT.md).
* **Final audit, 2026-12-12:** read-only checks on the live cluster and AWS account, plus plans and policy validation: files named
  `2026-12-12-*` (summary in [UC07_FINAL_AUDIT.md](../UC07_FINAL_AUDIT.md)).
* New runs of the scripts put date **and time** in the file name, so they never overwrite earlier evidence.

| Folder | Rubric | Contents | Produced by |
| --- | --- | --- | --- |
| [01-architecture](01-architecture/) | A | architecture and data-flow diagrams | written from the Terraform plan and manifests |
| [02-aws-infrastructure](02-aws-infrastructure/) | B | ALB, listeners, target health, WAF association | `scripts/eks/evidence.sh targets` |
| [03-terraform](03-terraform/) | C | `terraform plan` before the rebuild (e-mail redacted); drift check after it; dev/prod/bootstrap plans and the add-on drift fix | `terraform plan` |
| [04-kubernetes](04-kubernetes/) | B, F | probe configuration and readiness | `scripts/eks/evidence.sh probes` |
| [05-cicd](05-cicd/) | D | pipeline runs; OIDC trust fix; first green build + deploy (run 48939842573) and E2E after it; screenshot [08-github-actions-run.png](../screenshots/08-github-actions-run.png) | GitHub Actions |
| [06-security](06-security/) | E | AWS security configuration read back, NetworkPolicy test, Trivy, ECR scan, Checkov, git-history secret scan, Terraform-role policy validation | AWS CLI, kubectl, Trivy, Checkov, gitleaks, IAM Access Analyzer |
| [07-monitoring](07-monitoring/) | F | dashboard queries return data, alarm history, SNS delivery (incl. the fixed notification bug); screenshot [07-cloudwatch-dashboard.png](../screenshots/07-cloudwatch-dashboard.png) | AWS CLI, console |
| [08-hpa](08-hpa/) | Task 4 | HPA scale-out and scale-in | `scripts/eks/evidence.sh hpa` |
| [09-rolling-update](09-rolling-update/) | Task 5, D | rolling update + rollback with a 0.5 s availability probe | `scripts/eks/evidence.sh rollout` |
| [10-rollback](10-rollback/) | D, F | failed deployment (bad tag) and recovery | `scripts/eks/evidence.sh failed-rollout` |
| [11-self-healing](11-self-healing/) | F | pod deletion, container crash | `scripts/eks/evidence.sh self-heal`, `crash` |
| [12-cost](12-cost/) | G | Price List API output used by the cost estimate | `aws pricing get-products` |
| [13-cleanup](13-cleanup/) | G | leftover check after `terraform destroy`; inventory of everything else in the account | `scripts/eks/down.sh`, AWS CLI |
| [14-live-redeployment](14-live-redeployment/) | B, I | apply log, E2E result, ESE snapshot | `terraform apply`, E2E test, `scripts/eks/ese-demo.sh` |
