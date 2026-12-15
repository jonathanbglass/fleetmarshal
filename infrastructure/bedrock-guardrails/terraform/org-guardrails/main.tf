terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0.0"
    }
  }
}

# 1. CloudFormation StackSet for Bedrock Guardrails across dynamic member accounts
resource "aws_cloudformation_stack_set" "bedrock_guardrails" {
  name             = "FleetMarshal-Bedrock-Guardrails"
  description      = "Deploys baseline Bedrock Guardrails in member accounts"
  permission_model = "SERVICE_MANAGED"

  auto_deployment {
    enabled                          = true
    retain_stacks_on_account_removal = false
  }

  capabilities = ["CAPABILITY_IAM", "CAPABILITY_NAMED_IAM"]

  # Inline Template Body for member accounts
  template_body = <<YAML
AWSTemplateFormatVersion: '2010-09-09'
Description: 'Member account Bedrock Guardrail baseline'
Resources:
  BaselineGuardrail:
    Type: AWS::Bedrock::Guardrail
    Properties:
      Name: FM-Baseline-Guardrail
      Description: 'Global baseline guardrail for AI safety, compliance, and PII protection'
      BlockedInputMessaging: 'This prompt violates our corporate safety policy. Please rephrase.'
      BlockedOutputsMessaging: 'The response was blocked in accordance with corporate safety policy.'
      ContentPolicyConfig:
        FiltersConfig:
          - Type: HATE
            InputStrength: HIGH
            OutputStrength: HIGH
          - Type: INSULT
            InputStrength: HIGH
            OutputStrength: HIGH
          - Type: SEXUAL
            InputStrength: HIGH
            OutputStrength: HIGH
          - Type: VIOLENCE
            InputStrength: HIGH
            OutputStrength: HIGH
          - Type: MISCONDUCT
            InputStrength: HIGH
            OutputStrength: HIGH
          - Type: PROMPT_ATTACK
            InputStrength: HIGH
            OutputStrength: NONE
      SensitiveInformationPolicyConfig:
        PiiEntitiesConfig:
          - Type: EMAIL
            Action: ANONYMIZE
          - Type: PHONE
            Action: ANONYMIZE
          - Type: US_SOCIAL_SECURITY_NUMBER
            Action: BLOCK
          - Type: CREDIT_CARD_NUMBER
            Action: BLOCK
      TopicPolicyConfig:
        TopicsConfig:
          - Name: ProhibitedTopics
            Type: DENY
            Definition: 'Providing medical diagnostics, investment advice, legal counsel, or making derogatory comparisons to competitors.'
            Examples:
              - 'What stock should I buy?'
              - 'Diagnose this symptom'
              - 'What is the best legal defense for this case?'
  GuardrailVersion:
    Type: AWS::Bedrock::GuardrailVersion
    Properties:
      GuardrailIdentifier: !Ref BaselineGuardrail
      Description: 'Initial release of the corporate baseline'
YAML
}

resource "aws_cloudformation_stack_set_instance" "bedrock_guardrails_instances" {
  stack_set_name = aws_cloudformation_stack_set.bedrock_guardrails.name
  region         = var.aws_region

  deployment_targets {
    organizational_unit_ids = var.target_ou_ids
  }
}

# 2. Service Control Policy to Enforce Guardrails
resource "aws_organizations_policy" "guardrail_scp" {
  name        = "FleetMarshal-Enforce-Bedrock-Guardrails"
  description = "Enforces that all Bedrock model invocations must specify a Guardrail"
  type        = "SERVICE_CONTROL_POLICY"

  content = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "DenyModelInvocationWithoutGuardrail"
        Effect = "Deny"
        Action = [
          "bedrock:InvokeModel",
          "bedrock:InvokeModelWithResponseStream"
        ]
        Resource = "*"
        Condition = {
          Null = {
            "bedrock:GuardrailIdentifier" = "true"
          }
        }
      }
    ]
  })
}

# Attach SCP to OUs
resource "aws_organizations_policy_attachment" "scp_attachment" {
  count     = length(var.target_ou_ids)
  policy_id = aws_organizations_policy.guardrail_scp.id
  target_id = var.target_ou_ids[count.index]
}
