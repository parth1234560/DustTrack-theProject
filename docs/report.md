# DustTrack: full project report

**UC07, Microservice Deployment on Amazon EKS** · Region: ap-south-1 (Mumbai) · Written from the code and the running system on 14 December 2026

This report explains every part of the project: what it is, how it works, why we chose it and where its limits are. For a short version, read [PROOF_OF_WORK.md](PROOF_OF_WORK.md).

## Contents

1. [The problem and the idea](#1-the-problem-and-the-idea)
2. [Architecture](#2-architecture)
3. [The application](#3-the-application)
4. [The AI part](#4-the-ai-part)
5. [The priority score](#5-the-priority-score)
6. [Database and storage](#6-database-and-storage)
7. [Docker images](#7-docker-images)
8. [AWS services, one by one](#8-aws-services-one-by-one)
9. [Network](#9-network)
10. [Kubernetes, object by object](#10-kubernetes-object-by-object)
11. [Terraform](#11-terraform)
12. [CI/CD with GitHub Actions](#12-cicd-with-github-actions)
13. [GitOps with Argo CD](#13-gitops-with-argo-cd)
14. [Security](#14-security)
15. [Monitoring](#15-monitoring)
16. [Why this and not that](#16-why-this-and-not-that)
17. [Tests and results](#17-tests-and-results)
18. [Problems we faced](#18-problems-we-faced)
19. [Cost](#19-cost)
20. [Known limits](#20-known-limits)
21. [How to run and demonstrate it](#21-how-to-run-and-demonstrate-it)
22. [Likely questions and answers](#22-likely-questions-and-answers)
23. [Glossary](#23-glossary)

---

## 1. The problem and the idea

Cities clean roads by habit or by complaint. Dust is judged by eye, so nobody can say fairly which road should be cleaned first.

DustTrack makes that decision visible:

1. An **inspector** takes a photo of a road and uploads it.
2. An **AI vision model** describes the visible dust and rates it LOW, MEDIUM or HIGH.
3. A **fixed rule** turns the rating, the road type and the waiting time into a priority from 0 to 100.
4. A **supervisor** sees all roads on a dashboard, and confirms or corrects the AI.

**What it does not do:** it does not measure air quality. A photo cannot show PM2.5 or AQI, so the system removes any such claim from the AI's answer. The AI assists; a person decides.

### At a glance

| Item | Value |
| --- | --- |
| Microservices | 3: frontend, backend, AI service. Ollama runs the model as a fourth workload |
| Cluster | Amazon EKS 1.36, 2 nodes in 2 Availability Zones (AZs) |
| Database | Amazon RDS for PostgreSQL 18.3, Multi-AZ |
| Infrastructure as code | Terraform: 15 modules, 169 resources |
| Delivery | GitHub Actions builds and scans; Argo CD deploys from Git |
| AI model | Qwen2.5-VL-3B, self-hosted |
| Cost | About USD 0.52 per hour, USD 383 per month if always on |

---

## 2. Architecture

```mermaid
flowchart TB
  user([Inspector / Supervisor]) -->|HTTPS 443| waf[AWS WAF] --> alb[Application Load Balancer]
  subgraph vpc[VPC 10.40.0.0/16]
    subgraph eks[EKS private subnets: namespace dusttrack]
      fe[frontend x2-6<br/>React + Nginx :8080]
      be[backend x2-4<br/>FastAPI :8000]
      ai[ai-service x2-4<br/>FastAPI :8001]
      ol[ollama x1<br/>Qwen2.5-VL :11434]
      fe --> be --> ai --> ol
    end
    rds[(RDS PostgreSQL<br/>primary + standby)]
    efs[(EFS: photos)]
    ebs[(EBS: model file)]
  end
  alb --> fe
  be -->|TLS 5432| rds
  be -->|write| efs
  ai -->|read only| efs
  ol --> ebs
  be -->|HTTPS| cog[Amazon Cognito]
```

```mermaid
flowchart LR
  dev([git push]) --> gha[GitHub Actions<br/>check, build, scan] --> ecr[(Amazon ECR)]
  gha -->|commit new image tag| git[(Git repository)]
  git -->|polled every 60 s| argo[Argo CD] -->|rolling update| eks[EKS]
  ecr -->|pull image| eks
  tf[Terraform] -->|creates| aws[All AWS resources + Argo CD]
```

There are three separate flows:

- **User traffic:** browser → firewall → load balancer → frontend → backend → AI.
- **Code delivery:** commit → build → ECR and Git → Argo CD → cluster.
- **Infrastructure:** Terraform creates everything in AWS, and installs Argo CD.

### The journey of one photo

| Step | What happens |
| --- | --- |
| 1 | The inspector signs in. The backend checks the password with Cognito and returns a Cognito token (JWT) |
| 2 | The browser shrinks a large photo, then asks for an upload slot: `POST /api/inspections/upload-url` |
| 3 | It sends the photo to `PUT /api/uploads/{id}`. The slot works once, for 15 minutes, and only for that user |
| 4 | The backend checks the file's real content and saves it on EFS |
| 5 | The browser calls `POST /api/inspections`. The backend stores a `PENDING` record and replies **202 Accepted** at once |
| 6 | In the background, the record becomes `PROCESSING` and the backend calls the AI service |
| 7 | The AI service reads the photo from EFS and asks Ollama. This takes about 2–3 minutes on CPU |
| 8 | The answer is checked and stored in RDS, and the record becomes `COMPLETED` |
| 9 | The browser asks for the result every 2 seconds, for up to 6 minutes, and shows it |
| 10 | The supervisor reviews it on the dashboard |

---

## 3. The application

### 3.1 Frontend (`services/frontend`)

| Item | Detail |
| --- | --- |
| Built with | React 19.3, Vite 8.4, plain CSS |
| Served by | Nginx 1.29 (unprivileged image), port 8080 |
| Screens | Login, inspector dashboard, supervisor dashboard, road manager, inspection detail |
| Pods | 2 to 6 |

Nginx does two jobs. It serves the built files, and it forwards `/api/*` to the backend. The browser therefore talks to one address only, so no cross-origin (CORS) setup is needed, and the AI service cannot be reached from outside.

Nginx also adds security headers: a content security policy, no framing, and no content-type guessing. Built assets are cached for a year because their file names change with every build; the HTML page is not cached.

### 3.2 Backend (`services/backend`)

| Item | Detail |
| --- | --- |
| Built with | Python 3.13, FastAPI, Uvicorn, psycopg 3 (PostgreSQL), PyJWT, Pillow |
| Port | 8000, inside the cluster only |
| Pods | 2 to 4 |

It handles sign-in, roles, roads, uploads, inspections, reviews, priority and dashboard numbers.

| Folder | Job |
| --- | --- |
| `routes/` | API addresses |
| `services/` | Business logic: inspections, priority, image checks, Cognito, AI client |
| `repositories/` | All SQL, kept in one place |
| `schemas/`, `models/` | Shape of requests, responses and records |
| `core/` | Settings, security, errors, logging |
| `dbsetup.py` | Creates the database role and tables before a release |

**Image checks.** The file name is never trusted. The backend checks, in order:

1. The file is not empty and is at most 3.75 MB.
2. Its first bytes are those of a JPEG, PNG or WebP.
3. The real type matches the declared type.
4. The image can be read, and has at most 40 million pixels. This stops "decompression bombs".

The server also picks the storage name itself, so a user cannot choose a path.

**Inspection states.**

```mermaid
stateDiagram-v2
  [*] --> PENDING: submitted
  PENDING --> PROCESSING: work starts
  PROCESSING --> COMPLETED: valid AI answer
  PROCESSING --> FAILED: AI error or timeout
  FAILED --> PENDING: user presses Retry
```

If a pod stops in the middle of its work, the record would stay in `PROCESSING` for ever. A clean-up step marks records older than 5 minutes as `FAILED`, so the user can retry.

### 3.3 AI service (`services/ai-service`)

| Item | Detail |
| --- | --- |
| Built with | Python 3.13, FastAPI, httpx, Pillow |
| Port | 8001, inside the cluster only |
| Pods | 2 to 4 |

It prepares the photo and the prompt, calls Ollama, and checks the answer. It has no model inside, so its image stays small and it starts fast. Only the backend can call it: a NetworkPolicy blocks other pods, and each call carries an internal token.

### 3.4 Ollama

Ollama is the program that runs the AI model. We use the official image `ollama/ollama:0.40.21` without changes. It runs as one pod, on port 11434, and only the AI service may call it.

### 3.5 Who can do what

| Action | Inspector | Supervisor |
| --- | --- | --- |
| View roads | Yes | Yes |
| Add a road | No | Yes |
| Upload a photo and submit an inspection | Yes | No |
| See inspections | Only their own | All |
| Retry a failed inspection | Their own | Yes |
| Review or change a severity | No | Yes |
| Dashboard numbers | No | Yes |

The backend enforces these rules, not only the screen. Asking for someone else's inspection returns 404, not 403, so the reply does not reveal that it exists.

### 3.6 API

All routes start with `/api`.

| Method and route | Who | Purpose |
| --- | --- | --- |
| `GET /health` | Public | Backend, database and AI status |
| `POST /auth/login` | Public | Sign in |
| `GET /auth/me` | Both | Who am I |
| `GET /segments` and `GET /segments/{id}` | Both | List roads, or read one |
| `POST /segments` | Supervisor | Add a road |
| `POST /inspections/upload-url` | Inspector | Get an upload slot |
| `PUT /uploads/{id}` | Inspector | Send the photo |
| `POST /inspections` | Inspector | Start an assessment (replies 202) |
| `GET /inspections` and `GET /inspections/{id}` | Both | List results, or read one |
| `GET /inspections/{id}/image` | Both | Show the photo |
| `POST /inspections/{id}/retry` | Both | Retry a failed assessment |
| `POST /inspections/{id}/review` | Supervisor | Confirm or change the severity |
| `GET /dashboard/stats` | Supervisor | Dashboard numbers |

Common error codes: 401 not signed in, 403 wrong role, 404 not found, 409 wrong state, 410 upload slot expired, 413 too large, 415 not a valid image, 503 service unavailable.

### 3.7 Why three services

| Service | Work pattern | Main need |
| --- | --- | --- |
| Frontend | Many tiny requests | Almost no CPU |
| Backend | Many short requests | Database connections |
| AI service and Ollama | Few requests, minutes each | CPU and memory |

Because they are separate, each one scales, releases and fails on its own. If the AI is down, sign-in, roads, history and the dashboard still work.

---

## 4. The AI part

### 4.1 The model

| Item | Value |
| --- | --- |
| Model | Qwen2.5-VL-3B-Instruct, a vision-language model |
| Size | 3B class (about 3.8 billion parameters with the vision part) |
| Compression | Q4_K_M, about 4 bits per weight. The file is about 3.2 GB |
| Runs on | CPU, 2 threads |
| Best measured time | About 116 seconds per photo; normally 2–3 minutes |

**Why compressed (quantized)?** Uncompressed 16-bit weights would need more than 7 GB, and our nodes have 8 GB in total. The trade-off is a small loss of accuracy.

### 4.2 How an assessment is made

1. The photo is turned upright and shrunk to at most 640 pixels on its longest side.
2. A fixed prompt explains the severity scale and forbids air-quality claims.
3. Ollama must answer in a fixed JSON format. The temperature is 0, to keep answers as consistent as possible.
4. The model writes its **observations first and the severity last**. When it chose the severity first, it tended to guess LOW or MEDIUM and then justify it.
5. The answer is checked again in our code. If it is invalid, the model gets one chance to correct it.

Example of the format (illustrative values):

```json
{
  "road_visible": true,
  "observations": ["Thick dust along the left edge", "Loose soil near the shoulder"],
  "explanation": "A thick dust layer covers the road edge, which matches HIGH.",
  "severity": "HIGH",
  "assessment_confidence": "MEDIUM",
  "recommended_action": "Sweep the road edge and remove loose soil."
}
```

### 4.3 Safety rules

| Rule | How it is enforced |
| --- | --- |
| No PM2.5, PM10 or AQI claims | The prompt forbids them, and the code removes any sentence that contains them. If nothing else is left, the answer is rejected |
| No invented results | There is no backup provider and no fake answer. A failure is shown as `FAILED` with a reason |
| A person checks doubtful cases | Marked for review if the road is not visible, confidence is not HIGH, or severity is HIGH |
| Original answer kept | A supervisor's review is stored next to the AI's answer and never replaces it |

### 4.4 Time limits

Each outer limit is longer than the inner one, so the inner service reports the real error first.

| Limit | Seconds |
| --- | --- |
| AI service waiting for one Ollama reply | 240 |
| AI service total | 280 |
| Backend waiting for the AI service | 300 |
| Browser waiting for the result | 360 |

### 4.5 Model loading

- On first start, an init container downloads the model to an EBS disk. Later restarts reuse the file.
- The main container then loads the model into memory, and the pod becomes ready only after that. The first user therefore does not wait for loading.
- The model stays in memory permanently (`OLLAMA_KEEP_ALIVE=-1`).

---

## 5. The priority score

The priority is **our own rule, not AI**. Anyone can check it by hand, and the API returns the points for each part.

| Part | Points |
| --- | --- |
| Severity | LOW 10, MEDIUM 35, HIGH 60 |
| Low AI confidence, not yet reviewed | Severity points × 0.75 |
| Road type | Local 5, collector 15, arterial 25 |
| Waiting time | +2 per day, up to 15 |

| Score | Category |
| --- | --- |
| 65–100 | HIGH |
| 35–64 | MEDIUM |
| 0–34 | LOW |

**Examples**

| Case | Calculation | Result |
| --- | --- | --- |
| HIGH dust, arterial road, today | 60 + 25 + 0 | 85, HIGH |
| HIGH dust, low confidence, local road, 3 days | 45 + 5 + 6 | 56, MEDIUM |
| LOW dust, arterial road, 10 days | 10 + 25 + 15 | 50, MEDIUM |

If the supervisor has reviewed the photo, their severity is used instead of the AI's. The score is calculated each time it is read, so the waiting time is always current.

---

## 6. Database and storage

### 6.1 Amazon RDS for PostgreSQL

| Setting | Value |
| --- | --- |
| Version and size | PostgreSQL 18.3, `db.t4g.micro` |
| High availability | Multi-AZ: the primary is in ap-south-1c, the standby in ap-south-1b |
| Storage | 20 GB gp3, grows by itself up to 50 GB, encrypted |
| Backups | Automatic, kept 7 days, with restore to a point in time |
| Access | Private. Only the cluster nodes can connect, on port 5432 |
| Encryption in transit | Required by the server. The app also checks the certificate and host name (`verify-full`) |

| Table | What it stores |
| --- | --- |
| `users` | Cognito user id, name and role. No password |
| `segments` | Roads: name, ward, type, length, location |
| `uploads` | Upload slots: owner, type, size, checksum, expiry |
| `inspections` | Status, notes, AI assessment, review, times. AI and review details are JSONB |
| `schema_migrations` | Which one-time data moves have run |

```mermaid
erDiagram
  users ||--o{ uploads : owns
  users ||--o{ inspections : submits
  segments ||--o{ inspections : has
  uploads ||--o| inspections : "used once by"
```

**Two database users.** The RDS master user is used only to set up the database; RDS creates its password and rotates it. The application uses `dusttrack_app`, which is not an administrator.

**The `db-setup` Job** runs before each release. It creates the role, the database and the tables if they are missing. It is safe to run again.

**Why we moved from SQLite.** At first the data was in an SQLite file on one EBS disk. Only one backend pod could use it, so the API stopped briefly during every release. With RDS, several backend pods share the data and releases have no such gap.

### 6.2 Where each kind of data lives

| Data | Storage | Why |
| --- | --- | --- |
| Roads, inspections, reviews | RDS PostgreSQL | Related records, transactions, backups |
| Photos | Amazon EFS | Pods in different AZs need the same files |
| AI model | Amazon EBS, 20 GB gp3 | Fast disk, used by one pod |
| Container images | Amazon ECR | Private registry, scanning |
| Secrets | AWS Secrets Manager | Encrypted, never in Git |
| Terraform state, audit logs | Amazon S3 | Versioned, encrypted |

---

## 7. Docker images

We build three images. Ollama uses the official one.

| Practice | Why |
| --- | --- |
| **Multi-stage build** | Build tools stay in the first stage, so the final image is smaller |
| **Non-root user** (10001 for Python, 101 for Nginx) | A break-in gets fewer rights |
| **Fixed package versions** | The same commit installs the same packages |
| **`pip` removed from the final Python images** | Fewer vulnerabilities, and nobody can install packages |
| **System updates during the build** | Picks up security fixes released after the base image |
| **Immutable tags `sha-<commit>`** | A tag always means the same code. We never use `latest` for our images |
| **Direct start command** | The app receives the stop signal and finishes open requests |

---

## 8. AWS services, one by one

| Service | What it does here | Key settings |
| --- | --- | --- |
| **EKS** | Runs Kubernetes; AWS manages the control plane | 1.36, secrets encrypted, audit logs on |
| **EC2 (managed node group)** | The machines that run our pods | 2 × `m7i-flex.large` (2 vCPU, 8 GB), minimum 2, maximum 3, 50 GB encrypted disk |
| **VPC** | Our private network | 10.40.0.0/16 |
| **NAT gateway** | Lets private nodes reach the internet, but not the reverse | One, in ap-south-1a |
| **Application Load Balancer (ALB)** | The only public entrance | HTTPS with TLS 1.2 and 1.3; HTTP redirects to HTTPS |
| **WAF** | Firewall for web requests | 4 rules, see [Security](#14-security) |
| **ACM** | Holds the HTTPS certificate | Self-signed, because we have no domain |
| **RDS** | Application database | PostgreSQL 18.3, Multi-AZ |
| **EFS** | Shared photo storage | Encrypted; files not used for 30 days move to a cheaper class |
| **EBS** | Disk for the AI model and the nodes | gp3, encrypted |
| **ECR** | Stores our images | 3 repositories, immutable tags, scan on push, keeps the last 20 |
| **Cognito** | Users, passwords and tokens | No public sign-up, passwords of at least 14 characters, optional MFA |
| **Secrets Manager** | Stores secrets | Encrypted with our KMS key |
| **KMS** | Encryption keys | 2 of our own keys, rotated automatically |
| **IAM and OIDC** | Who may do what | Temporary credentials for GitHub and for pods |
| **CloudWatch** | Metrics, logs, dashboard, alarms | 11 alarms; container, flow and WAF logs kept 7 days |
| **SNS** | Sends alarm e-mails | Encrypted topic |
| **CloudTrail** | Records AWS API activity (who did what) | All regions, with tamper checks |
| **Budgets** | Warns about spending | USD 50 per month; mails at 50, 80 and 100 %, and when the forecast passes 100 % |
| **S3** | Terraform state and audit logs | Private, versioned, encrypted |

---

## 9. Network

| Subnet | Range | AZ | What is inside |
| --- | --- | --- | --- |
| Public | 10.40.200.0/24 | 1a | ALB, NAT gateway |
| Public | 10.40.201.0/24 | 1b | ALB |
| Private | 10.40.0.0/20 | 1a | Node 1, EFS access point |
| Private | 10.40.16.0/20 | 1b | Node 2, EFS access point, RDS standby |
| Database only | 10.40.212.0/24 | 1c | RDS primary |

- **Why public and private subnets?** Only the load balancer must face the internet. Nodes and the database have no public address.
- **Why large private subnets?** With the AWS network plug-in every pod gets a real VPC address, so pods use many addresses.
- **Why a third AZ for the database?** AWS had no capacity for our Multi-AZ database in the first two. This subnet has no route to the internet.

### What may talk to what inside the cluster

Everything is blocked first (default deny). Then 11 policies open only what is needed, for 13 in total.

| From | To | Port |
| --- | --- | --- |
| Anyone (in practice the load balancer) | frontend | 8080 |
| frontend | backend | 8000 |
| backend | ai-service | 8001 |
| ai-service | ollama | 11434 |
| backend and db-setup | RDS | 5432 |
| backend | Cognito (internet, HTTPS) | 443 |
| ollama | Internet, to download the model | 443 |
| All pods | Cluster DNS | 53 |

Every other path is blocked. For example, the frontend cannot reach Ollama, and the AI service cannot reach the internet.

---

## 10. Kubernetes, object by object

All application objects are in the namespace `dusttrack` and come from the Helm chart [charts/dusttrack](../charts/dusttrack/). The namespace and its limits come from Terraform.

### 10.1 Deployments

| Deployment | Pods | CPU request / limit | Memory request / limit | Update method |
| --- | --- | --- | --- | --- |
| frontend | 2–6 | 50m / 500m | 64 Mi / 128 Mi | Rolling |
| backend | 2–4 | 250m / 1 | 256 Mi / 512 Mi | Rolling |
| ai-service | 2–4 | 100m / 500m | 128 Mi / 512 Mi | Rolling |
| ollama | 1 | 500m / 2 | 5 Gi / 7 Gi | Recreate |

- A **request** is what Kubernetes reserves. A **limit** is the most a container may use.
- **Rolling update:** `maxSurge 1`, `maxUnavailable 0`. One new pod starts, becomes healthy, and only then an old one stops.
- **Recreate** for Ollama: its disk can attach to one node only, so the old pod must stop first.

### 10.2 Health checks

| Probe | Question | If it fails |
| --- | --- | --- |
| Startup | Has it finished starting? | Kubernetes keeps waiting, up to a limit |
| Readiness | Can it take requests now? | The pod gets no traffic |
| Liveness | Is it still alive? | The container is restarted |

| Workload | Readiness means |
| --- | --- |
| frontend | Nginx answers `/healthz` |
| backend | The app runs and the database answers |
| ai-service | Ollama is reachable and the model is present |
| ollama | The model is loaded in memory |

The ALB has its own check. A new frontend pod counts as ready only when the **ALB** also sees it as healthy (a readiness gate).

### 10.3 Other objects

| Object | What it does here |
| --- | --- |
| **Service** (4, all ClusterIP) | A fixed internal name for each workload. None is public |
| **Ingress** (1) | Makes the AWS Load Balancer Controller create the ALB |
| **HorizontalPodAutoscaler** (3) | Adds pods above 60 % CPU of the request, and removes one per minute after 2 quiet minutes |
| **PodDisruptionBudget** (3) | Keeps at least 1 pod running while a node is drained |
| **Topology spread** | Places copies on different nodes and AZs. Strict per node for frontend and ai-service, a preference for backend |
| **NetworkPolicy** (13) | The traffic rules in section 9 |
| **ConfigMap** | Settings that are not secret |
| **ExternalSecret** (2) | Copies secrets from Secrets Manager into Kubernetes |
| **PersistentVolumeClaim** (2) | `dusttrack-uploads` on EFS and `ollama-models` on EBS |
| **Job** `db-setup` | Prepares the database before the release |
| **ResourceQuota** | Limits the namespace: 25 pods, 4 CPU and 12 GiB requested, no extra load balancers |
| **LimitRange** | Default CPU and memory for containers that set none |

### 10.4 Cluster add-ons

| Add-on | Purpose |
| --- | --- |
| VPC CNI | Pod networking, and enforces NetworkPolicies |
| CoreDNS | Names inside the cluster |
| kube-proxy | Routes Service traffic |
| metrics-server | CPU numbers for the autoscaler |
| EBS and EFS CSI drivers | Create and attach disks |
| EKS Pod Identity Agent | Installed; our controllers use IRSA instead |
| CloudWatch Observability | Sends metrics and logs to CloudWatch |
| AWS Load Balancer Controller 3.7.1 | Creates the ALB from the Ingress |
| External Secrets 2.15.0 | Copies secrets from Secrets Manager |
| Argo CD 3.6.6 | Deploys the application from Git |

---

## 11. Terraform

Terraform describes the platform as code. `terraform plan` shows a change before it happens, and the same code can build the platform again from zero.

### 11.1 The 15 modules

| Module | Resources | What it creates |
| --- | --- | --- |
| `network` | 25 | VPC, subnets, NAT gateway, routes, flow logs |
| `cluster` | 62 | EKS, node group, 8 add-ons, security groups, pod IAM roles |
| `platform` | 10 | Namespace, quotas, storage classes, two controllers, CI access |
| `gitops` | 2 | Argo CD and its application |
| `database` | 10 | RDS, subnet group, security group, settings, 3 alarms |
| `storage` | 5 | EFS and its access points |
| `ecr` | 6 | 3 image repositories and clean-up rules |
| `cognito` | 10 | User pool, app client, 2 groups, demo users |
| `secrets` | 5 | Random passwords and the application secret |
| `kms` | 2 | Data encryption key |
| `tls` | 3 | Self-signed certificate in ACM |
| `waf` | 3 | Firewall rules and logging |
| `monitoring` | 15 | Log groups, dashboard, SNS topic, 8 alarms |
| `governance` | 9 | CloudTrail, its bucket, budget |
| `cicd` | 2 | IAM role for GitHub Actions |
| **Total** | **169** | |

### 11.2 State

Terraform remembers what it built in a **state file**. Ours is in S3:

- **Encrypted**, because the state contains secrets.
- **Versioned**, so an old copy can be restored.
- **Locked**, so two people cannot apply at once. S3 does this itself, so no DynamoDB table is needed.

### 11.3 Bootstrap

`infra/bootstrap` creates the state bucket, the Terraform role and the GitHub sign-in provider. It is applied once by hand and never destroyed, because the create and destroy workflows depend on it.

### 11.4 Environments

| | dev | prod |
| --- | --- | --- |
| Status | Running | Defined only, never deployed |
| AZs | 2, plus one database-only subnet | 3 |
| NAT gateways | 1 | 3 |
| Nodes | 2, up to 3 | 3, up to 6 |
| Network | 10.40.0.0/16 | 10.50.0.0/16 |
| Deploys from branch | `dusttrack-eks-deployment` | `main` |

Both use the same modules. Prod reuses dev's images, so what was tested is what would run.

---

## 12. CI/CD with GitHub Actions

### 12.1 What happens after a push

Changes that touch only documentation or Terraform files do not start this pipeline.

| Stage | What it does | Can it stop the release? |
| --- | --- | --- |
| 1. Validate | Builds the frontend, checks the Helm chart and the Kubernetes files | Yes |
| 2. Terraform | Format and validity checks | Yes |
| 3. Secret scan | gitleaks on the whole Git history, Trivy on the files | Yes |
| 4. Other scans | Package, Dockerfile and Kubernetes checks (Trivy, Checkov) | No, report only |
| 5. Build | Builds 3 images | Yes |
| 6. Image scan | Trivy looks for **critical vulnerabilities that have a fix** | Yes |
| 7. Publish | Creates a parts list (SBOM) and pushes to ECR as `sha-<commit>` | Yes |
| 8. Release | Commits the new tag to `values-dev.yaml` | Yes |
| 9. Verify | Waits for Argo CD, then tests the live site | On failure, it **reverts the release commit** and Argo CD restores the old version |

### 12.2 The four workflows

| Workflow | When it runs | Purpose |
| --- | --- | --- |
| **CI/CD** (`pipeline.yml`) | On push or pull request | Build, scan, release. A pull request only runs the checks |
| **Infrastructure** (`infra.yml`) | By hand; checks also run on push | Check, create or destroy the platform |
| **Rollback** (`rollback.yml`) | By hand | List old versions, or go back to one |
| **HPA test** (`hpa-test.yml`) | By hand | Load the pods to show autoscaling |

### 12.3 Safety features

- **No AWS keys in GitHub.** GitHub proves its identity with a short-lived token (OIDC), and AWS gives temporary credentials to this repository only.
- **Two roles.** The release role can push images and look at the cluster. Only the Infrastructure workflow can use the Terraform role.
- **Typed confirmation.** Create and destroy need an exact text, such as `destroy dusttrack-dev`.
- **The create workflow refuses to delete.** It stops if the plan would destroy or replace something.
- **Actions are pinned** to exact commits, so a changed action cannot enter unnoticed.

---

## 13. GitOps with Argo CD

**GitOps** means Git holds the desired state, and a tool inside the cluster makes reality match it.

**Before:** the pipeline ran `kubectl apply`, so it needed write access to the cluster.
**Now:** the pipeline only commits an image tag. Argo CD sees the commit and applies it. The pipeline has read-only access, plus permission to run the HPA test.

| Setting | Value | Why |
| --- | --- | --- |
| Checks Git | Every 60 seconds | Works without a public webhook |
| Automatic sync | On | A commit is enough to deploy |
| Prune | On | Objects removed from Git are removed from the cluster |
| Self-heal | **Off** | So that `kubectl rollout undo` can be demonstrated; with it on, Argo CD would undo that at once |
| Retry | 5 times, with the newest commit | A fix in Git is picked up during a retry |
| Project limits | One repository, one namespace | It cannot change quotas, roles or other namespaces |
| Web page | Port-forward only | Not exposed to the internet |

| Status | Meaning |
| --- | --- |
| Synced | The cluster matches Git |
| OutOfSync | Someone changed the cluster, or Git has a new commit |
| Healthy | All objects work |
| Progressing | Waiting for something to become ready |

Argo CD is set up fully by Terraform. Nothing is configured by hand in its web page.

### Two ways to roll back

| | `kubectl rollout undo` | Rollback workflow |
| --- | --- | --- |
| Speed | Seconds | A few minutes |
| Changes Git? | No, so Argo CD shows OutOfSync | Yes |
| Lasts? | Only until the next sync | Yes, until the next release |
| Use it for | Emergency or demo | The normal way |

---

## 14. Security

The idea is several layers, so one mistake does not open everything.

| Layer | What protects it |
| --- | --- |
| **Edge** | WAF, HTTPS only, one public entrance |
| **Network** | Private subnets, security groups, default-deny NetworkPolicies |
| **Identity** | Cognito for people, IAM roles for pods, OIDC for GitHub |
| **Application** | Token check on every protected request, role checks, image checks |
| **Containers** | No extra Linux privileges, our images run as non-root |
| **Data** | Encrypted at rest; TLS to the load balancer and the database |
| **Supply chain** | Secret, package and image scans; immutable tags |
| **Audit** | CloudTrail, EKS audit logs, VPC flow logs, WAF logs |

### 14.1 WAF rules

| Rule | Blocks |
| --- | --- |
| IP reputation | Addresses known to AWS as bad |
| Known bad inputs | Requests that match known exploits |
| Common rule set | Typical web attacks. Photo uploads skip this rule, because it limits the body size |
| Rate limit | More than 2,000 requests in 5 minutes from one address |

### 14.2 How sign-in works

1. The user sends a name and password to the backend over HTTPS.
2. The backend asks Cognito to check them. Our database never stores the password.
3. Cognito returns a signed token that is valid for 8 hours.
4. On every protected request the backend checks the signature, issuer, audience and expiry.
5. The role comes from the user's Cognito group: `inspector` or `supervisor`.

A wrong name and a wrong password give the same message, so nobody can find out which names exist.

### 14.3 How a secret reaches a pod

Terraform creates random values → Secrets Manager stores them, encrypted → External Secrets copies them into the namespace → the pod reads them as environment variables. They are never in Git or in an image.

### 14.4 IAM roles for pods (IRSA)

Each controller has its own AWS role, so the storage driver cannot read secrets and the secrets controller cannot create load balancers. Our application pods have no AWS role at all, because they need none.

---

## 15. Monitoring

**Metrics and logs.** The CloudWatch agent and Fluent Bit run on every node. They collect CPU, memory, pod counts, restarts and container logs.

**Dashboard `dusttrack-dev`** shows node CPU and memory, pods per workload, restarts, load balancer requests and errors, response time, AI time per photo, and application warnings.

### The 11 alarms

| Alarm | When it fires |
| --- | --- |
| Node CPU high | Above 80 % for 10 minutes |
| Node memory high | Above 85 % for 10 minutes |
| Failed nodes | Any failed node for 2 minutes |
| Container restarts (4: one per workload) | Any restart |
| Ollama not running | No running pod for 3 minutes |
| RDS CPU high | Above 80 % for 10 minutes |
| RDS storage low | Less than 2 GiB free |
| RDS connections high | Above 60 for 10 minutes; the limit is about 80 |

Alarms send an e-mail through SNS. On 14 December all were in the OK state.

> **Tip:** alarms belong to one region. If the CloudWatch page shows none, switch the console to **Asia Pacific (Mumbai)**.

---

## 16. Why this and not that

### Compute and delivery

| We used | Instead of | Why | What we give up |
| --- | --- | --- | --- |
| **EKS** | ECS | The brief asks for Kubernetes. It also works the same on other clouds | Simpler setup, and USD 73 per month |
| | EC2 with Docker | Self-healing, scaling and rolling updates are built in | Lower cost |
| | Lambda | Our model must stay in memory and works for minutes | Paying only per request |
| **Managed nodes** | Fargate | Ollama needs an EBS disk, and logging agents run on every node. Fargate supports neither | Not managing node size |
| **Terraform** | CloudFormation | One tool for AWS, Helm and Kubernetes | State managed by AWS |
| | Console clicks | Repeatable, reviewed, can be rebuilt | Quick first steps |
| **GitHub Actions** | Jenkins | No server to run; the code is already on GitHub | Full control |
| **Argo CD** | `kubectl apply` in CI | Git is the truth, and CI needs no write access | Some memory, up to 60 seconds of delay |
| **Helm** | Plain YAML | One template with different values per environment | A little more complexity |
| **ECR** | Docker Hub | Private, uses IAM, scans images | Being independent of AWS |

### Data and AI

| We used | Instead of | Why | What we give up |
| --- | --- | --- | --- |
| **RDS PostgreSQL** | DynamoDB | Our data is related: users, roads, inspections | Scaling without limits |
| | SQLite | Several pods can write, with a standby and backups | Zero cost |
| | Aurora | Cheaper for a small load | Faster failover |
| **EFS** | S3 | Works like a normal folder, so no code change | Lower price at large scale |
| | EBS | Many pods in different AZs can share it | Speed |
| **EBS for the model** | EFS | Faster loading of a 3.2 GB file | The pod is tied to one AZ |
| **Ollama, self-hosted** | Amazon Bedrock | Our account had no usable Bedrock quota when we tested. Photos also stay in our cluster, with no fee per call | Speed and scale |
| | OpenAI or similar | Photos are not sent to another company | Better accuracy |
| **Background task and polling** | SQS queue | Nothing extra to run at this size | Work is lost if a pod stops; the user must retry |

### Security and monitoring

| We used | Instead of | Why | What we give up |
| --- | --- | --- | --- |
| **ALB** | NLB | Understands HTTP, works with WAF and HTTPS | Lowest latency |
| **Cognito** | Our own login | We never store passwords | Freedom from AWS |
| **Secrets Manager** | Parameter Store | RDS can rotate its password there | USD 0.40 per secret per month |
| **CloudWatch** | Prometheus and Grafana | No servers to run; alarms and e-mail are ready | More powerful queries |
| **Rolling update** | Blue/green or canary | Built into Kubernetes and needs no double capacity | Testing with a small share of users first |
| **One NAT gateway** | One per AZ | Saves about USD 41 per month | Outbound access in AZ 1b if AZ 1a fails |

---

## 17. Tests and results

During the first four tests, a probe called the live site every 0.5 seconds.

| Test | Result | Evidence |
| --- | --- | --- |
| Rolling update | 18 of 18 requests succeeded | [log](https://github.com/parth1234560/DustTrack-theProject/blob/ee2b91b/docs/evidence/09-rolling-update/2026-12-11-redeploy-rolling-update-rollback.txt) |
| Rollback | 42 of 42 requests succeeded | [log](https://github.com/parth1234560/DustTrack-theProject/blob/ee2b91b/docs/evidence/09-rolling-update/2026-12-11-redeploy-rolling-update-rollback.txt) |
| Pod deleted (self-healing) | Replaced; 17 of 17 requests succeeded | [log](https://github.com/parth1234560/DustTrack-theProject/blob/ee2b91b/docs/evidence/11-self-healing/2026-12-11-redeploy-self-healing.txt) |
| Broken release | Old pods kept serving; 66 of 68 requests succeeded. Two got no reply; the cause is not proven | [log](https://github.com/parth1234560/DustTrack-theProject/blob/ee2b91b/docs/evidence/10-rollback/2026-12-11-redeploy-failed-deploy-rollback.txt) |
| Container crash | Restarted in the same pod | [log](https://github.com/parth1234560/DustTrack-theProject/blob/ee2b91b/docs/evidence/11-self-healing/2026-12-11-redeploy-crash-restart.txt) |
| Autoscaling | Frontend 2 → 5 → 2 pods | [log](https://github.com/parth1234560/DustTrack-theProject/blob/ee2b91b/docs/evidence/08-hpa/2026-12-11-redeploy-hpa-scaling.txt) |
| Upload to AI result | 22 of 22 checks passed | [log](https://github.com/parth1234560/DustTrack-theProject/blob/ee2b91b/docs/evidence/14-live-redeployment/2026-12-11-e2e-cognito-upload-ai.txt) |
| Network rules | 3 allowed, 5 blocked, as designed | [log](https://github.com/parth1234560/DustTrack-theProject/blob/ee2b91b/docs/evidence/06-security/2026-12-11-redeploy-networkpolicy-test.txt) |
| Secret scan of the Git history | No credentials found | [log](https://github.com/parth1234560/DustTrack-theProject/blob/ee2b91b/docs/evidence/06-security/2026-12-12-git-history-secret-scan.txt) |
| Alarm e-mail | 2 sent, 2 delivered | [log](https://github.com/parth1234560/DustTrack-theProject/blob/ee2b91b/docs/evidence/07-monitoring/2026-12-11-redeploy-monitoring-check.txt) |
| GitOps release | Argo CD deployed from a commit | [log](https://github.com/parth1234560/DustTrack-theProject/blob/ee2b91b/docs/evidence/05-cicd/2026-12-12-gitops-argocd.txt) |
| Destroy from GitHub, 14 December | Succeeded, about 24 minutes | [run](https://github.com/parth1234560/DustTrack-theProject/actions/runs/49197316253) |
| Create from GitHub, 14 December | First run failed on database capacity; the second succeeded in about 30 minutes | [run](https://github.com/parth1234560/DustTrack-theProject/actions/runs/49202241677) |

**Read these results with care:**

- The tests of 11 December ran before the database moved from SQLite to RDS. They were not all repeated afterwards.
- In the autoscaling run of 14 December, pods grew only from 2 to 3. The rest stayed `Pending` because both nodes were full.
- Failover of the RDS standby has not been tested.

### Screenshots

| Inspector result | Supervisor dashboard |
| --- | --- |
| ![Inspector result](screenshots/02-inspector-result.png) | ![Supervisor dashboard](screenshots/04-supervisor-dashboard.png) |

| CloudWatch dashboard | GitHub Actions run |
| --- | --- |
| ![CloudWatch dashboard](screenshots/07-cloudwatch-dashboard.png) | ![GitHub Actions run](screenshots/08-github-actions-run.png) |

---

## 18. Problems we faced

| Problem | Cause | Fix | Lesson |
| --- | --- | --- | --- |
| Destroy left the platform half deleted | A script was not executable on Linux, and its error was hidden. The load balancer stayed and blocked the network from being deleted | The script deletes the app first and stops if the load balancer remains | Never hide errors |
| Create failed on the database | AWS had no capacity for a Multi-AZ `db.t4g.micro` in our two AZs | Added a database subnet in a third AZ | Capacity differs between AZs |
| A release kept failing after the fix was pushed | Argo CD kept retrying the old commit | Retries now use the newest commit | Know how your tool retries |
| Argo CD stayed "Progressing" | An unused disk request (PVC) from the SQLite time was waiting for ever | The chart creates it only during a data import | Remove what you no longer use |
| Alarm e-mails never arrived | CloudWatch may not use the default SNS encryption key | Our own KMS key with the right permission | Test the alarm, not only the setup |
| Frontend pod kept restarting | A start script of the Nginx image called the internet, which our network rules block | Removed the script | Default deny also affects start-up |
| GitHub could not sign in to AWS | GitHub had added ids to the identity in its token | Updated the role's trust rule | Read CloudTrail for the real value |
| First photo timed out after a restart | The model was loaded on the first request | It loads at start, before the pod is ready | Ready should mean really ready |
| A successful photo looked failed | The page stopped waiting after 2 minutes | It now waits up to 6 minutes and shows the time | Match the screen to the real speed |
| AI was slow | Ollama used 1 thread by default | Set 2 threads: from about 140–170 to 116 seconds | Measure before changing |

---

## 19. Cost

These are list prices before tax, not a bill. The [AWS Pricing Calculator estimate](https://calculator.aws/#/estimate?id=428d146ba1ffa09c4f01eba65e5a8e097036160a) is from 14 December.

| Service | USD per month |
| --- | --- |
| EC2, 2 nodes with disks | 156.22 |
| EKS control plane | 73.00 |
| NAT gateway and public IP addresses | 52.39 |
| RDS PostgreSQL, Multi-AZ | 35.90 |
| CloudWatch | 30.57 |
| Load balancer | 18.62 |
| WAF | 9.60 |
| KMS, Secrets Manager | 3.35 |
| EBS, EFS, ECR, S3, data transfer | 3.10 |
| Cognito, SNS, CloudTrail | 0.00 |
| **Total** | **about 382.75** |

| Use | Cost |
| --- | --- |
| One hour | about USD 0.52 |
| 8-hour demo day | about USD 4 |
| Always on, one month | about USD 383 |

**How we save:** one NAT gateway, small nodes, the smallest Multi-AZ database, 7-day logs, a budget alert, and a destroy workflow. An idle cluster costs almost as much as a busy one, so destroying it is the biggest saving.

**What stays after a destroy:** the state bucket, the Terraform role and, if chosen, a final database snapshot. The snapshot costs a small amount until it is deleted.

---

## 20. Known limits

| Limit | Effect | What production needs |
| --- | --- | --- |
| One Ollama pod on CPU | Slow, one photo at a time. If it stops, assessments fail and must be retried | GPU nodes with several copies, or a managed model |
| No automatic new nodes | Extra pods can stay `Pending` | Cluster Autoscaler or Karpenter |
| One NAT gateway | If its AZ fails, nodes lose outbound internet | One per AZ |
| Self-signed certificate | The browser shows a warning | A domain and an AWS-issued certificate |
| Database failover not tested | The recovery time is unknown | A planned failover test |
| Backend liveness check includes the database | A long database outage would also restart backend pods | Check the database only in readiness |
| AI work runs inside a backend pod | Lost if that pod stops; the user must retry | A queue such as SQS |
| No unit tests on this branch | Some logic errors could reach the live site | Add unit and integration tests to the pipeline |
| Traffic between pods is plain HTTP | Protected by network rules, not by encryption | A service mesh with mutual TLS |
| Ollama runs as root in its container | The official image needs it. Extra privileges are removed | A custom non-root image |
| The cluster API address is public | IAM sign-in is still required | Allow only known addresses, or private access |
| Model accuracy not measured | We cannot state a percentage | Test against photos labelled by experts |

---

## 21. How to run and demonstrate it

### 21.1 Create and destroy

GitHub → **Actions** → **Infrastructure** → **Run workflow**

| Action | Type this to confirm | Time |
| --- | --- | --- |
| `create` | `create dusttrack-dev` | about 30 minutes, then about 10 for the app |
| `destroy` | `destroy dusttrack-dev` | about 25 minutes |

> **Warning:** destroy deletes all photos and the database. A final database snapshot is kept only if you choose `yes`.

GitHub needs these settings:

| Type | Names |
| --- | --- |
| Variables | `AWS_TERRAFORM_ROLE_ARN`, `AWS_DEPLOY_ROLE_ARN`, `EKS_CLUSTER_NAME`, `EKS_DEPLOY_ENABLED` |
| Secrets (optional) | `ALARM_EMAIL`, `DEMO_PASSWORDS` |
| Environments | `infra-create`, `infra-destroy`, `eks-dev` |

### 21.2 Connect

```bash
aws eks update-kubeconfig --name dusttrack-dev --region ap-south-1

kubectl get nodes -L topology.kubernetes.io/zone      # 2 nodes, 2 AZs
kubectl -n dusttrack get deploy,pods,hpa,pdb,pvc      # the application
kubectl -n dusttrack get ingress                      # the website address
kubectl -n argocd get application dusttrack           # Synced, Healthy
```

The website address changes after every rebuild, and so does the cluster address. Run the first command again after each `create`.

### 21.3 Open Argo CD

```bash
kubectl -n argocd port-forward svc/argocd-server 8080:443
```

Open `https://localhost:8080`. The user is `admin`. This PowerShell command shows the password:

```powershell
$p = kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath="{.data.password}"
[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($p))
```

### 21.4 Ten-minute demo

| Minutes | Show | How |
| --- | --- | --- |
| 0–2 | The app | Sign in as inspector and upload a photo. Start here, because the AI needs 2–3 minutes |
| 2–4 | The cluster | `kubectl get nodes`, then pods, HPA and Ingress |
| 4–5 | Self-healing | `kubectl -n dusttrack delete pod <frontend-pod>`, then `get pods -w` |
| 5–7 | GitOps | The Argo CD page and the last GitHub Actions run |
| 7–8 | The AI result | The priority, then the supervisor's review |
| 8–9 | Monitoring | CloudWatch dashboard and alarms, in the Mumbai region |
| 9–10 | Rollback | `kubectl -n dusttrack rollout undo deploy/frontend`, then press Sync in Argo CD |

### 21.5 If something goes wrong

| What you see | What to do |
| --- | --- |
| `no such host` from kubectl | The cluster was rebuilt: run `update-kubeconfig` again |
| `ImagePullBackOff` | The image is not in ECR: run CI/CD again |
| Pod is `Pending` | `kubectl -n dusttrack describe pod <pod>`; the nodes are probably full |
| Pod keeps restarting | `kubectl -n dusttrack logs <pod> --previous` |
| AI assessment `FAILED` | Wait until the Ollama pod is ready, then press Retry |
| Argo CD is `OutOfSync` | Press Sync, or check who changed the cluster |
| Browser certificate warning | Expected, because the certificate is self-signed |

---

## 22. Likely questions and answers

**Why Kubernetes for a small app?**
The brief asks for it. For this size alone, ECS would be simpler and cheaper. Kubernetes gives us self-healing, scaling and rolling updates, and it runs on any cloud.

**What happens if a pod dies?**
The Deployment sees one pod missing and starts a new one. The Service sends traffic only to ready pods, so the second pod keeps serving.

**What happens if a node dies?**
Its pods move to the other node if there is room. The node group also starts a new node. Ollama is the weak point: its disk is in one AZ, so it needs a node in that AZ.

**What happens if the database fails?**
RDS switches to the standby in another AZ and keeps the same address. AWS says this usually takes one to two minutes. We have not tested it ourselves.

**What is the difference between HPA and node scaling?**
HPA adds pods. Node scaling adds machines. We have HPA only, so the number of pods is limited by the space on our nodes.

**Why can a release fail without users noticing?**
Old pods stay until new pods are healthy (`maxUnavailable 0`). A broken image never becomes healthy, so the old pods continue.

**Why is the AI slow?**
It runs on a CPU with one physical core, and our account allowed only Free Tier instance types. A GPU would bring it down to seconds.

**How do you know the AI is right?**
We do not claim that it is always right. A supervisor can correct every result, the rating is limited to visible dust, and we have not yet measured its accuracy.

**Where are the passwords?**
User passwords are in Cognito. Other secrets are in Secrets Manager and, encrypted, in the Terraform state. None are in Git.

**How does GitHub reach AWS without a key?**
Through OIDC. GitHub gives the job a signed token, AWS checks that it comes from our repository, and returns credentials that expire.

**Why both Terraform and Argo CD?**
Terraform builds the platform, which changes rarely. Argo CD deploys the application, which changes often.

**What is the difference between a Security Group and a NetworkPolicy?**
A security group controls traffic to AWS resources such as nodes and the database. A NetworkPolicy controls traffic between pods.

**What would you improve first?**
A GPU for the AI, automatic node scaling, a real domain with a certificate, and unit tests in the pipeline.

---

## 23. Glossary

| Term | Meaning |
| --- | --- |
| **ALB** | Application Load Balancer: spreads web requests over the pods |
| **AZ** | Availability Zone: a separate group of data centres in one region |
| **CI/CD** | Automatic checking, building and releasing of code |
| **Deployment** | Kubernetes object that keeps a number of pods running |
| **GitOps** | Git holds the desired state, and a tool applies it |
| **Helm chart** | A package of Kubernetes templates |
| **HPA** | Horizontal Pod Autoscaler: changes the number of pods |
| **IAM** | AWS system for permissions |
| **Ingress** | Rule that brings outside traffic to a Service |
| **IRSA** | IAM Roles for Service Accounts: an AWS role for one kind of pod |
| **JWT** | A signed token that proves who the user is |
| **KMS** | AWS service for encryption keys |
| **Multi-AZ** | A second copy of the database runs in another AZ |
| **NAT gateway** | Lets private machines reach the internet, but not the reverse |
| **OIDC** | A way to prove identity without a stored password |
| **PDB** | PodDisruptionBudget: the minimum number of pods during maintenance |
| **Pod** | The smallest unit in Kubernetes: one or more containers |
| **PVC** | PersistentVolumeClaim: a pod's request for a disk |
| **SBOM** | List of all software inside an image |
| **VPC** | Our private network in AWS |
| **WAF** | Web Application Firewall |
