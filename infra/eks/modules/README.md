# Terraform modules

The platform is split into 15 modules. Each one is a folder that builds one part of it, and [`../main.tf`](../main.tf) connects them.

Every folder has the same three main files:

| File | Job |
| --- | --- |
| `main.tf` | What gets built |
| `variables.tf` | The values that go in |
| `outputs.tf` | The values that come out, for other modules to use |

`platform` and `gitops` also have a `versions.tf`, which names the Terraform providers they need.

You do not run a module by itself. Run Terraform from [`infra/eks`](..), and it builds them all in the right order.

## Find a module

| Group | Module | What it builds |
| --- | --- | --- |
| **Network and cluster** | [`network`](#network) | Private network, subnets and internet access |
|  | [`cluster`](#cluster) | Kubernetes cluster, worker nodes and add-ons |
|  | [`platform`](#platform) | Namespace, limits, disk types and controllers |
|  | [`gitops`](#gitops) | Argo CD, which deploys the app |
| **Data** | [`database`](#database) | PostgreSQL database |
|  | [`storage`](#storage) | Shared folder for photos |
|  | [`ecr`](#ecr) | Docker image repositories |
| **Security and access** | [`cognito`](#cognito) | User accounts and roles |
|  | [`secrets`](#secrets) | App passwords and tokens |
|  | [`kms`](#kms) | Encryption key |
|  | [`tls`](#tls) | HTTPS certificate |
|  | [`waf`](#waf) | Web firewall |
|  | [`cicd`](#cicd) | AWS access for GitHub Actions |
| **Watching and cost** | [`monitoring`](#monitoring) | Dashboard, logs and alarms |
|  | [`governance`](#governance) | Audit log and budget alerts |

---

## network

Folder: [`network/`](network)

Builds the private network that everything else lives in.

### What it creates

| Piece | Why |
| --- | --- |
| **VPC** (`10.40.0.0/16` in dev) | Our own isolated network in AWS |
| **Public subnets**, one per zone | For the load balancer and the NAT gateway only |
| **Private subnets**, one per zone | For the worker nodes and pods; no public addresses |
| **Extra database subnets** | One in every zone the cluster does not use, so AWS has more places to put the database |
| **NAT gateway** | Lets private machines reach the internet, but not the reverse |
| **Flow logs** | Record network connections for 7 days |

### How it works

`az_count` decides how many zones are used. Terraform then calculates the subnet ranges from `vpc_cidr`, so you never type them. The VPC itself comes from the public `terraform-aws-modules/vpc` module, at a fixed version.

The subnets also carry tags. The load balancer controller reads them to find out where it may place a load balancer.

| Goes in | Comes out |
| --- | --- |
| Name, cluster name, `vpc_cidr`, `az_count`, `single_nat_gateway` | VPC id, zones, and public, private and database subnet ids |

### Good to know

- **Dev has one NAT gateway** to save money. If its zone fails, nodes in the other zone lose outbound internet.
- **The extra database subnets exist for a reason.** AWS once had no capacity for our two-zone database in the first two zones.
- **The default security group is empty,** so nothing gets network access by accident.

---

## cluster

Folder: [`cluster/`](cluster)

Builds the Kubernetes cluster (Amazon EKS), its worker nodes and its add-ons.

### What it creates

| Piece | Why |
| --- | --- |
| **EKS control plane** | The brain of Kubernetes, run by AWS |
| **Node group** | The EC2 machines that run our pods; 2 to 3 in dev |
| **8 add-ons** | Pod networking and network rules, internal DNS, disk drivers, CPU metrics, logs and more |
| **5 IAM roles for controllers** | Each controller gets only the AWS permissions it needs |
| **Access entries** | Who may use the cluster: the listed administrators, and GitHub Actions with limited rights |
| **Encryption key** | Encrypts Kubernetes Secrets |

### How it works

The cluster comes from the public `terraform-aws-modules/eks` module, at a fixed version. Nodes sit in the private subnets.

The controller roles use **IRSA**: a role is tied to one Kubernetes service account, so the disk driver cannot read secrets and the secrets controller cannot create load balancers.

| Goes in | Comes out |
| --- | --- |
| Network ids, Kubernetes version, node size and count, administrators, add-on versions, secret ARNs | Cluster name and address, node security group, controller role ARNs, control-plane log group |

### Good to know

- **The cluster address is public, but sign-in is required.** GitHub's runners need to reach it.
- **Add-on versions are fixed,** so the same code always builds the same cluster.
- **There is no node autoscaler.** Kubernetes can add pods, but it does not add nodes when they are full.
- **Nodes need at least 8 GB of memory,** because the AI model reserves 5 GB.

---

## platform

Folder: [`platform/`](platform)

Prepares the inside of the cluster before the app arrives.

### What it creates

| Piece | Why |
| --- | --- |
| **Namespace `dusttrack`** | The app's own area, with basic pod security rules enforced |
| **Resource quota and limits** | Cap the CPU, memory and pods the app can use, and block extra load balancers |
| **Storage class `gp3`** | Fast disks for one pod, used by the AI model |
| **Storage class `efs-sc`** | Shared folders for many pods, used for photos |
| **AWS Load Balancer Controller** | Creates the public load balancer from the app's Ingress |
| **External Secrets Operator** | Copies secrets from AWS Secrets Manager into Kubernetes |
| **Permissions for GitHub Actions** | Read-only, plus running a command inside a pod for the autoscaling test |

### How it works

Terraform talks to Kubernetes directly for the namespace, limits and permissions, and uses Helm to install the two controllers. It runs after the cluster is ready.

| Goes in | Comes out |
| --- | --- |
| Cluster name, VPC id, EFS id, controller role ARNs, GitHub Actions group | Namespace name |

### Good to know

- **The limits live here on purpose.** The release pipeline cannot raise its own limits.
- **Disks are deleted with their claim.** Deleting a volume claim deletes the data too.
- **Command access covers the whole namespace.** Kubernetes cannot limit it to certain pods, so the GitHub role is only trusted for chosen branches and environments.

---

## gitops

Folder: [`gitops/`](gitops)

Installs Argo CD, the tool that deploys the app from Git.

### What it creates

| Piece | Why |
| --- | --- |
| **Argo CD** | Runs inside the cluster and compares it with Git every 60 seconds |
| **Argo CD project** | A fence: one repository, one namespace, and no changes to quotas or permissions |
| **Argo CD application** | Says what to deploy: the [Helm chart](../../../charts/dusttrack), which branch and which values file |

### How it works

1. The release pipeline commits a new image tag to Git.
2. Argo CD notices the commit and applies the chart.
3. Kubernetes replaces the pods one by one.

Some values are only known after Terraform has run, such as the certificate and firewall ARNs. Terraform passes those to Argo CD directly, so they are not in Git.

| Goes in | Comes out |
| --- | --- |
| Repository, branch, chart path, values file, chart versions, Terraform-only values | Argo CD namespace and version |

### Good to know

- **Objects removed from Git are removed from the cluster.**
- **Self-heal is off.** Argo CD reports manual changes as `OutOfSync` but does not undo them, so `kubectl rollout undo` can be demonstrated.
- **The web page is not public.** Open it with:

  ```bash
  kubectl -n argocd port-forward svc/argocd-server 8080:443
  ```

---

## database

Folder: [`database/`](database)

Builds the PostgreSQL database (Amazon RDS) that stores users, roads and inspections.

### What it creates

| Piece | Why |
| --- | --- |
| **PostgreSQL 18 database** | Two copies in two zones; AWS switches over if one fails |
| **Security group** | Only the cluster's nodes can connect, on port 5432 |
| **Subnet group** | Keeps the database in private subnets |
| **Settings** | Encrypted connections only; logs connections and queries slower than 500 ms |
| **Monitoring role** | Sends operating system metrics every 60 seconds |
| **3 alarms** | High CPU, low storage, too many connections |

### How it works

There are two database users:

- **Master user:** AWS creates and rotates the password. Only the `db-setup` job uses it, to prepare the database.
- **App user (`dusttrack_app`):** used by the backend. It is not an administrator. Its password comes from the [`secrets`](#secrets) module.

| Goes in | Comes out |
| --- | --- |
| Network ids, node security group, alarm topic, size, and an optional snapshot to restore | Address, port, name and the ARN of the master password |

### Good to know

- **`terraform destroy` keeps no copy of the data.** The GitHub destroy workflow can take a final snapshot first.
- **Daily backups are kept for 7 days,** but they are deleted together with the database.
- **A snapshot can only be restored when the database is created.** Changing that setting later does nothing, on purpose.
- **Storage grows by itself** from 20 GB up to 50 GB.

---

## storage

Folder: [`storage/`](storage)

Builds the shared folder (Amazon EFS) that holds the road photos.

### What it creates

| Piece | Why |
| --- | --- |
| **EFS file system** | One encrypted folder that many pods can use at the same time |
| **Mount targets** | An entry point in each private subnet, so nodes in every zone can connect |
| **Security group** | Only the cluster's nodes can connect, on port 2049 |

### How it works

The backend saves a photo and the AI service reads the same file, often from another node in another zone. A normal disk (EBS) belongs to one node, so a shared folder is needed.

The [`platform`](#platform) module then offers this folder to Kubernetes as the `efs-sc` storage class.

| Goes in | Comes out |
| --- | --- |
| Network ids, node security group, encryption key | File system id |

### Good to know

- **Old photos get cheaper.** Files not used for 30 days move to a lower-cost class.
- **There is no backup here.** Destroying the platform deletes the photos.
- **The AI model is stored elsewhere,** on its own EBS disk, because loading it needs a faster disk.

---

## ecr

Folder: [`ecr/`](ecr)

Builds the private repositories that store our Docker images.

### What it creates

| Piece | Why |
| --- | --- |
| **3 repositories** | `dusttrack-frontend`, `dusttrack-backend` and `dusttrack-ai` |
| **Clean-up rule** | Keeps the newest 20 images in each repository |

### How it works

GitHub Actions pushes each image with a tag made from the commit, such as `sha-abc1234`. Tags are **immutable**: once used, a tag can never point to another image. A rollback therefore runs exactly what ran before. AWS also scans each image when it arrives.

Repositories belong to the whole AWS account, so only one environment creates them:

- **dev** uses `create = true`.
- **prod** uses `create = false` and looks up the existing ones, so it runs the same tested images.

| Goes in | Comes out |
| --- | --- |
| Project name, repository names, `create` | Repository URLs and ARNs |

### Good to know

- **Destroying dev deletes the images too.** The next release builds them again.
- **The Ollama image is not here.** The cluster pulls it from its public registry.

---

## cognito

Folder: [`cognito/`](cognito)

Builds the user directory, so the app never stores passwords.

### What it creates

| Piece | Why |
| --- | --- |
| **User pool** | Holds the users and checks their passwords |
| **App client** | Lets the backend ask Cognito to sign a user in |
| **2 groups** | `inspector` and `supervisor`; the group decides the role |
| **2 demo users** | `inspector1` and `supervisor1`, with generated passwords |

### How it works

1. The backend sends the username and password to Cognito.
2. Cognito returns a signed token that is valid for 8 hours.
3. The backend checks that token on every protected request and reads the role from the group.

| Goes in | Comes out |
| --- | --- |
| Name, demo users, optional fixed passwords | User pool id, client id, demo passwords (marked sensitive) |

### Good to know

- **Nobody can sign up by themselves.** Users are created by an administrator.
- **Passwords need 14 characters or more,** with upper and lower case, a number and a symbol.
- **Two-step sign-in is optional.**
- **Demo passwords are kept in Secrets Manager.** To choose your own, set `demo_passwords` in the Git-ignored `terraform.tfvars`.

---

## secrets

Folder: [`secrets/`](secrets)

Creates the app's passwords and tokens, and stores them in AWS Secrets Manager.

### What it creates

| Piece | Why |
| --- | --- |
| **3 random values** | The app's database password, the token shared by backend and AI service, and a signing key left from the earlier local sign-in |
| **1 secret**, `dusttrack/dev/app` in dev | Holds those values, the demo passwords, the database address and the Cognito ids |

### How a secret reaches the app

```mermaid
flowchart LR
  t[Terraform<br/>creates values] --> s[(Secrets Manager<br/>encrypted)] --> e[External Secrets<br/>copies them] --> k[Kubernetes Secret] --> p[Pod]
```

| Goes in | Comes out |
| --- | --- |
| Encryption key, demo passwords, Cognito ids, database address | Secret name and ARN |

### Good to know

- **Nothing secret is in Git.** The values are in the Terraform state, though, so the state bucket must stay private.
- **Deletion is immediate.** There is no recovery period, so the platform can be rebuilt with the same name.
- **There is no automatic rotation.** Only the database master password, which RDS manages, is rotated.

---

## kms

Folder: [`kms/`](kms)

Builds one encryption key that protects the platform's stored data.

### What it creates

| Piece | Why |
| --- | --- |
| **Key** | Encrypts app secrets, photos, container and firewall logs, alarm messages and audit logs. AWS renews it automatically |
| **Alias** `alias/dusttrack-dev-data` in dev | A readable name for the key |

### How it works

The key has a policy that says who may use it. Besides our own account, three AWS services are allowed, each for one purpose:

| Service | May use the key for |
| --- | --- |
| CloudWatch Logs | This cluster's log groups and the firewall log |
| CloudTrail | Audit log files |
| CloudWatch alarms | Sending messages to the encrypted alarm topic |

| Goes in | Comes out |
| --- | --- |
| Name, account id, region, cluster name | Key ARN |

### Good to know

- **The alarm permission matters.** Without it, alarm e-mails silently fail. That happened to us.
- **Two things use other keys.** Kubernetes Secrets have their own key, and the database uses an AWS-managed key so that its snapshots can still be restored after this key is deleted.
- **Deletion takes 7 days,** so a mistake can be cancelled.

---

## tls

Folder: [`tls/`](tls)

Creates the certificate that lets the website use HTTPS.

### What it creates

| Piece | Why |
| --- | --- |
| **Private key and self-signed certificate** | Encrypt traffic between the browser and the load balancer |
| **ACM certificate** | Stores it in AWS, where the load balancer can use it |

### How it works

Terraform makes the certificate itself and uploads it to AWS Certificate Manager. Its ARN goes to Argo CD, which adds it to the load balancer settings.

| Goes in | Comes out |
| --- | --- |
| A name for the certificate | Certificate ARN |

### Good to know

- **Browsers show a warning.** Traffic is encrypted, but no public authority has confirmed who we are, because we have no domain.
- **It is valid for 90 days.** Terraform replaces it during the last 7 days, but only when someone runs an apply.
- **With a real domain,** replace this module with a certificate issued by AWS, which is trusted and renews itself.

---

## waf

Folder: [`waf/`](waf)

Builds the firewall that checks every request before it reaches the app.

### What it creates

| Piece | Why |
| --- | --- |
| **Web ACL with 4 rules** | Decides what to block |
| **Log group** | Keeps the firewall log for 7 days, without sign-in tokens or cookies |

### The rules, in order

| Rule | Blocks |
| --- | --- |
| 1. IP reputation | Addresses that AWS knows are bad |
| 2. Known bad inputs | Requests that match known exploits |
| 3. Common rules | Typical web attacks |
| 4. Rate limit | An address that sends more than 2,000 requests in 5 minutes |

A request that matches no rule is allowed.

| Goes in | Comes out |
| --- | --- |
| Name, rate limit, encryption key | Firewall ARN, which Argo CD attaches to the load balancer |

### Good to know

- **Photo uploads skip rule 3.** That rule limits the size of a request and would block every photo. The backend checks uploads itself.
- **The log name must start with `aws-waf-logs-`.** AWS requires it.

---

## cicd

Folder: [`cicd/`](cicd)

Lets GitHub Actions work with AWS **without storing any AWS keys**.

### What it creates

| Piece | Why |
| --- | --- |
| **IAM role** `dusttrack-dev-github-actions` in dev | The identity that release jobs use |
| **Permissions** | Push and pull our images, and look up the cluster. Nothing else in AWS |

### How it works

1. GitHub gives each job a short-lived signed token that says which repository and branch it belongs to.
2. AWS checks that token against this role's trust rule.
3. If it matches, the job receives temporary credentials.

Only the branches and GitHub environments you list are trusted. Pull requests are not.

| Goes in | Comes out |
| --- | --- |
| Repository name and ids, branches, environments, image repository ARNs | Role ARN, saved in GitHub as `AWS_DEPLOY_ROLE_ARN` |

### Good to know

- **The repository is matched by its id as well as its name.** If someone later takes over the name, they still get no access.
- **This role cannot deploy the app.** Argo CD does that. Its rights inside the cluster are set in the [`platform`](#platform) module.
- **Creating and destroying the platform uses another role,** which comes from the [bootstrap](../../bootstrap).

---

## monitoring

Folder: [`monitoring/`](monitoring)

Builds the dashboard, the logs and the alarms that tell us when something is wrong.

### What it creates

| Piece | Why |
| --- | --- |
| **4 log groups** | Store container, node and performance logs for 7 days |
| **Alarm topic (SNS)** | Sends the alarm e-mails |
| **9 alarms** | See below |
| **Audit log filter** | Counts pods deleted by a person |
| **Dashboard** | Nodes, pods, restarts, alarms, website traffic, AI time per photo and app errors |

### The alarms

| Alarm | Fires when |
| --- | --- |
| Node CPU high | Above 80 % for 10 minutes |
| Node memory high | Above 85 % for 10 minutes |
| Failed nodes | A node has been failing for 2 minutes |
| Container restarts (4: one per workload) | A container restarts |
| Ollama not running | No AI model pod for 3 minutes |
| Pod deleted | A person or a script deletes an app pod |

The [`database`](#database) module adds 3 more.

### How it works

Agents on every node, installed by the [`cluster`](#cluster) module, send metrics and logs to CloudWatch. An alarm watches one number and sends an e-mail when it crosses the limit, and another when it returns to normal.

| Goes in | Comes out |
| --- | --- |
| Names, region, alarm e-mail, encryption key, control-plane log group | Dashboard name, alarm topic ARN, log group names |

### Good to know

- **Confirm the e-mail first.** AWS sends a confirmation link, and no alarms arrive until you click it. With no `alarm_email` set, no e-mails are sent.
- **"Pod deleted" needs its own alarm.** A replacement pod starts with 0 restarts, so the restart alarm cannot see it.
- **Alarms belong to a region.** Open CloudWatch in Mumbai (`ap-south-1`), or the list looks empty.

---

## governance

Folder: [`governance/`](governance)

Records who did what in AWS, and warns when costs rise.

### What it creates

| Piece | Why |
| --- | --- |
| **CloudTrail** | Records management activity in the AWS account, in all regions |
| **S3 bucket** | Stores those records: private, versioned, and deleted after 30 days by default |
| **Monthly budget** | USD 50 in dev; sends warning e-mails |

### How it works

**Audit:** CloudTrail writes encrypted log files to the bucket, with signatures that reveal any later change. Only CloudTrail can write there.

**Budget:** AWS sends an e-mail when spending passes 50, 80 and 100 % of the limit, and when the forecast passes 100 %.

| Goes in | Comes out |
| --- | --- |
| Name, region, encryption key, alert e-mail, budget, days to keep logs | Trail ARN, bucket name, budget name |

### Good to know

- **The budget only warns.** It does not stop anything or limit the bill.
- **No e-mail address means no budget warnings.** It uses the same `alarm_email` as the alarms.
- **The budget covers the whole AWS account,** not only DustTrack.
- **Destroying the platform deletes the audit logs too.**
