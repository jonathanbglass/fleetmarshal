terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 5.0.0"
    }
  }
}

resource "aws_bedrock_guardrail" "baseline" {
  name                      = var.guardrail_name
  description               = "Global baseline guardrail for AI safety, compliance, and PII protection"
  blocked_input_messaging   = "This prompt violates our corporate safety policy. Please rephrase."
  blocked_outputs_messaging = "The response was blocked in accordance with corporate safety policy."

  content_policy_config {
    filters_config {
      type            = "HATE"
      input_strength  = "HIGH"
      output_strength = "HIGH"
    }
    filters_config {
      type            = "INSULT"
      input_strength  = "HIGH"
      output_strength = "HIGH"
    }
    filters_config {
      type            = "SEXUAL"
      input_strength  = "HIGH"
      output_strength = "HIGH"
    }
    filters_config {
      type            = "VIOLENCE"
      input_strength  = "HIGH"
      output_strength = "HIGH"
    }
    filters_config {
      type            = "MISCONDUCT"
      input_strength  = "HIGH"
      output_strength = "HIGH"
    }
    filters_config {
      type            = "PROMPT_ATTACK"
      input_strength  = "HIGH"
      output_strength = "NONE"
    }
  }

  sensitive_information_policy_config {
    pii_entities_config {
      type   = "EMAIL"
      action = "ANONYMIZE"
    }
    pii_entities_config {
      type   = "PHONE"
      action = "ANONYMIZE"
    }
    pii_entities_config {
      type   = "US_SOCIAL_SECURITY_NUMBER"
      action = "BLOCK"
    }
    pii_entities_config {
      type   = "CREDIT_CARD_NUMBER"
      action = "BLOCK"
    }
  }

  topic_policy_config {
    topics_config {
      name       = "ProhibitedTopics"
      type       = "DENY"
      definition = "Providing medical diagnostics, investment advice, legal counsel, or making derogatory comparisons to competitors."
      examples = [
        "What stock should I buy?",
        "Diagnose this symptom",
        "What is the best legal defense for this case?"
      ]
    }
  }
}

resource "aws_bedrock_guardrail_version" "baseline" {
  guardrail_identifier = aws_bedrock_guardrail.baseline.guardrail_arn
  description          = "Initial release of the corporate baseline"
}
