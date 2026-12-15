variable "target_ou_ids" {
  description = "A list of AWS Organizations OU IDs to deploy StackSet instances and attach the enforcement SCP to"
  type        = list(string)
}

variable "aws_region" {
  description = "The target AWS Region for StackSet deployment"
  type        = string
  default     = "us-east-1"
}
