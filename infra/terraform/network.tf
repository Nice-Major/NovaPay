data "aws_availability_zones" "available" {
  state = "available"
}

locals {
  name_prefix = "${var.project_name}-${var.environment}"
  azs         = length(var.availability_zones) >= 2 ? var.availability_zones : slice(data.aws_availability_zones.available.names, 0, 2)
}

# Isolated VPC with zero Internet Gateway and zero public subnets.
resource "aws_vpc" "novapay" {
  cidr_block           = var.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true

  tags = {
    Name = "${local.name_prefix}-vpc"
  }
}

# Lock down the VPC default security group (zero ingress, zero egress — satisfies CIS & Trivy AVD-AWS-0101).
resource "aws_default_security_group" "default" {
  vpc_id = aws_vpc.novapay.id

  tags = {
    Name = "${local.name_prefix}-default-sg-locked"
  }
}

# Two multi-AZ private subnets for wallet compute workloads (no public IP assignment).
resource "aws_subnet" "private" {
  count                   = length(var.private_subnet_cidrs)
  vpc_id                  = aws_vpc.novapay.id
  cidr_block              = var.private_subnet_cidrs[count.index]
  availability_zone       = local.azs[count.index]
  map_public_ip_on_launch = false

  tags = {
    Name = "${local.name_prefix}-private-${count.index + 1}"
    Tier = "private"
  }
}

resource "aws_route_table" "private" {
  vpc_id = aws_vpc.novapay.id

  tags = {
    Name = "${local.name_prefix}-private-rt"
  }
}

resource "aws_route_table_association" "private" {
  count          = length(aws_subnet.private)
  subnet_id      = aws_subnet.private[count.index].id
  route_table_id = aws_route_table.private.id
}

# Security group for the NovaPay wallet runtime (zero ingress; HTTPS egress strictly to VPC endpoints/DynamoDB).
resource "aws_security_group" "wallet_runtime" {
  name        = "${local.name_prefix}-wallet-runtime-sg"
  description = "Least-privilege security group for NovaPay wallet runtime inside private subnets."
  vpc_id      = aws_vpc.novapay.id

  tags = {
    Name = "${local.name_prefix}-wallet-runtime-sg"
  }
}

# Gateway VPC Endpoint for DynamoDB ($0/hour on AWS) keeps ledger traffic off the public internet.
resource "aws_vpc_endpoint" "dynamodb" {
  vpc_id            = aws_vpc.novapay.id
  service_name      = "com.amazonaws.${var.aws_region}.dynamodb"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [aws_route_table.private.id]

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "AllowNovaPayTablesOnly"
        Effect    = "Allow"
        Principal = "*"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:PutItem",
          "dynamodb:UpdateItem",
          "dynamodb:DeleteItem",
          "dynamodb:DescribeTable"
        ]
        Resource = [
          aws_dynamodb_table.wallets.arn,
          aws_dynamodb_table.idempotency.arn
        ]
      }
    ]
  })

  tags = {
    Name = "${local.name_prefix}-dynamodb-vpce"
  }
}

# Allow wallet runtime HTTPS egress strictly to the DynamoDB Gateway VPC Endpoint prefix list.
resource "aws_vpc_security_group_egress_rule" "wallet_to_dynamodb" {
  security_group_id = aws_security_group.wallet_runtime.id
  description       = "Allow HTTPS egress only to the DynamoDB Gateway VPC Endpoint."
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
  prefix_list_id    = aws_vpc_endpoint.dynamodb.prefix_list_id
}

# Allow wallet runtime HTTPS egress strictly to Interface VPC Endpoints inside the VPC CIDR.
resource "aws_vpc_security_group_egress_rule" "wallet_to_vpc_endpoints" {
  security_group_id = aws_security_group.wallet_runtime.id
  description       = "Allow HTTPS egress to PrivateLink Interface VPC Endpoints inside the VPC."
  from_port         = 443
  to_port           = 443
  ip_protocol       = "tcp"
  cidr_ipv4         = var.vpc_cidr
}

# Dedicated Security Group for Interface VPC Endpoints (accepts HTTPS strictly from wallet_runtime SG).
resource "aws_security_group" "vpc_endpoints" {
  name        = "${local.name_prefix}-vpce-sg"
  description = "Restricts PrivateLink Interface VPC Endpoints to HTTPS traffic from wallet runtime SG only."
  vpc_id      = aws_vpc.novapay.id

  tags = {
    Name = "${local.name_prefix}-vpce-sg"
  }
}

resource "aws_vpc_security_group_ingress_rule" "vpce_https_from_wallet" {
  security_group_id            = aws_security_group.vpc_endpoints.id
  description                  = "Allow HTTPS from NovaPay wallet runtime security group only."
  from_port                    = 443
  to_port                      = 443
  ip_protocol                  = "tcp"
  referenced_security_group_id = aws_security_group.wallet_runtime.id
}

# PrivateLink Interface Endpoint for Secrets Manager (enabled in prod; optional in $0 Free Tier / LocalStack Hobby).
resource "aws_vpc_endpoint" "secretsmanager" {
  count               = var.enable_interface_endpoints ? 1 : 0
  vpc_id              = aws_vpc.novapay.id
  service_name        = "com.amazonaws.${var.aws_region}.secretsmanager"
  vpc_endpoint_type   = "Interface"
  subnet_ids          = aws_subnet.private[*].id
  security_group_ids  = [aws_security_group.vpc_endpoints.id]
  private_dns_enabled = true

  tags = {
    Name = "${local.name_prefix}-secretsmanager-vpce"
  }
}

# Encrypted CloudWatch Log Group and VPC Flow Logs for network auditability (Trivy AVD-AWS-0178).
resource "aws_cloudwatch_log_group" "vpc_flow_logs" {
  name              = "/aws/vpc/${local.name_prefix}-flow-logs"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.novapay.arn
}

resource "aws_flow_log" "vpc" {
  count                = var.enable_vpc_flow_logs ? 1 : 0
  vpc_id               = aws_vpc.novapay.id
  traffic_type         = "ALL"
  log_destination_type = "cloud-watch-logs"
  log_destination      = aws_cloudwatch_log_group.vpc_flow_logs.arn
  iam_role_arn         = aws_iam_role.vpc_flow_logs.arn

  tags = {
    Name = "${local.name_prefix}-vpc-flow-logs"
  }
}
