output "organization_root_id" {
  description = "Organization root id."
  value       = local.organization_root_id
}

output "security_ou_id" {
  description = "Security OU id. Log archive and audit live here."
  value       = aws_organizations_organizational_unit.security.id
}

output "organizational_unit_ids" {
  description = "OU ids keyed by name, including the security OU."
  value       = local.ou_ids_by_name
}

output "log_archive_account_id" {
  description = "Log archive account id. The manifest centralizedLogging accountId."
  value       = aws_organizations_account.log_archive.id
}

output "audit_account_id" {
  description = "Audit account id. The manifest securityRoles and config accountId."
  value       = aws_organizations_account.audit.id
}

output "landing_zone_arn" {
  description = "Landing zone ARN."
  value       = aws_controltower_landing_zone.this.arn
}

output "member_role_stack_set_name" {
  description = "Member-role stack set name. Empty when enable_member_role_stackset is false."
  value       = var.enable_member_role_stackset ? aws_cloudformation_stack_set.member_role[0].name : ""
}
