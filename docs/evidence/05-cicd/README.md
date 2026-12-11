# 05-cicd

## Recorded so far

| Date (UTC) | Run | Commit | Result |
| --- | --- | --- | --- |
| 2026-12-11 16:13 | [CI/CD 48822173361](https://github.com/parth1234560/DustTrack-theProject/actions/runs/48822173361) | `485354f` (before the history rewrite) | Test ✅ · Security scans ✅ · Build skipped · Deploy skipped (no repository variables) |
| 2026-12-11 19:29 | [CI/CD 48858789236](https://github.com/parth1234560/DustTrack-theProject/actions/runs/48858789236) | `4b671b7` | Test ✅ · Security scans ✅ · Build skipped · Deploy skipped (variables set on the environment only) |
| 2026-12-11 19:29 | [Infrastructure 48858789103](https://github.com/parth1234560/DustTrack-theProject/actions/runs/48858789103) | `4b671b7` | Terraform fmt, validate, Checkov ✅ |

## Deploy permissions, checked before the first pipeline deploy

The pipeline deploys as the IAM role `dusttrack-dev-github-actions`, mapped to the Kubernetes group `dusttrack-deployers`
(`edit` in namespace `dusttrack` only). Checked on the live cluster on 2026-12-11:

* `kubectl auth can-i patch <kind> -n dusttrack --as=ci --as-group=dusttrack-deployers`: **yes** for deployments, services, ingresses,
  configmaps, HPAs, NetworkPolicies, PDBs, PVCs, ExternalSecrets and SecretStores. Before the fix it was **no** for ResourceQuota and
  LimitRange, which were then moved into Terraform.
* `kubectl apply --dry-run=server --as=ci --as-group=dusttrack-deployers -f rendered.yaml` (the exact manifest the pipeline renders,
  with tag `1.4.0`): all 34 objects accepted, exit 0.

## Still to record

The first build + deploy run, after the repository variables are set
(see [EKS_DEPLOYMENT.md §4](../../EKS_DEPLOYMENT.md#enable-the-cicd-pipeline)). Save its job summary (image digests, SBOM artifacts,
deployment report) here.
