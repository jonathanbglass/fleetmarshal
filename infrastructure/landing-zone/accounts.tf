resource "aws_organizations_account" "log_archive" {
  name                       = var.log_archive_account_name
  email                      = var.log_archive_account_email
  parent_id                  = aws_organizations_organizational_unit.security.id
  role_name                  = var.account_access_role_name
  iam_user_access_to_billing = "ALLOW"
  close_on_deletion          = false

  timeouts {
    create = "30m"
  }
}

resource "aws_organizations_account" "audit" {
  name                       = var.audit_account_name
  email                      = var.audit_account_email
  parent_id                  = aws_organizations_organizational_unit.security.id
  role_name                  = var.account_access_role_name
  iam_user_access_to_billing = "ALLOW"
  close_on_deletion          = false

  timeouts {
    create = "30m"
  }
}
