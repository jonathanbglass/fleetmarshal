variable "github_repo" {
  description = "GitHub repository in 'owner/repo' format"
  type        = string
  default     = "your-org/fleetmarshal-policies"
}

variable "state_bucket" {
  description = "S3 bucket for Terraform state"
  type        = string
  default     = "fleetmarshal-tf-state"
}

variable "lock_table" {
  description = "DynamoDB table for Terraform state locking"
  type        = string
  default     = "fleetmarshal-tf-locks"
}

variable "region" {
  description = "AWS region"
  type        = string
  default     = "us-east-1"
}

variable "create_oidc_provider" {
  description = "Create the GitHub Actions OIDC provider. Set false when the account already has one, for example from the FleetMarshal account bootstrap stack. An account allows one provider for token.actions.githubusercontent.com."
  type        = bool
  default     = true
}
