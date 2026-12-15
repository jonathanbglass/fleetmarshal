locals {
  tables = {
    approved_settings = {
      hash_key   = "id"
      attributes = { id = "S", category = "S" }
      gsi        = { CategoryIndex = { hash_key = "category" } }
    }
    connections = {
      hash_key   = "id"
      attributes = { id = "S", tenantId = "S" }
      gsi        = { TenantIndex = { hash_key = "tenantId" } }
    }
    scan_results = {
      hash_key   = "connectionId"
      range_key  = "scanId"
      attributes = { connectionId = "S", scanId = "S" }
    }
    tenants = {
      hash_key   = "tenantId"
      attributes = { tenantId = "S" }
    }
    users = {
      hash_key   = "email"
      attributes = { email = "S" }
    }
    invitations = {
      hash_key   = "token"
      attributes = { token = "S", tenantId = "S", createdAt = "N" }
      gsi        = { TenantIndex = { hash_key = "tenantId", range_key = "createdAt" } }
      ttl        = "ttl"
    }
    snapshots = {
      hash_key   = "connectionId"
      range_key  = "sk"
      attributes = { connectionId = "S", sk = "S" }
      ttl        = "ttl"
    }
    inventory = {
      hash_key   = "connectionId"
      range_key  = "sk"
      attributes = { connectionId = "S", sk = "S" }
    }
    audit_trail = {
      hash_key   = "tenantId"
      range_key  = "timestamp"
      attributes = { tenantId = "S", timestamp = "S", connectionId = "S" }
      gsi        = { ConnectionIndex = { hash_key = "connectionId", range_key = "timestamp" } }
    }
    cost_snapshots = {
      hash_key   = "date"
      attributes = { date = "S" }
    }
    saml_config = {
      hash_key   = "emailDomain"
      attributes = { emailDomain = "S" }
    }
    jobs = {
      hash_key   = "jobId"
      attributes = { jobId = "S" }
      ttl        = "ttl"
    }
    adoption_plans = {
      hash_key   = "planId"
      attributes = { planId = "S", tenantId = "S" }
      gsi        = { TenantIndex = { hash_key = "tenantId" } }
    }
    terraform_repos = {
      hash_key   = "id"
      attributes = { id = "S", tenantId = "S" }
      gsi        = { TenantIndex = { hash_key = "tenantId" } }
    }
  }
}

resource "aws_dynamodb_table" "this" {
  for_each = local.tables

  name                        = local.table_names[each.key]
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = each.value.hash_key
  range_key                   = try(each.value.range_key, null)
  deletion_protection_enabled = var.deletion_protection

  dynamic "attribute" {
    for_each = each.value.attributes
    content {
      name = attribute.key
      type = attribute.value
    }
  }

  dynamic "global_secondary_index" {
    for_each = try(each.value.gsi, {})
    content {
      name            = global_secondary_index.key
      hash_key        = global_secondary_index.value.hash_key
      range_key       = try(global_secondary_index.value.range_key, null)
      projection_type = "ALL"
    }
  }

  dynamic "ttl" {
    for_each = try(each.value.ttl, null) == null ? [] : [each.value.ttl]
    content {
      attribute_name = ttl.value
      enabled        = true
    }
  }
}
