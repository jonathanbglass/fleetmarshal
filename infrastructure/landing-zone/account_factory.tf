resource "aws_servicecatalog_provisioned_product" "account" {
  for_each = { for account in var.account_factory_accounts : account.email => account }

  name                       = each.value.name
  product_name               = var.account_factory_product_name
  provisioning_artifact_name = var.account_factory_provisioning_artifact_name
  path_id                    = var.account_factory_path_id == "" ? null : var.account_factory_path_id

  provisioning_parameters {
    key   = "AccountName"
    value = each.value.name
  }

  provisioning_parameters {
    key   = "AccountEmail"
    value = each.value.email
  }

  provisioning_parameters {
    key   = "ManagedOrganizationalUnit"
    value = "${each.value.ou_name} (${local.ou_ids_by_name[each.value.ou_name]})"
  }

  provisioning_parameters {
    key   = "SSOUserEmail"
    value = each.value.sso_user_email
  }

  provisioning_parameters {
    key   = "SSOUserFirstName"
    value = each.value.sso_user_first_name
  }

  provisioning_parameters {
    key   = "SSOUserLastName"
    value = each.value.sso_user_last_name
  }

  timeouts {
    create = "60m"
    update = "60m"
    delete = "60m"
  }

  depends_on = [aws_controltower_landing_zone.this]
}
