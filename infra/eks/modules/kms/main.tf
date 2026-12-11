# Customer-managed KMS key (rotation on) for application data at rest:
# Secrets Manager secret, EFS photo store and the Container Insights log groups.
# (EKS secrets envelope encryption has its own key, created by the EKS module.)

data "aws_iam_policy_document" "key" {
  # In a KEY policy, Resource "*" means "this key" (AWS requires that form).
  #checkov:skip=CKV_AWS_111:Key policy; "*" is scoped to this key.
  #checkov:skip=CKV_AWS_356:Key policy; "*" is scoped to this key.
  #checkov:skip=CKV_AWS_109:Key policy; "*" is scoped to this key and admin is limited to this account's IAM.
  # Default AWS key policy: lets IAM policies in this account govern the key.
  statement {
    sid       = "AccountAdministration"
    actions   = ["kms:*"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = ["arn:aws:iam::${var.account_id}:root"]
    }
  }

  # CloudWatch Logs may use the key only for this cluster's log groups.
  statement {
    sid       = "CloudWatchLogs"
    actions   = ["kms:Encrypt*", "kms:Decrypt*", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:Describe*"]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["logs.${var.region}.amazonaws.com"]
    }
    condition {
      test     = "ArnLike"
      variable = "kms:EncryptionContext:aws:logs:arn"
      values = [
        "arn:aws:logs:${var.region}:${var.account_id}:log-group:/aws/containerinsights/${var.cluster_name}/*",
        "arn:aws:logs:${var.region}:${var.account_id}:log-group:aws-waf-logs-${var.cluster_name}",
      ]
    }
  }

  # CloudTrail may encrypt log files of this account's trails (module governance).
  statement {
    sid       = "CloudTrailEncrypt"
    actions   = ["kms:GenerateDataKey*"]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["cloudtrail.amazonaws.com"]
    }
    condition {
      test     = "StringLike"
      variable = "kms:EncryptionContext:aws:cloudtrail:arn"
      values   = ["arn:aws:cloudtrail:*:${var.account_id}:trail/*"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.account_id]
    }
  }

  statement {
    sid       = "CloudTrailDescribe"
    actions   = ["kms:DescribeKey"]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["cloudtrail.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.account_id]
    }
  }

  # CloudWatch alarms publish to the KMS-encrypted SNS alarm topic. The AWS-managed
  # alias/aws/sns key cannot grant this, so alarm e-mails failed with
  # "CloudWatch Alarms does not have authorization to access the SNS topic encryption key".
  statement {
    sid       = "CloudWatchAlarmsToEncryptedSns"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey*"]
    resources = ["*"]
    principals {
      type        = "Service"
      identifiers = ["cloudwatch.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.account_id]
    }
  }
}

resource "aws_kms_key" "this" {
  description             = "${var.name} application data (Secrets Manager, EFS, logs, CloudTrail)"
  enable_key_rotation     = true
  deletion_window_in_days = 7
  policy                  = data.aws_iam_policy_document.key.json
}

resource "aws_kms_alias" "this" {
  name          = "alias/${var.name}-data"
  target_key_id = aws_kms_key.this.key_id
}
