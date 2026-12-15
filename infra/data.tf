data "aws_caller_identity" "current" {}

data "aws_ssm_parameter" "stripe_secret" {
  count           = var.enable_billing ? 1 : 0
  name            = var.stripe_secret_key_parameter
  with_decryption = true
}

data "aws_ssm_parameter" "stripe_publishable" {
  count           = var.enable_billing ? 1 : 0
  name            = var.stripe_publishable_key_parameter
  with_decryption = true
}

data "aws_ssm_parameter" "stripe_webhook" {
  count           = var.enable_billing ? 1 : 0
  name            = var.stripe_webhook_secret_parameter
  with_decryption = true
}

data "aws_ssm_parameter" "policy_callback" {
  name            = var.policy_callback_token_parameter
  with_decryption = true
}

data "aws_ssm_parameter" "google_client_id" {
  count = var.enable_google_idp ? 1 : 0
  name  = var.google_client_id_parameter
}

data "aws_ssm_parameter" "google_client_secret" {
  count           = var.enable_google_idp ? 1 : 0
  name            = var.google_client_secret_parameter
  with_decryption = true
}

data "aws_cloudfront_cache_policy" "caching_optimized" {
  name = "Managed-CachingOptimized"
}
