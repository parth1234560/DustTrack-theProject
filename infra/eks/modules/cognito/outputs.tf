output "user_pool_id" {
  value = aws_cognito_user_pool.this.id
}

output "user_pool_arn" {
  value = aws_cognito_user_pool.this.arn
}

output "client_id" {
  value = aws_cognito_user_pool_client.backend.id
}

output "demo_passwords" {
  description = "username => generated password (stored in Secrets Manager)"
  value       = { for k, p in random_password.demo : k => p.result }
  sensitive   = true
}
