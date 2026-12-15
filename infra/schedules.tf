resource "aws_cloudwatch_event_rule" "schedule" {
  for_each = local.scheduled_functions

  name                = local.fn_names[each.key]
  description         = try(each.value.schedule.description, "")
  schedule_expression = each.value.schedule.expression
}

resource "aws_cloudwatch_event_target" "schedule" {
  for_each = local.scheduled_functions

  rule      = aws_cloudwatch_event_rule.schedule[each.key].name
  target_id = each.key
  arn       = local.lambda_arn[each.key]

  depends_on = [aws_lambda_permission.schedule]
}

resource "aws_lambda_permission" "schedule" {
  for_each = local.scheduled_functions

  statement_id  = "AllowEventBridgeInvoke"
  action        = "lambda:InvokeFunction"
  function_name = local.lambda_function_name[each.key]
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.schedule[each.key].arn
}
