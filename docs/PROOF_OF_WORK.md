# DustTrack: proof of work

**UC07, Microservice Deployment on Amazon EKS** · Region: ap-south-1 (Mumbai) · Live state checked on 14 December 2026

## 1. The project in one minute

Road dust is judged by eye, so cleaning crews have no fair way to decide which road comes first.

With DustTrack, an **inspector** uploads a road photo and an AI model describes the visible dust. A fixed rule turns that into a **cleaning priority from 0 to 100**, and a **supervisor** confirms or corrects it. The AI only assists: a photo cannot measure air quality (PM2.5).

| What was built | |
| --- | --- |
| Application | 3 microservices (frontend, backend, AI service) plus Ollama, which runs the AI model |
| Platform | Amazon EKS 1.36, 2 worker nodes in 2 Availability Zones (AZs) |
| Infrastructure as code | Terraform: 15 modules, 169 resources, created and destroyed from GitHub Actions |
| Delivery | GitHub Actions builds and scans; Argo CD deploys from Git |

| Inspector: photo result | Supervisor: dashboard |
| --- | --- |
| ![Inspector result](screenshots/02-inspector-result.png) | ![Supervisor dashboard](screenshots/04-supervisor-dashboard.png) |

## 2. Architecture

```mermaid
flowchart LR
  user([Browser]) -->|HTTPS| alb[WAF + Load Balancer] --> fe
  subgraph eks[Amazon EKS, 2 AZs]
    fe[Frontend<br/>React + Nginx] --> be[Backend<br/>FastAPI] --> ai[AI service<br/>FastAPI] --> ol[Ollama<br/>Qwen2.5-VL]
    argo[Argo CD]
  end
  be --> rds[(RDS PostgreSQL<br/>Multi-AZ)]
  be --> efs[(EFS photos)]
  ai --> efs
  be --> cog[Cognito sign-in]
  dev([git push]) --> gha[GitHub Actions] --> ecr[(ECR images)]
  gha -->|new image tag| git[(Git)] --> argo
```

**One photo, step by step:**

1. The browser sends the photo through the firewall and load balancer to the frontend, which passes it to the backend.
2. The backend checks the user and the image, saves the photo on EFS and replies at once. The user does not wait for the AI.
3. The AI service reads the photo and asks Ollama for an assessment (about 2–3 minutes on CPU).
4. The backend checks the answer, calculates the priority and stores it in RDS. The page shows it automatically.

**Why separate the backend and the AI service?** The backend answers many quick requests, while one AI assessment takes minutes of CPU. Kept apart, a slow or failed AI never blocks sign-in or the dashboard.

**What the AI may and may not do:** it only rates visible dust as LOW, MEDIUM or HIGH. Its answer must match a fixed format, and any air-quality claim is removed. If it fails, the inspection is marked FAILED and can be retried; we never show an invented result.

**The priority is our own rule, not the AI:**

| Part of the score | Points |
| --- | --- |
| Severity (the supervisor's decision replaces the AI's) | LOW 10, MEDIUM 35, HIGH 60 |
| Low AI confidence without a review | Severity points × 0.75 |
| Road type | Local 5, collector 15, arterial 25 |
| Waiting time | +2 per day, up to 15 |

A score of 65 or more is HIGH priority, and 35 or more is MEDIUM. Example: HIGH dust on an arterial road = 60 + 25 = **85**.

## 3. Why this service and not another

### Compute and delivery

| Used | Considered | Why we chose it | Trade-off we accept |
| --- | --- | --- | --- |
| **Amazon EKS** | ECS, EC2, Lambda | The brief asks for Kubernetes. Self-healing, scaling and rolling updates are built in. Lambda does not suit a model that must stay in memory | About USD 73/month for the control plane, and harder to learn than ECS |
| **Managed EC2 nodes** | Fargate | Ollama needs an EBS disk, and the logging agents run on every node. Fargate supports neither | We pay for idle capacity |
| **Terraform** | CloudFormation, console | One tool for AWS, Helm and Kubernetes; `plan` shows every change first | The state file must be protected |
| **GitHub Actions** | Jenkins, CodePipeline | No server to run, and it signs in to AWS without stored keys | The cluster API must be reachable from GitHub |
| **Argo CD + Helm** | `kubectl apply` from CI | Git is the single source of truth. CI gets read-only cluster access | Extra memory, and up to 60 s delay |
| **Amazon ECR** | Docker Hub | Private, uses IAM, scans every image | Tied to AWS |

### Data and AI

| Used | Considered | Why we chose it | Trade-off we accept |
| --- | --- | --- | --- |
| **RDS PostgreSQL, Multi-AZ** | SQLite, DynamoDB, Aurora | Our data is relational. A standby copy takes over if the main one fails, and several backends can run together | About USD 36/month |
| **EFS** for photos | S3, EBS | Pods in different AZs read the same files; an EBS disk belongs to one AZ | S3 is cheaper at scale but needs code changes |
| **EBS** for the AI model | EFS | Fast local disk for a 3.2 GB model | Ties Ollama to one AZ |
| **Ollama + Qwen2.5-VL** | Bedrock, OpenAI | Photos stay in our cluster, with no fee per request | Slow without a GPU |

### Security and monitoring

| Used | Considered | Why we chose it | Trade-off we accept |
| --- | --- | --- | --- |
| **ALB + AWS WAF** | NLB | Understands HTTP, handles HTTPS and supports WAF | Created by Kubernetes, so it must be deleted before Terraform runs |
| **Cognito** | Our own login system | AWS stores the passwords and issues the tokens | Tied to AWS |
| **Secrets Manager** | Secrets in Git, Parameter Store | Encrypted, kept out of Git, and RDS rotates its master password there | One more controller to run |
| **CloudWatch + SNS** | Prometheus + Grafana | Managed, with e-mail alarms and no extra servers | Less flexible queries |

## 4. Security

- **No AWS keys in GitHub:** the pipeline uses short-lived sign-in (OIDC). A scan of the full Git history found no credentials.
- **One public entry point:** only the load balancer faces the internet. Nodes and database are in private subnets.
- **Pods blocked by default:** the only path is frontend → backend → AI service → Ollama. In the test, 3 allowed paths worked and 5 forbidden paths were blocked.
- **Least privilege:** each controller has its own IAM role, and CI can only read the application's namespace.
- **Encrypted:** database, photos, disks and secrets at rest; HTTPS for users; TLS to the database.
- **Scanned on every release:** gitleaks and Trivy stop the pipeline on a leaked secret, and Trivy on a fixable critical vulnerability. Checkov reviews the infrastructure code.

## 5. CI/CD and monitoring

**What happens after a `git push`:**

1. GitHub Actions checks the frontend build, Helm chart and Terraform, and scans for secrets.
2. It builds 3 images, scans them and pushes them to ECR. Each tag is the commit number and can never be overwritten.
3. It writes the new tag to Git. **Argo CD** sees it within about 60 seconds and starts a rolling update.
4. A new pod must be healthy before an old one is removed, so users are not interrupted.
5. The pipeline tests the live site. If that fails, it reverts the release in Git and Argo CD brings back the old version.

**Four workflows:** CI/CD, Infrastructure (check, create, destroy), Rollback and HPA test.

**Monitoring:** a CloudWatch dashboard, container logs and **11 alarms** that e-mail us through SNS. They cover node CPU and memory, failed nodes, container restarts, Ollama not running, and database CPU, storage and connections. CloudTrail records every change made in AWS.

## 6. Proof that it works

During the first four tests below, a probe called the live site every 0.5 seconds.

| Test | Result | Evidence |
| --- | --- | --- |
| Rolling update | 18 of 18 requests succeeded | [log](https://github.com/parth1234560/DustTrack-theProject/blob/ee2b91b/docs/evidence/09-rolling-update/2026-12-11-redeploy-rolling-update-rollback.txt) |
| Rollback | 42 of 42 requests succeeded | [log](https://github.com/parth1234560/DustTrack-theProject/blob/ee2b91b/docs/evidence/09-rolling-update/2026-12-11-redeploy-rolling-update-rollback.txt) |
| Self-healing (pod deleted) | Replaced automatically; 17 of 17 requests succeeded | [log](https://github.com/parth1234560/DustTrack-theProject/blob/ee2b91b/docs/evidence/11-self-healing/2026-12-11-redeploy-self-healing.txt) |
| Broken release | Old pods kept serving; 66 of 68 requests succeeded. The other 2 got no reply, cause not proven | [log](https://github.com/parth1234560/DustTrack-theProject/blob/ee2b91b/docs/evidence/10-rollback/2026-12-11-redeploy-failed-deploy-rollback.txt) |
| Autoscaling (HPA) | Frontend 2 → 5 → 2 pods | [log](https://github.com/parth1234560/DustTrack-theProject/blob/ee2b91b/docs/evidence/08-hpa/2026-12-11-redeploy-hpa-scaling.txt) |
| Upload to AI result | 22 of 22 checks passed | [log](https://github.com/parth1234560/DustTrack-theProject/blob/ee2b91b/docs/evidence/14-live-redeployment/2026-12-11-e2e-cognito-upload-ai.txt) |
| Network isolation | 3 allowed, 5 blocked, as designed | [log](https://github.com/parth1234560/DustTrack-theProject/blob/ee2b91b/docs/evidence/06-security/2026-12-11-redeploy-networkpolicy-test.txt) |
| Destroy from GitHub Actions | Succeeded on 14 December, about 24 minutes | [run](https://github.com/parth1234560/DustTrack-theProject/actions/runs/49197316253) |
| Create from GitHub Actions | Succeeded on 14 December on the second run (section 7) | [run](https://github.com/parth1234560/DustTrack-theProject/actions/runs/49202241677) |

The tests from 11 December ran before the database moved from SQLite to RDS.

## 7. Real problems we solved

| Problem | Cause | Fix |
| --- | --- | --- |
| Destroy left the platform half deleted | A script was not executable on Linux and its error was hidden, so the load balancer was never removed | The script now deletes the app first and stops if the load balancer remains |
| AWS could not create the database | Not enough capacity for a Multi-AZ database in our two AZs | Added a database subnet in a third AZ |
| Alarm e-mails never arrived | CloudWatch could not use the default SNS encryption key | Switched to our own KMS key with the right permission |
| First photo after a restart timed out | The model was loaded only on the first request | The model now loads at start-up, before the pod accepts traffic |

## 8. AWS Well-Architected

| Pillar | What we did |
| --- | --- |
| Operational excellence | Everything is code; create, release, roll back and destroy from GitHub |
| Security | No stored keys, private network, encryption, least privilege, scanning |
| Reliability | 2 AZs, at least 2 pods per app service, Multi-AZ database, self-healing |
| Performance efficiency | Autoscaling on CPU; AI work runs in the background |
| Cost optimisation | One NAT gateway, small nodes, budget alerts, destroyed when not needed |
| Sustainability | Small compressed model, and nothing left running when unused |

## 9. Cost

| Period | Estimate (list price, before tax) |
| --- | --- |
| Per hour | about USD 0.52 |
| 8-hour demo day | about USD 4 |
| Always on, per month | about USD 380 |

The worker nodes, EKS control plane and NAT gateway cost the most. An idle cluster costs almost the same as a busy one, so **we destroy it when it is not needed**. A USD 50 monthly budget sends e-mail alerts.

## 10. Known limits, and what production would need

| Limit today | Production fix |
| --- | --- |
| One Ollama pod: if it stops, AI assessments wait, but the rest of the app works | GPU nodes and several replicas, or a managed model |
| One NAT gateway, to save about USD 41/month | One per AZ |
| Adding nodes is manual. In the 14 December HPA test, pods grew from 2 to 3 and the rest waited because both nodes were full | Cluster Autoscaler or Karpenter |
| Self-signed certificate, so browsers show a warning | A domain with an AWS-issued certificate |
| Database failover is configured but not tested | A planned failover test |
| No automated unit tests on this branch; CI runs build, security and smoke checks | Add unit and integration tests back to the pipeline |

## 11. How to run it

**Create or destroy:** GitHub → Actions → Infrastructure → Run workflow.

| Action | Confirmation text | Time |
| --- | --- | --- |
| `create` | `create dusttrack-dev` | about 30 minutes, then about 10 for the app release |
| `destroy` | `destroy dusttrack-dev` | about 25 minutes |

GitHub needs these settings: variables `AWS_TERRAFORM_ROLE_ARN`, `AWS_DEPLOY_ROLE_ARN`, `EKS_CLUSTER_NAME` and `EKS_DEPLOY_ENABLED`; secrets `ALARM_EMAIL` and `DEMO_PASSWORDS`; environments `infra-create`, `infra-destroy` and `eks-dev`. The state bucket and the Terraform role come from `infra/bootstrap`, which is applied once and never destroyed.

**Connect and look around:**

```bash
aws eks update-kubeconfig --name dusttrack-dev --region ap-south-1
kubectl get nodes -L topology.kubernetes.io/zone          # 2 nodes, 2 AZs
kubectl -n dusttrack get deploy,pods,hpa,ingress          # the app and its public address
kubectl -n argocd get application dusttrack               # Synced and Healthy
kubectl -n argocd port-forward svc/argocd-server 8080:443 # Argo CD at https://localhost:8080
```

**Show the main features live:**

| Feature | Command or action |
| --- | --- |
| Self-healing | `kubectl -n dusttrack delete pod <frontend-pod>`, then watch a new one start |
| Autoscaling | Actions → HPA test |
| Rolling update | Push a small change and watch Argo CD |
| Quick rollback | `kubectl -n dusttrack rollout undo deploy/frontend`. Argo CD shows OutOfSync until you sync |
| Permanent rollback | Actions → Rollback |

**If something breaks:**

| Symptom | First check |
| --- | --- |
| Pod keeps restarting | `kubectl -n dusttrack logs <pod> --previous` |
| `ImagePullBackOff` | Is the tag in ECR? Run CI/CD again |
| Pods `Pending` | Nodes are full: `kubectl -n dusttrack describe pod <pod>` |
| AI assessment fails | Is the Ollama pod ready? Then press Retry in the app |
| `no such host` from kubectl | The cluster was rebuilt: run `update-kubeconfig` again |

## 12. Main API routes

All routes start with `/api`. Every route except health and sign-in needs a Cognito token.

| Route | Who | Purpose |
| --- | --- | --- |
| `GET /health` | Public | Backend, database and AI status |
| `POST /auth/login` | Public | Sign in |
| `GET /segments` | Both | List roads |
| `POST /segments` | Supervisor | Add a road |
| `POST /inspections/upload-url`, `PUT /uploads/{id}` | Inspector | Upload a photo |
| `POST /inspections` | Inspector | Start an assessment |
| `GET /inspections` | Both | List results (inspectors see only their own) |
| `POST /inspections/{id}/retry` | Both | Retry a failed assessment |
| `POST /inspections/{id}/review` | Supervisor | Confirm or change the severity |
| `GET /dashboard/stats` | Supervisor | Dashboard numbers |

## 13. Where things are

| Folder | Contents |
| --- | --- |
| `services/` | Frontend, backend and AI service code |
| `charts/dusttrack/` | Helm chart that Argo CD deploys |
| `infra/eks/`, `infra/environments/` | Terraform modules and settings per environment (dev is deployed; prod is only defined) |
| `infra/bootstrap/` | State bucket, Terraform role and GitHub sign-in |
| `.github/workflows/`, `scripts/` | Pipelines and helper scripts |
| [Test evidence](https://github.com/parth1234560/DustTrack-theProject/tree/ee2b91b/docs/evidence) | Raw output of every recorded test, kept in the Git history |
