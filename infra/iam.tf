data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "lambda" {
  name               = local.lambda_role_name
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "lambda" {
  statement {
    sid = "Logs"
    actions = [
      "logs:CreateLogGroup",
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]
    resources = [
      "arn:aws:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/lambda/${var.service}-${var.stage}-*",
      "arn:aws:logs:${var.aws_region}:${data.aws_caller_identity.current.account_id}:log-group:/aws/lambda/${var.service}-${var.stage}-*:*",
    ]
  }

  statement {
    sid = "DynamoDB"
    actions = [
      "dynamodb:Query",
      "dynamodb:Scan",
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
      "dynamodb:BatchWriteItem",
    ]
    resources = concat(
      [for table in aws_dynamodb_table.this : table.arn],
      [for table in aws_dynamodb_table.this : "${table.arn}/index/*"],
    )
  }

  # First hop only. Callers pass the connection role ARN, which the
  # product creates as FleetMarshalRole. Member-account
  # FleetMarshal-SecurityRemediation is assumed by that role, not by Lambda.
  statement {
    sid     = "AssumeCustomerRoles"
    actions = ["sts:AssumeRole"]
    resources = [
      "arn:aws:iam::*:role/FleetMarshalRole",
    ]
  }

  statement {
    sid     = "InvokeFleetFunctions"
    actions = ["lambda:InvokeFunction"]
    resources = [
      "arn:aws:lambda:${var.aws_region}:${data.aws_caller_identity.current.account_id}:function:${var.service}-${var.stage}-*",
    ]
  }

  dynamic "statement" {
    for_each = length(var.extra_lambda_invoke_arns) > 0 ? [1] : []
    content {
      sid       = "InvokeExtraFunctions"
      actions   = ["lambda:InvokeFunction"]
      resources = var.extra_lambda_invoke_arns
    }
  }

  statement {
    sid = "SendMail"
    actions = [
      "ses:SendEmail",
      "ses:SendRawEmail",
    ]
    resources = ["*"]
  }

  # User pool ARN is wildcarded so this role does not reference the pool resource.
  # The post-confirmation function uses this role, and the pool invokes that function.
  statement {
    sid = "CognitoAdmin"
    actions = [
      "cognito-idp:ListUsers",
      "cognito-idp:AdminDeleteUser",
      "cognito-idp:CreateIdentityProvider",
      "cognito-idp:DeleteIdentityProvider",
      "cognito-idp:DescribeIdentityProvider",
      "cognito-idp:UpdateIdentityProvider",
      "cognito-idp:DescribeUserPoolClient",
      "cognito-idp:UpdateUserPoolClient",
    ]
    resources = [
      "arn:aws:cognito-idp:${var.aws_region}:${data.aws_caller_identity.current.account_id}:userpool/*",
    ]
  }

  statement {
    sid     = "ReadAppParameters"
    actions = ["ssm:GetParameter"]
    resources = [
      "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter${var.github_pat_parameter}",
      "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter${var.github_app_private_key_parameter}",
      "arn:aws:ssm:${var.aws_region}:${data.aws_caller_identity.current.account_id}:parameter${var.policy_callback_token_parameter}",
    ]
  }

  statement {
    sid       = "CostExplorer"
    actions   = ["ce:GetCostAndUsage"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "lambda" {
  name   = "${local.lambda_role_name}-inline"
  role   = aws_iam_role.lambda.id
  policy = data.aws_iam_policy_document.lambda.json
}
