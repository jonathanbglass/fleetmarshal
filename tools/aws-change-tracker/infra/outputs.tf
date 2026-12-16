output "role_arn" {
  description = "Set this as the GitHub variable AWS_CHANGE_TRACKER_ROLE_ARN."
  value       = aws_iam_role.tracker.arn
}

output "role_name" {
  description = "IAM role name."
  value       = aws_iam_role.tracker.name
}

output "secret_arn" {
  description = "Secret that stores the xAI API key. The role can read only this ARN."
  value       = aws_secretsmanager_secret.xai.arn
}

output "secret_name" {
  description = "Set this as AWS_CHANGE_TRACKER_SECRET_ID when it differs from the default name."
  value       = aws_secretsmanager_secret.xai.name
}
