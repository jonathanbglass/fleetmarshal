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
