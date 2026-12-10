# HTTPS without a domain name: a self-signed certificate imported into ACM and
# attached to the ALB. Traffic is encrypted in transit; browsers show a warning
# because no public CA signed it. With a real domain, replace this module with
# an ACM-issued certificate (aws_acm_certificate + DNS validation in Route 53).

resource "tls_private_key" "this" {
  algorithm = "RSA"
  rsa_bits  = 2048
}

resource "tls_self_signed_cert" "this" {
  private_key_pem = tls_private_key.this.private_key_pem

  subject {
    common_name  = var.common_name
    organization = "DustTrack (UC07 demo)"
  }

  dns_names             = [var.common_name]
  validity_period_hours = 24 * 90
  early_renewal_hours   = 24 * 7

  allowed_uses = ["key_encipherment", "digital_signature", "server_auth"]
}

resource "aws_acm_certificate" "this" {
  private_key      = tls_private_key.this.private_key_pem
  certificate_body = tls_self_signed_cert.this.cert_pem

  lifecycle {
    create_before_destroy = true
  }
}
