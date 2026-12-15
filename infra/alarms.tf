resource "aws_cloudwatch_metric_alarm" "lambda_errors" {
  for_each = local.error_alarms

  alarm_name          = "${var.service}-${var.stage}-${each.key}-errors"
  alarm_description   = each.value
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"

  dimensions = {
    FunctionName = local.lambda_function_name[each.key]
  }
}
