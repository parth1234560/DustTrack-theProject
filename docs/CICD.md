# CI/CD pipeline

GitHub Actions, three workflows:

| Workflow | File | Runs on | Does |
| --- | --- | --- | --- |
| **CI/CD** | [pipeline.yml](../.github/workflows/pipeline.yml) | every push to `dusttrack-eks-deployment` or `main` (app changes), every pull request to them, manual | test → Terraform checks → security scans → build/scan/push → rolling deploy → smoke test → automatic rollback |
| **Infrastructure** | [infra.yml](../.github/workflows/infra.yml) | changes under `infra/` | `terraform fmt`, `validate` (platform + bootstrap), Checkov on all Terraform |
| **Rollback** | [rollback.yml](../.github/workflows/rollback.yml) | manual (Actions → Rollback → Run workflow) | `kubectl rollout undo` of one Deployment, to the previous or a chosen revision |

`terraform apply` is never run by CI: infrastructure changes are applied by an operator after reading the plan.

## 1. What the pipeline does, step by step (audited 2026-12-12)

| # | Required step | Where | Blocks deployment if it fails? |
| --- | --- | --- | --- |
| 1 | Checkout | every job, `persist-credentials: false` | - |
| 2 | Unit tests | `test` job → `scripts/run-tests.sh`: backend + AI service pytest inside their Docker `test` stages | yes |
| 3 | Application validation | same job: integration tests (backend ↔ AI ↔ fake Ollama), frontend production build, Docker Compose config | yes |
| 4 | Terraform format and validation | `terraform` job: `fmt -check` on `infra/`, `validate` on `infra/eks` and `infra/bootstrap` (no AWS access) | yes (`build` needs it) |
| 5 | Kubernetes manifest validation | `test` job: Kustomize render, kubeconform (strict), 103 project rules (`tests/k8s/validate_manifests.py`), incl. "every object is deployable by the CI role" | yes |
| 6 | Security scanning | `security` job: gitleaks over the **whole git history**, Trivy secret scan, Trivy dependency + Dockerfile scan (report), Checkov on the rendered manifests (report) | secrets: yes; others report only |
| 7 | Docker image build | `build` job, matrix of 3 services, built on the amd64 runner (same architecture as the nodes), label `org.opencontainers.image.revision=<sha>` | yes |
| 8 | Trivy image scan | before push: fails on any **fixable CRITICAL** vulnerability | yes |
| 9 | Immutable, traceable tag | `sha-<7-char commit>`; ECR tags are IMMUTABLE, so a tag always means the same bytes; digest written to the run summary; CycloneDX SBOM artifact (90 days) | - |
| 10 | Push to ECR | `docker push` after the scan, via OIDC role | yes |
| 11 | Deploy to EKS | `deploy` job, GitHub environment `eks-dev`: render manifests with the new tag → `kubectl apply` | yes |
| 12 | Rolling update verification | `kubectl rollout status` for backend, ai-service, frontend (10 min each) | yes |
| 13 | Smoke tests | `curl https://<ALB>/healthz` and `/api/health`, 12 attempts each | yes |
| 14 | Failure detection | a failed rollout or smoke test fails the job; the run is red | - |
| 15 | Rollback | `if: failure()` → `kubectl rollout undo` on the three Deployments, waits for them, writes *Deployment FAILED - rolled back* to the summary; the job stays **failed** (never reported as success) | - |

Other safeguards:

* **No AWS keys in GitHub.** The jobs that need AWS (`build`, `deploy`) request a GitHub OIDC token (`id-token: write`) and assume
  `dusttrack-dev-github-actions`. The role's trust accepts only this repository, the branches `dusttrack-eks-deployment` and `main`,
  and the environment `eks-dev`; it can push to the 3 ECR repositories and describe the cluster, nothing else. In Kubernetes it has
  `edit` in namespace `dusttrack` only ([SECURITY.md §3](SECURITY.md#3-iam-roles-inspected-2026-12-11)).
* **Least privilege per job:** `permissions: contents: read` by default; only `build` and `deploy` get `id-token: write`.
* **Concurrency:** one run per branch (`cicd-<ref>`), and **one deployment at a time to the cluster** (`deploy-eks-dev`) whichever
  branch triggered it; running deployments are never cancelled half-way.
* **Pinned actions:** every action by commit SHA; the gitleaks image by digest; Dependabot proposes updates.
* **Pull requests** run test, Terraform and security jobs only; they never build, push or deploy.
* **Docs-only changes** (`docs/**`, `*.md`) do not trigger the pipeline.

## 2. One-time setup in GitHub

GitHub → repository → **Settings**:

1. **Secrets and variables → Actions → Variables tab → Repository variables → New repository variable** (not *Secrets*, and not only
   on the environment: the `build`/`deploy` jobs read them in their `if:` before an environment is loaded):

   | Name | Value (from `terraform -chdir=infra/eks output`) |
   | --- | --- |
   | `AWS_DEPLOY_ROLE_ARN` | `github_actions_role_arn` → `arn:aws:iam::862994312911:role/dusttrack-dev-github-actions` |
   | `EKS_CLUSTER_NAME` | `cluster_name` → `dusttrack-dev` |
   | `ACM_CERTIFICATE_ARN` | `acm_certificate_arn` (changes on every rebuild) |
   | `WAF_ACL_ARN` | `waf_web_acl_arn` (changes on every rebuild) |
   | `EKS_DEPLOY_ENABLED` | `true` while the cluster exists, `false` after `down.sh` |

2. **Environments → New environment → `eks-dev`**, then in it:
   * **Deployment branches and tags → Selected branches**: add `dusttrack-eks-deployment` and `main` (other branches cannot deploy even
     if a workflow is changed);
   * optional **Required reviewers**: yourself, so each deployment waits for one click of approval (useful in the demo to show the gate).
3. **Branches → Add branch ruleset** for `main`: require a pull request, require the status checks *Test*, *Terraform (fmt, validate)*
   and *Security scans*, block force pushes.

Without the variables, `test`, `terraform` and `security` still run and `build`/`deploy` are skipped (seen on GitHub on 2026-12-11).

## 3. Verification status

| Item | Status | Evidence |
| --- | --- | --- |
| Test + security jobs green on GitHub | **VERIFIED** (runs 48856013687, 48858789236) | [evidence/05-cicd](evidence/05-cicd/README.md) |
| Terraform checks (Infrastructure workflow) green on GitHub | **VERIFIED** (run 48858789103) | same |
| New `terraform` job and gitleaks step | **VERIFIED** on GitHub (run 48939842573) | [evidence/05-cicd](evidence/05-cicd/README.md) |
| CI role can apply every manifest | **VERIFIED** (server-side dry-run as the CI identity: 34/34 objects accepted) | [evidence/05-cicd](evidence/05-cicd/README.md) |
| Build → ECR push → deploy → smoke test, triggered by a commit | **VERIFIED** 2026-12-12: run [48939842573](https://github.com/parth1234560/DustTrack-theProject/actions/runs/48939842573) (commit `33e87f2`), every job green; images `sha-33e87f2` live; E2E 23/23 afterwards | [evidence/05-cicd](evidence/05-cicd/README.md) |
| Automatic rollback in CI | **NOT VERIFIED in CI** (the deploy succeeded, so the step was skipped); the same `kubectl rollout undo` was recorded by hand ([10-rollback](evidence/10-rollback/2026-12-11-redeploy-failed-deploy-rollback.txt)) | |

**First deploy and the OIDC fix.** The first run with the variables failed at the AWS sign-in: GitHub now puts the owner and repository
ids in the OIDC subject (`repo:parth1234560@71459513/DustTrack-theProject@1410885009:...`), and the role trusted only the name form.
The trust policy now accepts only the id-pinned subjects (Terraform, `modules/cicd`; *1 changed, 0 added, 0 destroyed*); the re-run
deployed successfully. Details: [evidence/05-cicd](evidence/05-cicd/README.md).

**Triggers.** Pushes that change only `infra/**`, `docs/**` or `*.md` do not start this pipeline. To redeploy without an app change:
Actions → CI/CD → **Run workflow** → branch `dusttrack-eks-deployment` (or *Re-run all jobs* on an earlier run).

To demonstrate the automatic rollback, push a commit whose smoke test fails (for example a frontend that
returns 500 on `/healthz`) and show the red run with *rolled back*, then revert the commit.

## 4. Branching strategy

```
main ───────────────●───────────────────────●──────────   protected: PR + green checks; deploys (eks-dev today, eks-prod in prod config)
                     \                       ↑ PR
dusttrack-eks-deployment ●──●──●──●──●──●────●──────────   integration branch for UC07; every push deploys to eks-dev
                          \   ↑ PR   \      ↑ PR
feature/<topic>            ●──●       docs/<topic> ●──●     short-lived; PR runs test + terraform + security only
```

* `feature/<topic>`, `fix/<topic>`, `docs/<topic>`: one change each, opened as a pull request into `dusttrack-eks-deployment`.
* `dusttrack-eks-deployment`: always deployable; merges trigger the dev deployment.
* `main`: release branch; merge from `dusttrack-eks-deployment` by pull request after the dev deployment is verified.
* Commit messages follow Conventional Commits (`feat(infra): …`, `fix(k8s): …`, `docs: …`, `ci: …`).
* History is not rewritten on shared branches; mistakes are fixed by new commits (`git revert`).
