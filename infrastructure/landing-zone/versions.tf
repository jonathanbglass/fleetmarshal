terraform {
  required_version = ">= 1.10.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.80"
    }
  }

  # Separate from the app stack in infra/. Bucket, key, and region come from
  # -backend-config. Use a different state key than fleetmarshal/terraform.tfstate.
  backend "s3" {
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project   = "fleetmarshal"
      Component = "landing-zone"
      ManagedBy = "opentofu"
    }
  }
}
