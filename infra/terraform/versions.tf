terraform {
  required_version = ">= 1.6.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.80"
    }
  }
}

provider "aws" {
  region = var.aws_region

  # LocalStack compatibility: set var.use_localstack = true (or run via `tflocal`)
  # to run the exact same Terraform topology at $0/month locally.
  skip_credentials_validation = var.use_localstack
  skip_metadata_api_check     = var.use_localstack
  skip_requesting_account_id  = var.use_localstack

  dynamic "endpoints" {
    for_each = var.use_localstack ? [1] : []
    content {
      cloudwatch     = var.localstack_endpoint
      dynamodb       = var.localstack_endpoint
      ec2            = var.localstack_endpoint
      iam            = var.localstack_endpoint
      kms            = var.localstack_endpoint
      logs           = var.localstack_endpoint
      secretsmanager = var.localstack_endpoint
      sts            = var.localstack_endpoint
    }
  }

  default_tags {
    tags = {
      Application = "NovaPay"
      Environment = var.environment
      ManagedBy   = "Terraform"
      Compliance  = "CBN-NDPA-2023"
    }
  }
}
