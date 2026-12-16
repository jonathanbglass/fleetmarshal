resource "aws_cloudformation_stack_set" "member_role" {
  count = var.enable_member_role_stackset ? 1 : 0

  name             = var.member_role_stack_set_name
  description      = "FleetMarshal member role from infrastructure/fleetmarshal-member-role.yaml"
  permission_model = "SERVICE_MANAGED"
  call_as          = "SELF"
  template_body    = file("${path.module}/../fleetmarshal-member-role.yaml")
  capabilities     = ["CAPABILITY_NAMED_IAM"]

  parameters = {
    ManagementAccountId = local.member_role_management_account_id
    ConnectedAccountId  = local.member_role_connected_account_id
  }

  auto_deployment {
    enabled                          = true
    retain_stacks_on_account_removal = false
  }

  depends_on = [aws_controltower_landing_zone.this]
}

resource "aws_cloudformation_stack_set_instance" "member_role" {
  count = var.enable_member_role_stackset ? 1 : 0

  stack_set_name = aws_cloudformation_stack_set.member_role[0].name
  region         = var.aws_region
  call_as        = "SELF"

  deployment_targets {
    organizational_unit_ids = local.member_role_target_ou_ids
  }
}
