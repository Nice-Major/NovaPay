output "vpc_id" {
  description = "Isolated NovaPay VPC ID."
  value       = aws_vpc.novapay.id
}

output "private_subnet_ids" {
  description = "Multi-AZ private subnet IDs."
  value       = aws_subnet.private[*].id
}

output "wallet_runtime_security_group_id" {
  description = "Egress-restricted security group ID for wallet compute."
  value       = aws_security_group.wallet_runtime.id
}

output "dynamodb_vpc_endpoint_id" {
  description = "Gateway VPC Endpoint ID for private DynamoDB traffic."
  value       = aws_vpc_endpoint.dynamodb.id
}

output "wallet_table_name" {
  description = "DynamoDB wallet ledger table name."
  value       = aws_dynamodb_table.wallets.name
}

output "idempotency_table_name" {
  description = "DynamoDB idempotency table name (TTL enabled on expires_at)."
  value       = aws_dynamodb_table.idempotency.name
}

output "runtime_secret_arn" {
  description = "Secrets Manager ARN for runtime configuration."
  value       = aws_secretsmanager_secret.runtime_config.arn
}

output "kms_key_arn" {
  description = "Customer-managed KMS key ARN."
  value       = aws_kms_key.novapay.arn
}

output "wallet_runtime_role_arn" {
  description = "Least-privilege runtime IAM role ARN."
  value       = aws_iam_role.wallet_runtime.arn
}
