terraform {
  required_version = ">= 1.10.0"

  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.100" }
  }

  # The bootstrap stack creates the bucket that every other stack uses for its state, so it
  # cannot store its own state there before the bucket exists. It starts with local state
  # (git-ignored). After the first apply it can be moved into the bucket, see README.md:
  #   terraform init -migrate-state -backend-config=backend.hcl   (after enabling the block below)
  # backend "s3" {}
}

provider "aws" {
  region = var.region
}
