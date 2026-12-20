data "aws_caller_identity" "current" {}

# Customer-Managed KMS Key (CMK) with automatic annual rotation for DynamoDB, Secrets Manager, and CloudWatch Logs.
data "aws_iam_policy_document" "kms_policy" {
  statement {
    sid       = "AllowAccountRootAdministration"
    effect    = "Allow"
    actions   = ["kms:*"]
    resources = ["*"]

    principals {
      type        = "AWS"
      identifiers = ["arn:aws:iam::${data.aws_caller_identity.current.account_id}:root"]
    }
  }

  statement {
    sid    = "AllowCloudWatchLogsEncryption"
    effect = "Allow"
    actions = [
      "kms:Encrypt",
      "kms:Decrypt",
      "kms:ReEncrypt*",
      "kms:GenerateDataKey*",
      "kms:DescribeKey"
    ]
    resources = ["*"]

    principals {
      type        = "Service"
      identifiers = ["logs.${var.aws_region}.amazonaws.com"]
    }

    condition {
      test     = "ArnLike"
      variable = "kms:EncryptionContext:aws:logs:arn"
      values   = ["arn:aws:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:log-group:*"]
    }
  }
}

resource "aws_kms_key" "novapay" {
  description             = "NovaPay customer-managed KMS key for DynamoDB, Secrets Manager, and CloudWatch Logs."
  deletion_window_in_days = 14
  enable_key_rotation     = true
  policy                  = data.aws_iam_policy_document.kms_policy.json

  tags = {
    Name = "${local.name_prefix}-cmk"
  }
}

resource "aws_kms_alias" "novapay" {
  name          = "alias/${local.name_prefix}-cmk"
  target_key_id = aws_kms_key.novapay.key_id
}

# Primary NGN wallet ledger table (integer kobo balances, CMK encryption, PITR enabled).
resource "aws_dynamodb_table" "wallets" {
  name         = "${local.name_prefix}-wallets"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "wallet_id"

  attribute {
    name = "wallet_id"
    type = "S"
  }

  point_in_time_recovery {
    enabled = true
  }

  server_side_encryption {
    enabled     = true
    kms_key_arn = aws_kms_key.novapay.arn
  }

  tags = {
    Name = "${local.name_prefix}-wallets"
  }
}

# Atomic idempotency table with DynamoDB TTL (prevents duplicate NIBSS/USSD debits at $0 cleanup cost).
resource "aws_dynamodb_table" "idempotency" {
  name         = "${local.name_prefix}-idempotency"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "idempotency_key"

  attribute {
    name = "idempotency_key"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  point_in_time_recovery {
    enabled = true
  }

  server_side_encryption {
    enabled     = true
    kms_key_arn = aws_kms_key.novapay.arn
  }

  tags = {
    Name = "${local.name_prefix}-idempotency"
  }
}

# Runtime application log group (CMK-encrypted, 90-day audit retention).
resource "aws_cloudwatch_log_group" "wallet_api" {
  name              = "/aws/lambda/${local.name_prefix}-wallet-api"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.novapay.arn
}

# Secrets Manager resource with zero-downtime dual-secret rotation architecture:
#
# Production rotation uses AWS Secrets Manager's 4-step alternating-key lifecycle:
#   1. createSecret  -> generates a new key version labeled AWSPENDING
#   2. setSecret     -> publishes AWSPENDING alongside AWSCURRENT (dual-active window)
#   3. testSecret    -> verifies wallet API authenticates/verifies with AWSPENDING
#   4. finishSecret  -> promotes AWSPENDING -> AWSCURRENT and demotes old -> AWSPREVIOUS
#
# Because runtime verification accepts BOTH AWSCURRENT and AWSPREVIOUS during the overlap
# window, in-flight USSD (*894#) and NIBSS NIP requests experience ZERO dropped transactions.
resource "aws_secretsmanager_secret" "runtime_config" {
  name                    = "${local.name_prefix}-runtime-config"
  description             = "NovaPay runtime configuration secret (dual-slot zero-downtime rotation design; zero hardcoded credentials)."
  kms_key_id              = aws_kms_key.novapay.arn
  recovery_window_in_days = 7

  tags = {
    Name           = "${local.name_prefix}-runtime-config"
    RotationDesign = "dual-secret-alternating-window"
  }
}

resource "aws_secretsmanager_secret_version" "runtime_bootstrap" {
  secret_id = aws_secretsmanager_secret.runtime_config.id
  secret_string = jsonencode({
    schema_version        = "1"
    active_key_slot       = "AWSCURRENT"
    fallback_key_slot     = "AWSPREVIOUS"
    rotation_window_hours = 24
    notes                 = "Bootstrap metadata only; populate real signing keys out-of-band via rotation Lambda."
  })

  # Never overwrite live rotated secret versions during subsequent Terraform applies.
  lifecycle {
    ignore_changes = [secret_string]
  }
}
