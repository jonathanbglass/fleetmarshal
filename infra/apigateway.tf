resource "aws_api_gateway_rest_api" "api" {
  name        = "${var.service}-${var.stage}"
  description = "${var.service} ${var.stage} API"

  endpoint_configuration {
    types = ["EDGE"]
  }
}

resource "aws_api_gateway_authorizer" "cognito" {
  name            = "APIAuthorizer"
  rest_api_id     = aws_api_gateway_rest_api.api.id
  type            = "COGNITO_USER_POOLS"
  provider_arns   = [aws_cognito_user_pool.this.arn]
  identity_source = "method.request.header.Authorization"
}

resource "aws_api_gateway_resource" "depth1" {
  for_each = local.api_paths_by_depth[1]

  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_rest_api.api.root_resource_id
  path_part   = each.value.part
}

resource "aws_api_gateway_resource" "depth2" {
  for_each = local.api_paths_by_depth[2]

  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_resource.depth1[each.value.parent].id
  path_part   = each.value.part
}

resource "aws_api_gateway_resource" "depth3" {
  for_each = local.api_paths_by_depth[3]

  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_resource.depth2[each.value.parent].id
  path_part   = each.value.part
}

resource "aws_api_gateway_resource" "depth4" {
  for_each = local.api_paths_by_depth[4]

  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_resource.depth3[each.value.parent].id
  path_part   = each.value.part
}

resource "aws_api_gateway_resource" "depth5" {
  for_each = local.api_paths_by_depth[5]

  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_resource.depth4[each.value.parent].id
  path_part   = each.value.part
}

resource "aws_api_gateway_resource" "depth6" {
  for_each = local.api_paths_by_depth[6]

  rest_api_id = aws_api_gateway_rest_api.api.id
  parent_id   = aws_api_gateway_resource.depth5[each.value.parent].id
  path_part   = each.value.part
}

locals {
  api_resource_ids = merge(
    { for key, resource in aws_api_gateway_resource.depth1 : key => resource.id },
    { for key, resource in aws_api_gateway_resource.depth2 : key => resource.id },
    { for key, resource in aws_api_gateway_resource.depth3 : key => resource.id },
    { for key, resource in aws_api_gateway_resource.depth4 : key => resource.id },
    { for key, resource in aws_api_gateway_resource.depth5 : key => resource.id },
    { for key, resource in aws_api_gateway_resource.depth6 : key => resource.id },
  )
}

resource "aws_api_gateway_method" "route" {
  for_each = local.routes_by_key

  rest_api_id   = aws_api_gateway_rest_api.api.id
  resource_id   = local.api_resource_ids[each.value.path]
  http_method   = each.value.method
  authorization = each.value.auth ? "COGNITO_USER_POOLS" : "NONE"
  authorizer_id = each.value.auth ? aws_api_gateway_authorizer.cognito.id : null
}

resource "aws_api_gateway_integration" "route" {
  for_each = local.routes_by_key

  rest_api_id             = aws_api_gateway_rest_api.api.id
  resource_id             = local.api_resource_ids[each.value.path]
  http_method             = aws_api_gateway_method.route[each.key].http_method
  integration_http_method = "POST"
  type                    = "AWS_PROXY"
  uri                     = local.lambda_invoke_arn[each.value.function]
}

resource "aws_api_gateway_method" "options" {
  for_each = local.api_paths

  rest_api_id   = aws_api_gateway_rest_api.api.id
  resource_id   = local.api_resource_ids[each.key]
  http_method   = "OPTIONS"
  authorization = "NONE"
}

resource "aws_api_gateway_integration" "options" {
  for_each = local.api_paths

  rest_api_id = aws_api_gateway_rest_api.api.id
  resource_id = local.api_resource_ids[each.key]
  http_method = aws_api_gateway_method.options[each.key].http_method
  type        = "MOCK"

  request_templates = {
    "application/json" = "{\"statusCode\": 200}"
  }
}

resource "aws_api_gateway_method_response" "options" {
  for_each = local.api_paths

  rest_api_id = aws_api_gateway_rest_api.api.id
  resource_id = local.api_resource_ids[each.key]
  http_method = aws_api_gateway_method.options[each.key].http_method
  status_code = "200"

  response_parameters = {
    "method.response.header.Access-Control-Allow-Headers" = true
    "method.response.header.Access-Control-Allow-Methods" = true
    "method.response.header.Access-Control-Allow-Origin"  = true
  }

  response_models = {
    "application/json" = "Empty"
  }
}

resource "aws_api_gateway_integration_response" "options" {
  for_each = local.api_paths

  rest_api_id = aws_api_gateway_rest_api.api.id
  resource_id = local.api_resource_ids[each.key]
  http_method = aws_api_gateway_method.options[each.key].http_method
  status_code = aws_api_gateway_method_response.options[each.key].status_code

  response_parameters = {
    "method.response.header.Access-Control-Allow-Headers" = "'Content-Type,X-Amz-Date,Authorization,X-Api-Key,X-Amz-Security-Token,X-Amz-User-Agent'"
    "method.response.header.Access-Control-Allow-Methods" = "'${join(",", local.methods_by_path[each.key])}'"
    "method.response.header.Access-Control-Allow-Origin"  = "'*'"
  }

  depends_on = [aws_api_gateway_integration.options]
}

resource "aws_api_gateway_gateway_response" "default_4xx" {
  rest_api_id   = aws_api_gateway_rest_api.api.id
  response_type = "DEFAULT_4XX"

  response_parameters = {
    "gatewayresponse.header.Access-Control-Allow-Origin"  = "'*'"
    "gatewayresponse.header.Access-Control-Allow-Headers" = "'Content-Type,X-Amz-Date,Authorization,X-Api-Key,X-Amz-Security-Token,X-Amz-User-Agent'"
  }
}

resource "aws_api_gateway_gateway_response" "default_5xx" {
  rest_api_id   = aws_api_gateway_rest_api.api.id
  response_type = "DEFAULT_5XX"

  response_parameters = {
    "gatewayresponse.header.Access-Control-Allow-Origin"  = "'*'"
    "gatewayresponse.header.Access-Control-Allow-Headers" = "'Content-Type,X-Amz-Date,Authorization,X-Api-Key,X-Amz-Security-Token,X-Amz-User-Agent'"
  }
}

resource "aws_api_gateway_deployment" "this" {
  rest_api_id = aws_api_gateway_rest_api.api.id

  triggers = {
    redeployment = sha1(jsonencode({
      routes       = local.routes_by_key
      methods      = [for key, method in aws_api_gateway_method.route : method.id]
      integrations = [for key, integration in aws_api_gateway_integration.route : integration.id]
      options      = [for key, integration in aws_api_gateway_integration_response.options : integration.id]
      authorizer   = aws_api_gateway_authorizer.cognito.id
      gateway      = [aws_api_gateway_gateway_response.default_4xx.id, aws_api_gateway_gateway_response.default_5xx.id]
    }))
  }

  lifecycle {
    create_before_destroy = true
  }

  depends_on = [
    aws_api_gateway_integration.route,
    aws_api_gateway_integration_response.options,
  ]
}

resource "aws_api_gateway_stage" "this" {
  rest_api_id   = aws_api_gateway_rest_api.api.id
  deployment_id = aws_api_gateway_deployment.this.id
  stage_name    = var.stage
}

resource "aws_lambda_permission" "apigw" {
  for_each = local.http_functions

  statement_id  = "AllowAPIGatewayInvoke"
  action        = "lambda:InvokeFunction"
  function_name = local.lambda_function_name[each.key]
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.api.execution_arn}/*/*/*"
}
