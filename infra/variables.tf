variable "aws_region" {
  type        = string
  default     = "us-east-1"
  description = "AWS region for the stack."
}

variable "service" {
  type        = string
  default     = "fleetmarshal"
  description = "Resource name prefix. Functions are <service>-<stage>-<function>."
}

variable "stage" {
  type        = string
  default     = "dev"
  description = "Stage name. Also the API Gateway stage."
}

variable "lambda_runtime" {
  type        = string
  default     = "python3.11"
  description = "Lambda runtime. Matches the previous Serverless provider runtime."
}

variable "lambda_zip_path" {
  type        = string
  default     = ""
  description = "Lambda zip path. Empty uses infra/build/lambda.zip from the package script."
}

variable "log_level" {
  type        = string
  default     = "INFO"
  description = "LOG_LEVEL value injected into every function."
}

variable "log_retention_days" {
  type        = number
  default     = 30
  description = "CloudWatch log retention for Lambda log groups."
}

variable "notification_threshold" {
  type        = string
  default     = "80"
  description = "Compliance score alert threshold (NOTIFICATION_THRESHOLD)."
}

variable "enable_billing" {
  type        = bool
  default     = true
  description = "Read Stripe parameters and set BILLING_ENABLED. Self-hosted copies set this false."
}

variable "stripe_meter_event_name" {
  type        = string
  default     = "aws_accounts"
  description = "Stripe Billing meter event name."
}

variable "stripe_price_id" {
  type        = string
  default     = ""
  description = "Stripe Price id (STRIPE_PRICE_ID). Empty omits the variable."
}

variable "stripe_secret_key_parameter" {
  type        = string
  default     = "/fleetmarshal/stripe-secret-key"
  description = "SSM parameter name for the Stripe secret key."
}

variable "stripe_publishable_key_parameter" {
  type        = string
  default     = "/fleetmarshal/stripe-publishable-key"
  description = "SSM parameter name for the Stripe publishable key."
}

variable "stripe_webhook_secret_parameter" {
  type        = string
  default     = "/fleetmarshal/stripe-webhook-secret"
  description = "SSM parameter name for the Stripe webhook signing secret."
}

variable "sender_email" {
  type        = string
  default     = ""
  description = "From address for SES mail (SENDER_EMAIL). Empty omits the variable."
}

variable "ses_from_email" {
  type        = string
  default     = ""
  description = "Verified SES identity for Cognito email. Empty keeps Cognito's default sender."
}

variable "ses_from_name" {
  type        = string
  default     = "FleetMarshal"
  description = "Display name on Cognito email when ses_from_email is set."
}

variable "app_url" {
  type        = string
  default     = ""
  description = "Public app URL (APP_URL). Empty omits the variable."
}

variable "platform_admin_emails" {
  type        = string
  default     = ""
  description = "Comma-separated PLATFORM_ADMIN_EMAILS. Empty omits the variable."
}

variable "demo_admin_emails" {
  type        = string
  default     = ""
  description = "Comma-separated DEMO_ADMIN_EMAILS allowed to set isDemo. Empty means nobody."
}

variable "security_contact_email" {
  type        = string
  default     = ""
  description = "FLEETMARSHAL_SECURITY_CONTACT_EMAIL. Required to remediate the account security contact."
}

variable "security_contact_name" {
  type        = string
  default     = ""
  description = "FLEETMARSHAL_SECURITY_CONTACT_NAME. Empty omits the variable."
}

variable "cloudauditor_account_id" {
  type        = string
  default     = ""
  description = "CLOUDAUDITOR_ACCOUNT_ID. Empty omits the variable."
}

variable "extra_lambda_invoke_arns" {
  type        = list(string)
  default     = []
  description = "Extra Lambda ARNs the execution role may invoke (CloudAuditor and similar)."
}

variable "policies_repo" {
  type        = string
  default     = ""
  description = "GitHub owner/name for the policy repo (POLICIES_REPO). Empty omits the variable."
}

variable "github_pat_parameter" {
  type        = string
  default     = "/fleetmarshal/github-pat"
  description = "SSM parameter name passed as GITHUB_PAT_SSM_KEY."
}

variable "github_app_id" {
  type        = string
  default     = ""
  description = "GitHub App id for reading customer Terraform repositories. Empty omits GITHUB_APP_ID."
}

variable "github_app_private_key_parameter" {
  type        = string
  default     = "/fleetmarshal/github-app-private-key"
  description = "SSM SecureString name passed as GITHUB_APP_PRIVATE_KEY_SSM_KEY. The parameter is not created here."
}

variable "policy_callback_token_parameter" {
  type        = string
  default     = "/fleetmarshal/policy-callback-token"
  description = "SSM SecureString injected as POLICY_CALLBACK_TOKEN on the callback function."
}

variable "enable_google_idp" {
  type        = bool
  default     = true
  description = "Create the Cognito Google IdP from the SSM client id and secret."
}

variable "google_client_id_parameter" {
  type        = string
  default     = "/fleetmarshal/google-client-id"
  description = "SSM parameter for the Google OAuth client id."
}

variable "google_client_secret_parameter" {
  type        = string
  default     = "/fleetmarshal/google-client-secret"
  description = "SSM SecureString for the Google OAuth client secret."
}

variable "cognito_domain_prefix" {
  type        = string
  default     = ""
  description = "Cognito hosted UI prefix. Empty uses <service>-<stage>. Must be unique per region."
}

variable "cognito_callback_urls" {
  type        = list(string)
  default     = ["http://localhost:5173/"]
  description = "Cognito app client callback URLs."
}

variable "cognito_logout_urls" {
  type        = list(string)
  default     = ["http://localhost:5173/"]
  description = "Cognito app client logout URLs."
}

variable "frontend_bucket_name" {
  type        = string
  default     = ""
  description = "Globally unique SPA bucket name. Empty uses <service>-frontend-<account id>."
}

variable "frontend_aliases" {
  type        = list(string)
  default     = []
  description = "Extra CloudFront alternate domain names. With frontend_hostname, the issued us-east-1 certificate covers these names. Without it, set frontend_acm_certificate_arn."
}

variable "frontend_acm_certificate_arn" {
  type        = string
  default     = ""
  description = "ACM certificate ARN in us-east-1 for frontend_aliases when this stack is not issuing the certificate. Leave empty when frontend_hostname is set."
}

variable "csp_extra_connect_src" {
  type        = string
  default     = ""
  description = "Space-separated extra origins for the CloudFront connect-src directive."
}

variable "deletion_protection" {
  type        = bool
  default     = false
  description = "Protect DynamoDB tables and the Cognito user pool from deletion."
}

variable "domain_name" {
  type        = string
  default     = ""
  description = "Public DNS name for a hosted zone this stack creates, such as example.com or app.example.com. Leave empty when route53_zone_id is set, or when DNS stays outside this stack."
}

variable "route53_zone_id" {
  type        = string
  default     = ""
  description = "Existing public hosted zone ID. When set, records are created in that zone and domain_name does not create one. Empty with domain_name creates a zone."
}

variable "frontend_hostname" {
  type        = string
  default     = ""
  description = "SPA hostname, such as app.example.com. When set, OpenTofu issues a us-east-1 certificate, adds the CloudFront alias, and creates Route 53 alias records. Requires domain_name or route53_zone_id."
}

variable "api_hostname" {
  type        = string
  default     = ""
  description = "API hostname, such as api.example.com. When set, the existing edge API gets that custom domain and a Route 53 alias. The certificate is the us-east-1 certificate. Empty keeps the execute-api URL."
}

variable "enable_ses_domain" {
  type        = bool
  default     = false
  description = "Verify an SES domain identity and publish DKIM, verification, and MAIL FROM records. Off leaves any identity you already verified untouched."
}

variable "ses_domain" {
  type        = string
  default     = ""
  description = "Domain to verify in SES, such as example.com. Empty uses the hosted zone name. Requires domain_name or route53_zone_id."
}

variable "enable_ses_mail_from" {
  type        = bool
  default     = true
  description = "When enable_ses_domain is true, publish a MAIL FROM domain plus its MX and SPF records. SES uses its own MAIL FROM until the MX record answers."
}

variable "ses_mail_from_domain" {
  type        = string
  default     = ""
  description = "MAIL FROM hostname, such as mail.example.com. Empty uses mail.<ses_domain>."
}

variable "ses_wait_for_verification" {
  type        = bool
  default     = false
  description = "Wait during apply until SES reports the domain as verified. Turn on only when the zone is already delegated. A new zone needs registrar name servers first, so leave this false and apply again after verification."
}

variable "enable_waf" {
  type        = bool
  default     = false
  description = "Attach a CLOUDFRONT web ACL to the SPA distribution and a REGIONAL web ACL to the API stage. Both include the AWS common rule set and a rate-based rule. Off leaves the distribution and the stage without a web ACL."
}

variable "waf_rate_limit" {
  type        = number
  default     = 2000
  description = "Rate-based rule limit: requests from one IP in a five-minute window. Applies to the CloudFront web ACL and the API web ACL when enable_waf is true."

  validation {
    condition     = var.waf_rate_limit >= 100
    error_message = "waf_rate_limit must be at least 100 requests per five-minute window."
  }
}

variable "enable_workflow_log_archive" {
  type        = bool
  default     = false
  description = "Create the workflow log bucket. Off until bootstrap has created alias/fleetmarshal-workflow-logs and updated the deploy role. The archive job skips until this is true and the bucket exists."
}

variable "workflow_log_bucket_name" {
  type        = string
  default     = ""
  description = "Workflow log bucket. Empty uses fleetmarshal-workflow-logs-<account id>. A custom name must start with fleetmarshal-workflow-logs-."

  validation {
    condition     = var.workflow_log_bucket_name == "" || startswith(var.workflow_log_bucket_name, "fleetmarshal-workflow-logs-")
    error_message = "workflow_log_bucket_name must be empty or start with fleetmarshal-workflow-logs-."
  }
}

variable "workflow_log_kms_key_arn" {
  type        = string
  default     = ""
  description = "KMS key for the workflow log bucket. Empty uses alias/fleetmarshal-workflow-logs from the account bootstrap stack."
}

variable "workflow_log_transition_days" {
  type        = number
  default     = 90
  description = "Days before current workflow log objects move to Glacier."

  validation {
    condition     = var.workflow_log_transition_days >= 1
    error_message = "workflow_log_transition_days must be at least 1."
  }
}

variable "workflow_log_expiration_days" {
  type        = number
  default     = 365
  description = "Days before current and noncurrent workflow log objects expire. Must be greater than workflow_log_transition_days."

  validation {
    condition     = var.workflow_log_expiration_days > var.workflow_log_transition_days
    error_message = "workflow_log_expiration_days must be greater than workflow_log_transition_days."
  }
}

variable "workflow_log_object_lock_enabled" {
  type        = bool
  default     = false
  description = "Enable S3 Object Lock on the workflow log bucket. Off by default. Turning it on later replaces the bucket. It cannot be turned off after the bucket is created with lock enabled."
}

variable "workflow_log_object_lock_days" {
  type        = number
  default     = 365
  description = "Governance retention in days when workflow_log_object_lock_enabled is true."

  validation {
    condition     = var.workflow_log_object_lock_days >= 1
    error_message = "workflow_log_object_lock_days must be at least 1."
  }
}

variable "workflow_log_writer_role_name" {
  type        = string
  default     = "fleetmarshal-github-deploy"
  description = "Deploy role that may PutObject to the log bucket. The bucket policy denies that role GetObject and DeleteObject."
}
