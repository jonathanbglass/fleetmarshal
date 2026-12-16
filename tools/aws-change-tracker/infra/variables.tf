variable "github_repository" {
  description = "GitHub repository allowed to assume the role, as owner/name."
  type        = string

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "github_repository must look like owner/name."
  }
}

variable "aws_region" {
  description = "Region of the secret. The workflow assumes the role in this region."
  type        = string
  default     = "us-east-1"
}

variable "role_name" {
  description = "Name of the IAM role GitHub Actions assumes."
  type        = string
  default     = "FleetMarshalAwsChangeTracker"
}

variable "secret_name" {
  description = "Secrets Manager name that holds the raw xAI API key."
  type        = string
  default     = "fleetmarshal/aws-change-tracker-xai"
}

variable "allowed_branch" {
  description = "Branch that may assume the role. Scheduled runs use the default branch."
  type        = string
  default     = "main"
}

variable "create_oidc_provider" {
  description = "Create the GitHub OIDC provider. Leave false when the tools account already has one."
  type        = bool
  default     = false
}

variable "kms_key_arn" {
  description = "Optional customer-managed key ARN for the secret. Leave empty to use the AWS managed key for Secrets Manager. Example: arn:aws:kms:us-east-1:ACCOUNT_ID:key/KEY_ID"
  type        = string
  default     = ""
}
