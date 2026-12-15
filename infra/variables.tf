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
  description = "CloudFront alternate domain names. Requires frontend_acm_certificate_arn."
}

variable "frontend_acm_certificate_arn" {
  type        = string
  default     = ""
  description = "ACM certificate ARN in us-east-1 when frontend_aliases is set."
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
