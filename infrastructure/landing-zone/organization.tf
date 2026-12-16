data "aws_caller_identity" "current" {}

data "aws_organizations_organization" "existing" {
  count = var.create_organization ? 0 : 1
}

resource "aws_organizations_organization" "this" {
  count = var.create_organization ? 1 : 0

  feature_set                   = "ALL"
  enabled_policy_types          = ["SERVICE_CONTROL_POLICY"]
  aws_service_access_principals = local.service_access_principals
}

resource "aws_organizations_organizational_unit" "security" {
  name      = var.security_ou_name
  parent_id = local.organization_root_id
}

resource "aws_organizations_organizational_unit" "additional" {
  for_each = toset(var.organizational_unit_names)

  name      = each.value
  parent_id = local.organization_root_id
}
