# terraform init -reconfigure -backend-config=../environments/dev/backend.hcl
# Bucket, region, encryption and locking are set in infra/eks/versions.tf; only the state key differs per environment.
key = "dusttrack-eks/terraform.tfstate"
