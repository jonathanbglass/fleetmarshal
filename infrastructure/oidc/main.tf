# infrastructure/oidc — GitHub Actions OIDC Provider + Pipeline IAM Role
#
# This module sets up the trust relationship between GitHub Actions and
# the FleetMarshal AWS account so the pipeline can assume a role without
# static credentials.
#
# Deploy once in the FleetMarshal management account. Each customer
# account gets its OWN role via the onboarding CloudFormation/Terraform
# that FleetMarshal already deploys (FleetMarshal-SecurityRemediation).

terraform {
  required_version = ">= 1.5"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0"
    }
  }
}

# --- OIDC Provider ---
# GitHub's OIDC provider — only ONE per account (shared across all repos).
# The account bootstrap stack creates the same provider. Set
# create_oidc_provider = false to reuse it instead of colliding.

resource "aws_iam_openid_connect_provider" "github" {
  count = var.create_oidc_provider ? 1 : 0

  url             = "https://token.actions.githubusercontent.com"
  client_id_list  = ["sts.amazonaws.com"]
  thumbprint_list = ["6938fd4d98bab03faadb97b34396831e3780aea1"]

  tags = {
    ManagedBy = "FleetMarshal"
    Purpose   = "GitHub Actions OIDC Federation"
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

# --- Pipeline IAM Role ---
# This role is assumed by GitHub Actions in the policies repo.
# It needs:
#   1. Permission to assume roles in customer management accounts
#   2. Access to the Terraform state S3 bucket + DynamoDB lock table

resource "aws_iam_role" "pipeline" {
  name        = "FleetMarshal-Pipeline"
  description = "Assumed by GitHub Actions for the fleetmarshal-policies repo"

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
            "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
          }
          StringLike = {
            # Only the policies repo can assume this role
            "token.actions.githubusercontent.com:sub" = "repo:${var.github_repo}:*"
          }
        }
      }
    ]
  })

  tags = {
    ManagedBy = "FleetMarshal"
  }
}

# --- Policy: Terraform State Access ---

resource "aws_iam_role_policy" "tf_state" {
  name = "TerraformStateAccess"
  role = aws_iam_role.pipeline.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "S3StateAccess"
        Effect = "Allow"
        Action = [
          "s3:GetObject",
          "s3:PutObject",
          "s3:DeleteObject",
          "s3:ListBucket",
        ]
        Resource = [
          "arn:aws:s3:::${var.state_bucket}",
          "arn:aws:s3:::${var.state_bucket}/*",
        ]
      },
      {
        Sid    = "DynamoDBLocking"
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:PutItem",
          "dynamodb:DeleteItem",
        ]
        Resource = "arn:aws:dynamodb:${var.region}:${data.aws_caller_identity.current.account_id}:table/${var.lock_table}"
      }
    ]
  })
}

# --- Policy: Cross-Account Role Assumption ---
# Pipeline assumes the FleetMarshal-SecurityRemediation role in each
# customer's management account to manage their resources.

resource "aws_iam_role_policy" "cross_account" {
  name = "CrossAccountAssume"
  role = aws_iam_role.pipeline.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "AssumeCustomerRoles"
        Effect = "Allow"
        Action = "sts:AssumeRole"
        # Allow both role naming conventions used in customer accounts
        Resource = [
          "arn:aws:iam::*:role/FleetMarshalRole",
          "arn:aws:iam::*:role/FleetMarshal-SecurityRemediation",
          "arn:aws:iam::*:role/svcFleetMarshal",
        ]
      }
    ]
  })
}

# --- Policy: Organizations Read (for account discovery) ---
# SCP create, update, attach, detach, and delete run as the customer
# management role. providers.tf assume_role sends those calls to
# FleetMarshalRole, whose template already allows them. This role is not
# in the customer organization, so it does not get those write actions.

resource "aws_iam_role_policy" "organizations" {
  name = "OrganizationsRead"
  role = aws_iam_role.pipeline.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "OrgRead"
        Effect = "Allow"
        Action = [
          "organizations:ListAccounts",
          "organizations:DescribeOrganization",
          "organizations:ListRoots",
          "organizations:ListOrganizationalUnitsForParent",
          "organizations:ListAccountsForParent",
          "organizations:ListPolicies",
        ]
        Resource = "*"
      }
    ]
  })
}

data "aws_caller_identity" "current" {}
