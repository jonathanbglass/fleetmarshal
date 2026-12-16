locals {
  service_access_principals = distinct(concat(
    var.service_access_principals,
    var.enable_backup ? ["backup.amazonaws.com"] : [],
  ))

  organization_root_id = (
    var.create_organization
    ? aws_organizations_organization.this[0].roots[0].id
    : data.aws_organizations_organization.existing[0].roots[0].id
  )

  ou_names = toset(concat([var.security_ou_name], var.organizational_unit_names))

  ou_ids_by_name = merge(
    { (aws_organizations_organizational_unit.security.name) = aws_organizations_organizational_unit.security.id },
    { for name, ou in aws_organizations_organizational_unit.additional : name => ou.id },
  )

  ou_arns_by_name = merge(
    { (aws_organizations_organizational_unit.security.name) = aws_organizations_organizational_unit.security.arn },
    { for name, ou in aws_organizations_organizational_unit.additional : name => ou.arn },
  )

  member_role_target_ou_ids = (
    length(var.member_role_target_ou_ids) > 0
    ? var.member_role_target_ou_ids
    : [local.organization_root_id]
  )

  member_role_management_account_id = (
    var.member_role_management_account_id != ""
    ? var.member_role_management_account_id
    : data.aws_caller_identity.current.account_id
  )

  member_role_connected_account_id = (
    var.member_role_connected_account_id != ""
    ? var.member_role_connected_account_id
    : local.member_role_management_account_id
  )

  # Landing zone 4.0 manifest. organizationStructure is not part of this version.
  # Account ids are the accounts this module creates. Enabled flags are required.
  landing_zone_manifest = {
    governedRegions = var.governed_regions
    accessManagement = {
      enabled = var.enable_iam_identity_center
    }
    backup = merge(
      { enabled = var.enable_backup },
      var.enable_backup ? {
        configurations = merge(
          {
            backupAdmin   = { accountId = var.backup_admin_account_id }
            centralBackup = { accountId = var.central_backup_account_id }
          },
          var.backup_kms_key_arn == "" ? {} : { kmsKeyArn = var.backup_kms_key_arn },
        )
      } : {},
    )
    centralizedLogging = {
      accountId = aws_organizations_account.log_archive.id
      enabled   = true
      configurations = merge(
        {
          loggingBucket       = { retentionDays = var.logging_bucket_retention_days }
          accessLoggingBucket = { retentionDays = var.access_logging_bucket_retention_days }
        },
        var.logging_kms_key_arn == "" ? {} : { kmsKeyArn = var.logging_kms_key_arn },
      )
    }
    config = {
      accountId = aws_organizations_account.audit.id
      enabled   = true
      configurations = merge(
        {
          loggingBucket       = { retentionDays = var.config_logging_bucket_retention_days }
          accessLoggingBucket = { retentionDays = var.config_access_logging_bucket_retention_days }
        },
        var.config_kms_key_arn == "" ? {} : { kmsKeyArn = var.config_kms_key_arn },
      )
    }
    securityRoles = {
      enabled   = true
      accountId = aws_organizations_account.audit.id
    }
  }
}
