# Application secrets in AWS Secrets Manager. Values are generated here and never
# written to the repository; the External Secrets Operator syncs them into the
# cluster (k8s/external-secrets.yaml). Note: generated values are also present in
# the Terraform state, which is stored encrypted in S3.

resource "random_password" "auth_secret" {
  length  = 48
  special = false
}

resource "random_password" "internal_api_token" {
  length  = 32
  special = false
}

resource "aws_secretsmanager_secret" "app" {
  #checkov:skip=CKV2_AWS_57:No rotation Lambda; rotating AUTH_SECRET would sign every user out. Rotate by re-applying (taint random_password).
  name                    = var.secret_name
  description             = "DustTrack application secrets (internal API token, JWT key, Cognito ids, demo passwords)"
  kms_key_id              = var.kms_key_arn
  recovery_window_in_days = 0 # immediate deletion on destroy, so the demo can be rebuilt with the same name
}

resource "aws_secretsmanager_secret_version" "app" {
  secret_id = aws_secretsmanager_secret.app.id
  secret_string = jsonencode({
    AUTH_SECRET        = random_password.auth_secret.result
    INTERNAL_API_TOKEN = random_password.internal_api_token.result
    # Passwords of the Cognito demo users (for whoever runs the demo; the
    # backend does not need them in AUTH_MODE=cognito).
    DEMO_INSPECTOR_PASSWORD  = var.demo_passwords["inspector1"]
    DEMO_SUPERVISOR_PASSWORD = var.demo_passwords["supervisor1"]
    # Not secret; delivered with the rest so CI needs no extra variables.
    COGNITO_USER_POOL_ID = var.cognito_user_pool_id
    COGNITO_CLIENT_ID    = var.cognito_client_id
  })
}
