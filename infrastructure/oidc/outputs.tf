output "pipeline_role_arn" {
  description = "ARN of the pipeline IAM role — set this as PIPELINE_ROLE_ARN in GitHub Secrets"
  value       = aws_iam_role.pipeline.arn
}

output "oidc_provider_arn" {
  description = "ARN of the GitHub OIDC identity provider"
  value       = aws_iam_openid_connect_provider.github.arn
}
