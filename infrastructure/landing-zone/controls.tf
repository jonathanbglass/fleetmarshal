resource "aws_controltower_control" "this" {
  for_each = { for control in var.controls : "${control.target_ou_name}/${control.control_identifier}" => control }

  control_identifier = each.value.control_identifier
  target_identifier  = local.ou_arns_by_name[each.value.target_ou_name]

  dynamic "parameters" {
    for_each = each.value.parameters
    content {
      key   = parameters.value.key
      value = parameters.value.value
    }
  }

  depends_on = [aws_controltower_landing_zone.this]
}
