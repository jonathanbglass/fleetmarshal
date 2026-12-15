variable "guardrail_name" {
  description = "The name of the Bedrock Guardrail"
  type        = string
  default     = "FM-Baseline-Guardrail"
}

variable "aws_region" {
  description = "The AWS Region to deploy the Guardrail in"
  type        = string
  default     = "us-east-1"
}
