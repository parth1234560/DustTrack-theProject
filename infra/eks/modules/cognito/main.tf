# Amazon Cognito user pool: the identity provider of DustTrack on EKS.
#
# Sign-in flow: the backend calls InitiateAuth (USER_PASSWORD_AUTH) on the public
# app client below and verifies the returned ID token against the pool's JWKS on
# every request. Roles are the Cognito groups "inspector" and "supervisor".
# No self sign-up: only administrators (Terraform) create users.

resource "aws_cognito_user_pool" "this" {
  #checkov:skip=CKV_AWS_396:Advanced security (threat protection) needs the Plus feature plan; out of scope for this cost-limited demo
  name                     = var.name
  deletion_protection      = "INACTIVE" # the demo is destroyed after use (scripts/eks/down.sh)
  mfa_configuration        = "OPTIONAL"
  username_attributes      = []
  auto_verified_attributes = []

  username_configuration {
    case_sensitive = false
  }

  software_token_mfa_configuration {
    enabled = true # TOTP authenticator apps; users can enrol it (not required for the demo accounts)
  }

  password_policy {
    minimum_length                   = 14
    require_lowercase                = true
    require_uppercase                = true
    require_numbers                  = true
    require_symbols                  = true
    temporary_password_validity_days = 1
    password_history_size            = 5
  }

  admin_create_user_config {
    allow_admin_create_user_only = true # no public self sign-up
  }

  account_recovery_setting {
    recovery_mechanism {
      name     = "admin_only"
      priority = 1
    }
  }

  schema {
    name                = "name"
    attribute_data_type = "String"
    mutable             = true
    required            = false
    string_attribute_constraints {
      min_length = 1
      max_length = 64
    }
  }
}

# Public client (no secret) used by the backend. Only password and refresh-token
# flows; tokens are 8 hours, matching the previous local session length.
resource "aws_cognito_user_pool_client" "backend" {
  name                                 = "${var.name}-backend"
  user_pool_id                         = aws_cognito_user_pool.this.id
  generate_secret                      = false
  explicit_auth_flows                  = ["ALLOW_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"]
  prevent_user_existence_errors        = "ENABLED"
  enable_token_revocation              = true
  allowed_oauth_flows_user_pool_client = false
  supported_identity_providers         = ["COGNITO"]
  auth_session_validity                = 3
  id_token_validity                    = 8
  access_token_validity                = 8
  refresh_token_validity               = 1

  token_validity_units {
    id_token      = "hours"
    access_token  = "hours"
    refresh_token = "days"
  }
}

resource "aws_cognito_user_group" "role" {
  for_each     = toset(["inspector", "supervisor"])
  name         = each.key
  user_pool_id = aws_cognito_user_pool.this.id
  description  = "DustTrack ${each.key} role"
}

# Demo accounts. Passwords are generated unless set in var.demo_passwords
# (git-ignored terraform.tfvars), stored in Secrets Manager (module "secrets")
# and set as permanent, so no first-login password change is needed.
resource "random_password" "demo" {
  for_each         = var.demo_users
  length           = 20
  special          = true
  override_special = "!#%*-_=+"
  min_lower        = 2
  min_upper        = 2
  min_numeric      = 2
  min_special      = 2
}

locals {
  demo_passwords = { for k, p in random_password.demo : k => lookup(var.demo_passwords, k, p.result) }
}

resource "aws_cognito_user" "demo" {
  for_each       = var.demo_users
  user_pool_id   = aws_cognito_user_pool.this.id
  username       = each.key
  password       = local.demo_passwords[each.key]
  message_action = "SUPPRESS" # no invitation e-mail
  enabled        = true

  attributes = {
    name = each.value.display_name
  }
}

resource "aws_cognito_user_in_group" "demo" {
  for_each     = var.demo_users
  user_pool_id = aws_cognito_user_pool.this.id
  group_name   = aws_cognito_user_group.role[each.value.role].name
  username     = aws_cognito_user.demo[each.key].username
}
