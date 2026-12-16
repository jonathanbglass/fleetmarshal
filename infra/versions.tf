terraform {
  required_version = ">= 1.10.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.80"
    }
  }

  # Bucket, key, and region come from -backend-config (see backend.hcl.example).
  # Do not hardcode account-specific values here. The state bucket is created
  # by infra/bootstrap and must have versioning and default encryption enabled.
  # use_lockfile stores the lock next to the state object (no DynamoDB table).
  backend "s3" {
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project   = var.service
      Stage     = var.stage
      ManagedBy = "opentofu"
    }
  }
}

# CloudFront, and the edge API custom domain, require the certificate and the
# CLOUDFRONT-scope web ACL to live in us-east-1 even when aws_region is elsewhere.
provider "aws" {
  alias  = "use1"
  region = "us-east-1"

  default_tags {
    tags = {
      Project   = var.service
      Stage     = var.stage
      ManagedBy = "opentofu"
    }
  }
}
