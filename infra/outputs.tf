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
  description = "API Gateway base URL (VITE_API_URL)."
  value       = "https://${aws_api_gateway_rest_api.api.id}.execute-api.${var.aws_region}.amazonaws.com/${aws_api_gateway_stage.this.stage_name}"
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
