# Scripts

Commands that create, check, test and remove the DustTrack platform. GitHub Actions runs most of them, and you can also run them by hand from the repository root.

## Which script do I need?

| I want to... | Run | Changes anything? |
| --- | --- | --- |
| Check my code before pushing | `sh scripts/validate.sh` | No |
| Create the AWS platform | `bash scripts/eks/up.sh` | **Yes, and billing starts** |
| Check that the platform is healthy | `bash scripts/eks/health-check.sh` | No |
| Wait for a new version to go live | `bash scripts/eks/wait-for-release.sh sha-abc1234` | No |
| Show autoscaling | `bash scripts/eks/hpa-test.sh` | Adds load for 3 minutes |
| See the final Kubernetes files | `bash scripts/eks/render.sh` | No |
| Delete the AWS platform | `bash scripts/eks/down.sh` | **Yes, deletes everything, data included** |

## What each script does

### [`validate.sh`](validate.sh): check before pushing

Builds the frontend, then checks the Helm chart and the Kubernetes files it produces. Needs Docker, but no AWS account and no cluster. CI/CD runs it on every push.

### [`eks/up.sh`](eks/up.sh): create the platform

1. Shows the Terraform plan.
2. Waits for you to type `apply`.
3. Creates everything (about 20 minutes) and connects `kubectl` to the new cluster.

Argo CD then deploys the app from Git.

### [`eks/health-check.sh`](eks/health-check.sh): is everything working?

Waits up to 10 minutes for the nodes, add-ons, secrets connection, database and Argo CD. Prints `OK` or `FAIL` for each, then `PLATFORM HEALTHY` or `PLATFORM NOT HEALTHY`. The app is only reported and does not affect the result.

### [`eks/wait-for-release.sh`](eks/wait-for-release.sh): has the new version arrived?

Waits until the frontend, backend and AI service all run the image tag you give it. The CI/CD and Rollback workflows use it to confirm a release.

### [`eks/hpa-test.sh`](eks/hpa-test.sh): show autoscaling

Keeps the CPU busy inside the frontend and AI service pods, prints the pod count every 15 seconds, then waits for it to drop again. Ends with `PASS` or `FAIL` for each. The load always stops by itself.

Do not upload a photo during the test, because it slows the AI down.

### [`eks/render.sh`](eks/render.sh): preview the Kubernetes files

Prints what the Helm chart produces, without applying it. Set these first: `AWS_ACCOUNT_ID`, `AWS_REGION`, `ACM_CERTIFICATE_ARN` and `WAF_ACL_ARN`.

### [`eks/down.sh`](eks/down.sh): delete the platform

The order matters, because Kubernetes created the load balancer and disks, and Terraform does not know about them:

1. Stop Argo CD from bringing the app back.
2. Delete the app, its load balancer and its disks.
3. Stop with an error if the load balancer is still there, because it would block the next step.
4. Run `terraform destroy`.
5. Save a report of anything left over in `docs/evidence/13-cleanup/`.

> [!WARNING]
> This script **does not save the database first**. To keep a final snapshot, use the **Infrastructure** workflow on GitHub with `destroy` and `rds_final_snapshot = yes`.

### [`eks/common.sh`](eks/common.sh): shared helpers

Not run directly. `up.sh`, `down.sh` and `render.sh` load it for logging, error messages, Terraform setup and reading Terraform's outputs.

## Before you start

- **Windows:** run the scripts in Git Bash.
- **Tools:** `up.sh` and `down.sh` need `terraform`, `aws` and `kubectl`. `render.sh` needs `helm`.
- **Cluster access:** run `aws eks update-kubeconfig --name dusttrack-dev --region ap-south-1` first for the health check, release and autoscaling scripts.
- **Environment:** the Terraform scripts use `dev`. Add `TF_ENV=prod` in front to choose `prod`, which has never been deployed.
