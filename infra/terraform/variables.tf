variable "aws_region" {
  description = "Primary AWS region. Use af-south-1 (Cape Town) for lowest latency to Nigeria or eu-west-1 (Ireland) for adequacy-aligned fallback."
  type        = string
  default     = "eu-west-1"

  validation {
    condition     = contains(["af-south-1", "eu-west-1", "eu-central-1", "us-east-1"], var.aws_region)
    error_message = "aws_region must be one of the NDPA/CBN-reviewed regions: af-south-1, eu-west-1, eu-central-1, or us-east-1 (local dev)."
  }
}

variable "environment" {
  description = "Deployment environment label (local, staging, prod)."
  type        = string
  default     = "staging"

  validation {
    condition     = contains(["local", "staging", "prod"], var.environment)
    error_message = "environment must be local, staging, or prod."
  }
}

variable "project_name" {
  description = "Resource name prefix."
  type        = string
  default     = "novapay"
}

variable "vpc_cidr" {
  description = "RFC1918 CIDR block for the isolated NovaPay VPC."
  type        = string
  default     = "10.42.0.0/16"
}

variable "private_subnet_cidrs" {
  description = "Two private subnets across distinct Availability Zones (no public IPs, no Internet Gateway)."
  type        = list(string)
  default     = ["10.42.10.0/24", "10.42.20.0/24"]
}

variable "availability_zones" {
  description = "Optional explicit AZ list; if empty, first two available AZs in the region are used."
  type        = list(string)
  default     = []
}

variable "enable_interface_endpoints" {
  description = "Provision PrivateLink Interface VPC Endpoints (Secrets Manager). Default false keeps AWS Free Tier & LocalStack Hobby at $0/mo; set true in production."
  type        = bool
  default     = false
}

variable "enable_vpc_flow_logs" {
  description = "Stream VPC Flow Logs to an encrypted CloudWatch Log Group for network forensic auditability."
  type        = bool
  default     = true
}

variable "log_retention_days" {
  description = "CloudWatch log retention in days (minimum 90 days for fintech audit baseline)."
  type        = number
  default     = 90
}

variable "use_localstack" {
  description = "Set true when targeting LocalStack without tflocal wrapper."
  type        = bool
  default     = false
}

variable "localstack_endpoint" {
  description = "LocalStack unified edge endpoint URL."
  type        = string
  default     = "http://localhost:4566"
}
