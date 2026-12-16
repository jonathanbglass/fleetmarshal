output "user_pool_id" {
  description = "Cognito user pool id (VITE_USER_POOL_ID)."
  value       = aws_cognito_user_pool.this.id
}

output "user_pool_client_id" {
  description = "Cognito app client id (VITE_USER_POOL_CLIENT_ID)."
  value       = aws_cognito_user_pool_client.this.id
}

output "cognito_domain" {
  description = "Cognito hosted UI hostname, without a scheme (VITE_COGNITO_DOMAIN)."
  value       = "${aws_cognito_user_pool_domain.this.domain}.auth.${var.aws_region}.amazoncognito.com"
}

output "service_endpoint" {
  description = "API base URL (VITE_API_URL). api_hostname serves the stage at the root of that name. Otherwise this is the execute-api stage URL."
  value = (
    local.api_dns_name == ""
    ? "https://${aws_api_gateway_rest_api.api.id}.execute-api.${var.aws_region}.amazonaws.com/${aws_api_gateway_stage.this.stage_name}"
    : "https://${aws_api_gateway_base_path_mapping.api[0].domain_name}"
  )
}

output "frontend_bucket_name" {
  description = "S3 bucket the frontend workflow syncs into."
  value       = aws_s3_bucket.frontend.bucket
}

output "cloudfront_distribution_id" {
  description = "CloudFront distribution id for cache invalidation."
  value       = aws_cloudfront_distribution.frontend.id
}

output "cloudfront_domain_name" {
  description = "Default CloudFront hostname."
  value       = aws_cloudfront_distribution.frontend.domain_name
}

output "lambda_role_name" {
  description = "Shared Lambda execution role name."
  value       = aws_iam_role.lambda.name
}

output "frontend_url" {
  description = "Public SPA URL when frontend_hostname is set."
  value       = local.frontend_dns_name == "" ? "" : "https://${local.frontend_dns_name}"
}

output "route53_zone_id" {
  description = "Hosted zone for alias, certificate, and SES records. Empty when DNS is left outside this stack."
  value       = local.dns_zone_id
}

output "route53_name_servers" {
  description = "Name servers to set at the registrar when this stack creates the hosted zone. Empty when route53_zone_id is set or DNS is off."
  value       = local.manage_zone ? aws_route53_zone.this[0].name_servers : []
}

output "ses_domain_identity_arn" {
  description = "SES domain identity ARN. Cognito source_arn uses this when enable_ses_domain is true and ses_from_email is set. Empty when the domain is not managed here."
  value       = var.enable_ses_domain ? aws_ses_domain_identity.this[0].arn : ""
}

output "cloudfront_web_acl_arn" {
  description = "CLOUDFRONT web ACL on the SPA distribution. Empty when enable_waf is false."
  value       = var.enable_waf ? aws_wafv2_web_acl.cloudfront[0].arn : ""
}

output "workflow_log_bucket_name" {
  description = "Workflow log bucket. Empty when enable_workflow_log_archive is false."
  value       = join("", aws_s3_bucket.workflow_logs[*].bucket)
}

output "workflow_log_kms_key_id" {
  description = "KMS key id or alias used for workflow log objects. Empty when archiving is off."
  value       = var.enable_workflow_log_archive ? local.workflow_log_kms_key_id : ""
}

output "api_web_acl_arn" {
  description = "REGIONAL web ACL on the API stage. Empty when enable_waf is false."
  value       = var.enable_waf ? aws_wafv2_web_acl.api[0].arn : ""
}
