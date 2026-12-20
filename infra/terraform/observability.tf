# CloudWatch Metric Filters & Alarms matching monitoring/prometheus/alerts.yml (5% error-rate SLO).
locals {
  metrics_namespace = "NovaPay/${var.environment}"
}

resource "aws_cloudwatch_log_metric_filter" "http_requests" {
  name           = "${local.name_prefix}-http-requests"
  log_group_name = aws_cloudwatch_log_group.wallet_api.name
  pattern        = "{ $.event = \"http_request\" }"

  metric_transformation {
    name          = "HttpRequestsTotal"
    namespace     = local.metrics_namespace
    value         = "1"
    default_value = "0"
  }
}

resource "aws_cloudwatch_log_metric_filter" "http_errors" {
  name           = "${local.name_prefix}-http-errors"
  log_group_name = aws_cloudwatch_log_group.wallet_api.name
  pattern        = "{ $.event = \"http_request\" && $.status >= 400 }"

  metric_transformation {
    name          = "HttpErrorsTotal"
    namespace     = local.metrics_namespace
    value         = "1"
    default_value = "0"
  }
}

resource "aws_cloudwatch_log_metric_filter" "datastore_unavailable" {
  name           = "${local.name_prefix}-datastore-503"
  log_group_name = aws_cloudwatch_log_group.wallet_api.name
  pattern        = "{ $.event = \"http_request\" && $.status = 503 }"

  metric_transformation {
    name          = "DatastoreUnavailable503"
    namespace     = local.metrics_namespace
    value         = "1"
    default_value = "0"
  }
}

# Mirrors Prometheus alert NovaPayHighErrorRate (> 5% HTTP errors over 5 minutes).
resource "aws_cloudwatch_metric_alarm" "high_error_rate" {
  alarm_name          = "${local.name_prefix}-high-error-rate"
  alarm_description   = "Triggers when NovaPay HTTP error ratio exceeds 5% over a 5-minute window (matches Prometheus NovaPayHighErrorRate)."
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  threshold           = 5
  treat_missing_data  = "notBreaching"

  metric_query {
    id          = "error_rate_pct"
    expression  = "IF(requests > 0, (errors / requests) * 100, 0)"
    label       = "HTTP Error Rate (%)"
    return_data = true
  }

  metric_query {
    id = "errors"
    metric {
      metric_name = aws_cloudwatch_log_metric_filter.http_errors.metric_transformation[0].name
      namespace   = local.metrics_namespace
      period      = 300
      stat        = "Sum"
    }
  }

  metric_query {
    id = "requests"
    metric {
      metric_name = aws_cloudwatch_log_metric_filter.http_requests.metric_transformation[0].name
      namespace   = local.metrics_namespace
      period      = 300
      stat        = "Sum"
    }
  }

  tags = {
    Name = "${local.name_prefix}-high-error-rate"
  }
}

# Immediate alert when DynamoDB / idempotency outage causes fail-closed 503 responses.
resource "aws_cloudwatch_metric_alarm" "datastore_unavailable_503" {
  alarm_name          = "${local.name_prefix}-datastore-503-spike"
  alarm_description   = "Triggers when NovaPay returns >= 3 HTTP 503 responses in 1 minute (DynamoDB outage or throttling)."
  comparison_operator = "GreaterThanOrEqualToThreshold"
  evaluation_periods  = 1
  metric_name         = aws_cloudwatch_log_metric_filter.datastore_unavailable.metric_transformation[0].name
  namespace           = local.metrics_namespace
  period              = 60
  statistic           = "Sum"
  threshold           = 3
  treat_missing_data  = "notBreaching"

  tags = {
    Name = "${local.name_prefix}-datastore-503-spike"
  }
}
