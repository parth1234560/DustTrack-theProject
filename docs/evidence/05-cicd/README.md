# 05-cicd

No CI/CD deploy run against the live cluster has been recorded yet.

The pipeline's test, security and build jobs run on every push (see the Actions tab: workflows **CI/CD** and **Infrastructure**).
The deploy job needs the repository variables listed in [LIVE_DEPLOYMENT_REPORT.md section 7](../../LIVE_DEPLOYMENT_REPORT.md#7-steps-that-remain-manual).
After a run, save its summary (image digests, SBOM artifacts, deployment report) here.
