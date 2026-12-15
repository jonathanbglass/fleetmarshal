variable "aws_region" {
  type        = string
  default     = "us-east-1"
  description = "Region for the state bucket. Must match the main stack backend region."
}

variable "state_bucket_name" {
  type        = string
  description = "Globally unique bucket name for OpenTofu state. No default on purpose."
}

variable "state_key" {
  type        = string
  default     = "fleetmarshal/terraform.tfstate"
  description = "State object key. Lock object versions under <key>.tflock expire early."
}
