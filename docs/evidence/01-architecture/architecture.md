# DustTrack on Amazon EKS: deployment architecture

Region ap-south-1, VPC `10.40.0.0/16` over two Availability Zones. Values are taken from the Terraform plan
([03-terraform](../03-terraform/)). GitHub renders the Mermaid diagrams below.

## Infrastructure and request path

```mermaid
flowchart TB
  user([Browser]) -->|HTTPS 443 / HTTP 80 → 443| waf

  subgraph aws[AWS account · ap-south-1]
    waf[AWS WAF<br/>IP reputation · bad inputs · core rules · rate limit]
    cog[Amazon Cognito<br/>user pool · groups inspector / supervisor]
    ecr[(Amazon ECR<br/>frontend · backend · ai<br/>immutable tags, scan on push)]
    sm[Secrets Manager<br/>dusttrack/dev/app]
    kms[KMS customer-managed keys]
    cw[CloudWatch<br/>Container Insights · logs · dashboard · 8 alarms]
    sns[SNS → e-mail]
    ct[CloudTrail + Budget]
    cp[EKS control plane 1.36<br/>AWS-managed, multi-AZ<br/>public + private endpoint, IAM auth]

    subgraph vpc[VPC 10.40.0.0/16]
      igw[Internet gateway]
      subgraph aza[ap-south-1a]
        puba[Public subnet 10.40.200.0/24<br/>ALB node · NAT gateway + EIP]
        priva[Private subnet 10.40.0.0/20<br/>worker node 1 · m7i-flex.large<br/>EFS mount target]
      end
      subgraph azb[ap-south-1b]
        pubb[Public subnet 10.40.201.0/24<br/>ALB node]
        privb[Private subnet 10.40.16.0/20<br/>worker node 2 · m7i-flex.large<br/>EFS mount target]
      end
    end
    efs[(Amazon EFS<br/>photos, RWX, KMS)]
    ebs[(Amazon EBS gp3<br/>SQLite 5 Gi · model 20 Gi)]
  end

  waf --> alb[Application Load Balancer dusttrack-dev-alb<br/>TLS 1.2/1.3 · ACM certificate] 
  alb -. lives in .- puba & pubb
  alb -->|target type ip| priva & privb
  priva & privb -->|outbound via| puba --> igw
  cp <-->|kubelet, API| priva & privb
  priva & privb --- efs
  priva & privb --- ebs
  priva & privb -->|pull images| ecr
  priva & privb -->|metrics, logs| cw --> sns
  sm -->|External Secrets IRSA| priva
  kms -.encrypts.- sm & efs & cw & ct
```

## Kubernetes workloads (namespace `dusttrack`)

```mermaid
flowchart LR
  alb[ALB] -->|only public entry| fe
  subgraph ns[namespace dusttrack · default-deny NetworkPolicies]
    fe[frontend<br/>React + Nginx<br/>HPA 2-6 · PDB]
    be[backend<br/>FastAPI · 1 replica<br/>SQLite on EBS]
    ai[ai-service<br/>FastAPI<br/>HPA 2-4 · PDB]
    ol[ollama<br/>Qwen2.5-VL-3B Q4_K_M<br/>model on EBS]
    fe -->|/api proxy :8000| be
    be -->|:8001| ai
    ai -->|:11434| ol
  end
  be -->|HTTPS 443: InitiateAuth, JWKS| cog[Cognito]
  be --- efs[(EFS uploads)]
  ai -->|reads photo| efs
  es[External Secrets] -->|Secret| be
```

## Delivery path (CI/CD)

```mermaid
flowchart LR
  dev([git push]) --> gha[GitHub Actions]
  gha --> t[test: unit, integration, build, manifests]
  gha --> s[security: Trivy secrets/deps, Checkov]
  t & s --> b[build per service: Trivy image scan, SBOM]
  b -->|OIDC role, no keys| ecr[(ECR sha-xxxxxxx)]
  ecr --> d[deploy: environment eks-dev<br/>kubectl apply → rollout status → smoke test]
  d -->|failure| rb[kubectl rollout undo]
```

## Data flow of one inspection

1. The browser signs in: Nginx → backend → Cognito `InitiateAuth`; the backend returns the Cognito ID token.
2. Every API call carries the token; the backend verifies RS256 signature (JWKS), issuer, audience, `token_use` and expiry, and maps `cognito:groups` to the role.
3. The inspector uploads a photo: the backend validates it and stores it on EFS, then calls the AI service.
4. The AI service reads the photo from EFS and asks Ollama for a JSON assessment; the response is validated against a schema.
5. The backend computes the deterministic 0-100 priority and stores the result in SQLite on EBS; the browser polls for it.
6. The supervisor reviews and approves or rejects the result.
