# Least-privilege runtime IAM role for NovaPay wallet compute (zero '*' resource wildcards).
data "aws_iam_policy_document" "wallet_runtime_assume" {
  statement {
    sid     = "AllowLambdaAssumeRole"
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "wallet_runtime" {
  name               = "${local.name_prefix}-wallet-runtime-role"
  assume_role_policy = data.aws_iam_policy_document.wallet_runtime_assume.json

  tags = {
    Name = "${local.name_prefix}-wallet-runtime-role"
  }
}

data "aws_iam_policy_document" "wallet_runtime_permissions" {
  statement {
    sid    = "WalletTableReadDebitAndHealthCheck"
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:UpdateItem",
      "dynamodb:DescribeTable"
    ]
    resources = [aws_dynamodb_table.wallets.arn]
  }

  statement {
    sid    = "IdempotencyTableAtomicLock"
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem"
    ]
    resources = [aws_dynamodb_table.idempotency.arn]
  }

  statement {
    sid       = "ReadRuntimeSecretOnly"
    effect    = "Allow"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.runtime_config.arn]
  }

  statement {
    sid    = "UseNovaPayKmsKeyOnly"
    effect = "Allow"
    actions = [
      "kms:Decrypt",
      "kms:GenerateDataKey"
    ]
    resources = [aws_kms_key.novapay.arn]
  }

  statement {
    sid    = "WriteWalletApiLogsOnly"
    effect = "Allow"
    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents"
    ]
    resources = ["${aws_cloudwatch_log_group.wallet_api.arn}:*"]
  }
}

resource "aws_iam_role_policy" "wallet_runtime" {
  name   = "${local.name_prefix}-wallet-runtime-policy"
  role   = aws_iam_role.wallet_runtime.id
  policy = data.aws_iam_policy_document.wallet_runtime_permissions.json
}

# Dedicated least-privilege IAM role for VPC Flow Logs delivery.
data "aws_iam_policy_document" "vpc_flow_logs_assume" {
  statement {
    sid     = "AllowVpcFlowLogsAssume"
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["vpc-flow-logs.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "vpc_flow_logs" {
  name               = "${local.name_prefix}-vpc-flow-logs-role"
  assume_role_policy = data.aws_iam_policy_document.vpc_flow_logs_assume.json
}

data "aws_iam_policy_document" "vpc_flow_logs_permissions" {
  statement {
    sid    = "DeliverFlowLogsToDedicatedGroupOnly"
    effect = "Allow"
    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
      "logs:DescribeLogStreams"
    ]
    resources = ["${aws_cloudwatch_log_group.vpc_flow_logs.arn}:*"]
  }
}

resource "aws_iam_role_policy" "vpc_flow_logs" {
  name   = "${local.name_prefix}-vpc-flow-logs-policy"
  role   = aws_iam_role.vpc_flow_logs.id
  policy = data.aws_iam_policy_document.vpc_flow_logs_permissions.json
}
