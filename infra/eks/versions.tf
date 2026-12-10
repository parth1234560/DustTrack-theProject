terraform {
  required_version = ">= 1.10.0"

  required_providers {
    aws        = { source = "hashicorp/aws", version = "~> 5.100" }
    helm       = { source = "hashicorp/helm", version = "~> 2.17" }
    kubernetes = { source = "hashicorp/kubernetes", version = "~> 2.38" }
    random     = { source = "hashicorp/random", version = "~> 3.7" }
    tls        = { source = "hashicorp/tls", version = "~> 4.0" }
  }

  # Remote state: the existing, encrypted, versioned DustTrack state bucket
  # (infra/terraform/bootstrap). Separate key from the legacy stack.
  # S3-native locking (use_lockfile) - no DynamoDB table needed.
  backend "s3" {
    bucket       = "dusttrack-terraform-state-parth-2026"
    key          = "dusttrack-eks/terraform.tfstate"
    region       = "ap-south-1"
    encrypt      = true
    use_lockfile = true
  }
}
