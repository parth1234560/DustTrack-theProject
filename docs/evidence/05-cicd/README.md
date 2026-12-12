# 05-cicd

## Recorded so far

| Date (UTC) | Run | Commit | Result |
| --- | --- | --- | --- |
| 2026-12-11 16:13 | [CI/CD 48822173361](https://github.com/parth1234560/DustTrack-theProject/actions/runs/48822173361) | `485354f` (no longer in the branch history) | Test ✅ · Security scans ✅ · Build skipped · Deploy skipped (no repository variables) |
| 2026-12-11 19:29 | [CI/CD 48858789236](https://github.com/parth1234560/DustTrack-theProject/actions/runs/48858789236) | `4b671b7` | Test ✅ · Security scans ✅ · Build skipped · Deploy skipped (variables set on the environment only) |
| 2026-12-11 19:29 | [Infrastructure 48858789103](https://github.com/parth1234560/DustTrack-theProject/actions/runs/48858789103) | `4b671b7` | Terraform fmt, validate, Checkov ✅ |
| 2026-12-12 06:07 | CI/CD [48939842573](https://github.com/parth1234560/DustTrack-theProject/actions/runs/48939842573) attempt 1 | `33e87f2` | Test ✅ · Terraform ✅ · Security ✅ · **Build ❌ at AWS sign-in** (`AssumeRoleWithWebIdentity` denied) · Deploy skipped |
| 2026-12-12 06:33 | CI/CD [48939842573](https://github.com/parth1234560/DustTrack-theProject/actions/runs/48939842573) attempt 2 (re-run after the trust fix) | `33e87f2` | **all jobs ✅**: Test · Terraform · Security · Build, Trivy, SBOM, push ×3 · Rolling deploy · Rollouts · Smoke test · rollback step skipped (not needed) |

## Deploy permissions, checked before the first pipeline deploy

The pipeline deploys as the IAM role `dusttrack-dev-github-actions`, mapped to the Kubernetes group `dusttrack-deployers`
(`edit` in namespace `dusttrack` only). Checked on the live cluster on 2026-12-11:

* `kubectl auth can-i patch <kind> -n dusttrack --as=ci --as-group=dusttrack-deployers`: **yes** for deployments, services, ingresses,
  configmaps, HPAs, NetworkPolicies, PDBs, PVCs, ExternalSecrets and SecretStores. Before the fix it was **no** for ResourceQuota and
  LimitRange, which were then moved into Terraform.
* `kubectl apply --dry-run=server --as=ci --as-group=dusttrack-deployers -f rendered.yaml` (the exact manifest the pipeline renders,
  with tag `1.4.0`): all 34 objects accepted, exit 0.

## First pipeline deploy (2026-12-12)

**Root cause of the first failure.** GitHub now issues OIDC subjects that include the numeric owner and repository ids:
`repo:parth1234560@71459513/DustTrack-theProject@1410885009:ref:refs/heads/dusttrack-eks-deployment` (read from CloudTrail; ids
confirmed with the GitHub API). The role trusted only the name form `repo:parth1234560/DustTrack-theProject:...`, so IAM denied all
22 sign-in attempts of the three build jobs.

**Fix.** Terraform (`modules/cicd`, commit `c064839`): the trust now accepts **only** the id-pinned subjects for the same scope (branches
`dusttrack-eks-deployment`, `main`; environment `eks-dev`). The ids bind the trust to this exact repository even if its name were
re-registered by someone else. Plan and apply: *0 added, 1 changed (`assume_role_policy` only), 0 destroyed*; role ARN, creation date
and permissions unchanged.

**Result.** Re-run of the same pipeline run: OIDC sign-in succeeded for the build jobs (`ref:` subject) and the deploy job
(`environment:eks-dev` subject); images `sha-33e87f2` built, scanned, pushed; rolling deploy, rollouts and smoke test passed; the live
application passed the end-to-end test afterwards (23/23).

| File | Contents |
| --- | --- |
| [2026-12-12-oidc-fix-and-ci-deploy.txt](2026-12-12-oidc-fix-and-ci-deploy.txt) | CloudTrail denied → succeeded, trust policy after the fix, every job and deploy step, image digests and ECR scan results, cluster and ALB state after the deploy |
| [08-github-actions-run.png](../../screenshots/08-github-actions-run.png) | screenshot of the run: every job green, re-run on `33e87f2`, 3m 51s, 3 artifacts (SBOMs) |
| [2026-12-12-post-deploy-e2e.txt](2026-12-12-post-deploy-e2e.txt) | Cognito sign-in, bad-credential/token rejection, roles, upload → AI assessment → review (23/23 PASS) |

Images deployed by CI (immutable tag `sha-33e87f2`):

| Repository | Digest | ECR scan on push |
| --- | --- | --- |
| `dusttrack-frontend` | `sha256:ec532e8af4b7aff72661f99cac63bcb9cc698bd8197bc30df7881e5e9cf98322` | no findings |
| `dusttrack-backend` | `sha256:a07ae91ccdd86ac6d7b9542ab43a97832b0024034951862b0cf3c748c125667b` | 5 HIGH, 2 MEDIUM (Debian base packages, as recorded for 1.4.0 with no fix available; the CI gate blocks fixable CRITICAL) |
| `dusttrack-ai` | `sha256:2e0b5aebd2291ebc9f0eb000a77acc0a27bf6c828226162f6f220dcd3e9ee2bb` | 5 HIGH, 2 MEDIUM (same) |

Not yet shown in CI: the automatic rollback path (the smoke test passed, so the step was correctly skipped). The same
`kubectl rollout undo` is recorded by hand in [10-rollback](../10-rollback/2026-12-11-redeploy-failed-deploy-rollback.txt).
