# Maintainer-only role and secret for the AWS change tracker.
# Apply this module in the production tools account. The FleetMarshal deploy
# stack does not include it.
#
# Example identifiers after apply (ACCOUNT_ID is the tools account):
#   arn:aws:iam::ACCOUNT_ID:role/FleetMarshalAwsChangeTracker
#   arn:aws:secretsmanager:REGION:ACCOUNT_ID:secret:fleetmarshal/aws-change-tracker-xai

terraform {
  required_version = ">= 1.5.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0"
    }
  }
}

provider "aws" {
  region = var.aws_region
}

resource "aws_secretsmanager_secret" "xai" {
  name        = var.secret_name
  description = "xAI API key for the FleetMarshal AWS change tracker. Set the value out of band."
  kms_key_id  = var.kms_key_arn != "" ? var.kms_key_arn : null

  tags = {
    ManagedBy = "fleetmarshal-aws-change-tracker"
  }
}

resource "aws_iam_openid_connect_provider" "github" {
  count = var.create_oidc_provider ? 1 : 0

  url             = "https://token.actions.githubusercontent.com"
  client_id_list  = ["sts.amazonaws.com"]
  thumbprint_list = ["6938fd4d98bab03faadb97b34396831e3780aea1"]

  tags = {
    ManagedBy = "fleetmarshal-aws-change-tracker"
    Purpose   = "GitHub Actions OIDC for the change tracker"
  }
}

data "aws_iam_openid_connect_provider" "github" {
  count = var.create_oidc_provider ? 0 : 1
  url   = "https://token.actions.githubusercontent.com"
}

locals {
  github_oidc_provider_arn = (
    var.create_oidc_provider
    ? aws_iam_openid_connect_provider.github[0].arn
    : data.aws_iam_openid_connect_provider.github[0].arn
  )
}

resource "aws_iam_role" "tracker" {
  name        = var.role_name
  description = "GitHub Actions role for the FleetMarshal AWS change tracker"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Principal = {
          Federated = local.github_oidc_provider_arn
        }
        Action = "sts:AssumeRoleWithWebIdentity"
        Condition = {
          StringEquals = {
            "token.actions.githubusercontent.com:aud"              = "sts.amazonaws.com"
            "token.actions.githubusercontent.com:sub"              = "repo:${var.github_repository}:ref:refs/heads/${var.allowed_branch}"
            "token.actions.githubusercontent.com:job_workflow_ref" = "${var.github_repository}/.github/workflows/aws-change-tracker.yml@refs/heads/${var.allowed_branch}"
          }
        }
      }
    ]
  })

  tags = {
    ManagedBy = "fleetmarshal-aws-change-tracker"
  }
}

resource "aws_iam_role_policy" "read_xai_secret" {
  name = "ReadXaiApiKey"
  role = aws_iam_role.tracker.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat(
      [
        {
          Sid      = "ReadXaiApiKey"
          Effect   = "Allow"
          Action   = "secretsmanager:GetSecretValue"
          Resource = aws_secretsmanager_secret.xai.arn
        }
      ],
      var.kms_key_arn == "" ? [] : [
        {
          Sid      = "DecryptXaiApiKey"
          Effect   = "Allow"
          Action   = "kms:Decrypt"
          Resource = var.kms_key_arn
          Condition = {
            StringEquals = {
              "kms:ViaService" = "secretsmanager.${var.aws_region}.amazonaws.com"
            }
          }
        }
      ]
    )
  })
}
