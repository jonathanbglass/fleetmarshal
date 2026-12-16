resource "aws_controltower_landing_zone" "this" {
  manifest_json = jsonencode(local.landing_zone_manifest)
  version       = var.landing_zone_version

  # The landing zone operation takes about an hour.
  timeouts {
    create = "120m"
    update = "120m"
    delete = "120m"
  }

  depends_on = [
    aws_iam_role_policy_attachment.control_tower_admin,
    aws_iam_role_policy.control_tower_admin,
    aws_iam_role_policy_attachment.control_tower_cloudtrail,
    aws_iam_role_policy.control_tower_stackset,
    aws_iam_role_policy_attachment.control_tower_config,
    aws_organizations_account.log_archive,
    aws_organizations_account.audit,
  ]

  lifecycle {
    precondition {
      condition     = contains(var.governed_regions, var.aws_region)
      error_message = "governed_regions must include aws_region. That region is the landing zone home region."
    }
    precondition {
      condition     = !contains(var.organizational_unit_names, var.security_ou_name)
      error_message = "organizational_unit_names must not repeat security_ou_name."
    }
    precondition {
      condition     = length(distinct(var.organizational_unit_names)) == length(var.organizational_unit_names)
      error_message = "organizational_unit_names must be unique."
    }
    precondition {
      condition = (
        !var.enable_backup
        || (
          can(regex("^[0-9]{12}$", var.backup_admin_account_id))
          && can(regex("^[0-9]{12}$", var.central_backup_account_id))
        )
      )
      error_message = "enable_backup requires backup_admin_account_id and central_backup_account_id as 12-digit ids."
    }
    precondition {
      condition     = alltrue([for account in var.account_factory_accounts : contains(local.ou_names, account.ou_name)])
      error_message = "Each account_factory_accounts ou_name must be security_ou_name or one of organizational_unit_names."
    }
    precondition {
      condition     = alltrue([for control in var.controls : contains(local.ou_names, control.target_ou_name)])
      error_message = "Each controls target_ou_name must be security_ou_name or one of organizational_unit_names."
    }
    precondition {
      condition     = length(var.account_factory_accounts) == 0 || var.enable_iam_identity_center
      error_message = "Account Factory vending needs enable_iam_identity_center so the SSO user parameters have a directory."
    }
  }
}
