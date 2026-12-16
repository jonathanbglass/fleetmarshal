locals {
  optional_env = merge(
    var.sender_email != "" ? { SENDER_EMAIL = var.sender_email } : {},
    var.app_url != "" ? { APP_URL = var.app_url } : {},
    var.cloudauditor_account_id != "" ? { CLOUDAUDITOR_ACCOUNT_ID = var.cloudauditor_account_id } : {},
    var.enable_billing && var.stripe_price_id != "" ? { STRIPE_PRICE_ID = var.stripe_price_id } : {},
    var.platform_admin_emails != "" ? { PLATFORM_ADMIN_EMAILS = var.platform_admin_emails } : {},
    var.demo_admin_emails != "" ? { DEMO_ADMIN_EMAILS = var.demo_admin_emails } : {},
    var.security_contact_email != "" ? { FLEETMARSHAL_SECURITY_CONTACT_EMAIL = var.security_contact_email } : {},
    var.security_contact_name != "" ? { FLEETMARSHAL_SECURITY_CONTACT_NAME = var.security_contact_name } : {},
  )

  billing_env = var.enable_billing ? {
    BILLING_ENABLED         = "true"
    STRIPE_METER_EVENT_NAME = var.stripe_meter_event_name
    STRIPE_SECRET_KEY       = data.aws_ssm_parameter.stripe_secret[0].value
    STRIPE_PUBLISHABLE_KEY  = data.aws_ssm_parameter.stripe_publishable[0].value
    STRIPE_WEBHOOK_SECRET   = data.aws_ssm_parameter.stripe_webhook[0].value
    } : {
    BILLING_ENABLED = "false"
  }

  base_env = merge(local.optional_env, local.billing_env, {
    LOG_LEVEL               = var.log_level
    NOTIFICATION_THRESHOLD  = var.notification_threshold
    COGNITO_DOMAIN          = local.cognito_domain_prefix
    APPROVED_SETTINGS_TABLE = local.table_names["approved_settings"]
    CONNECTIONS_TABLE       = local.table_names["connections"]
    SCAN_RESULTS_TABLE      = local.table_names["scan_results"]
    TENANTS_TABLE           = local.table_names["tenants"]
    USERS_TABLE             = local.table_names["users"]
    AUDIT_TRAIL_TABLE       = local.table_names["audit_trail"]
    INVITATIONS_TABLE       = local.table_names["invitations"]
    SNAPSHOTS_TABLE         = local.table_names["snapshots"]
    COST_SNAPSHOTS_TABLE    = local.table_names["cost_snapshots"]
    SAML_CONFIG_TABLE       = local.table_names["saml_config"]
    ADOPTION_PLANS_TABLE    = local.table_names["adoption_plans"]
    JOBS_TABLE              = local.table_names["jobs"]
    INVENTORY_TABLE         = local.table_names["inventory"]
    TERRAFORM_REPOS_TABLE   = local.table_names["terraform_repos"]
  })

  # No user-pool ids here. The post-confirmation function consumes this map,
  # and the pool's lambda_config points back at that function.
  function_env = {
    for key, fn in local.functions : key => merge(
      {
        for name, target in try(fn.env_refs, {}) : name => local.fn_names[target]
      },
      try(fn.policies, false) ? merge(
        { GITHUB_PAT_SSM_KEY = var.github_pat_parameter },
        var.policies_repo != "" ? { POLICIES_REPO = var.policies_repo } : {},
      ) : {},
      try(fn.github_contents, false) ? merge(
        { GITHUB_PAT_SSM_KEY = var.github_pat_parameter },
        { GITHUB_APP_PRIVATE_KEY_SSM_KEY = var.github_app_private_key_parameter },
        var.github_app_id != "" ? { GITHUB_APP_ID = var.github_app_id } : {},
      ) : {},
      try(fn.callback_token, false) ? {
        POLICY_CALLBACK_TOKEN = data.aws_ssm_parameter.policy_callback.value
      } : {},
      try(fn.mgmt_template, false) ? {
        MGMT_ROLE_TEMPLATE_URL = "https://${aws_s3_bucket.frontend.bucket}.s3.${var.aws_region}.amazonaws.com/cf/fleetmarshal-mgmt-role.yaml"
        MGMT_STACK_REGION      = var.aws_region
      } : {},
    )
  }

  env_without_pool = {
    for key, fn in local.functions : key => merge(local.base_env, local.function_env[key])
  }

  pool_env = {
    USER_POOL_ID        = aws_cognito_user_pool.this.id
    USER_POOL_CLIENT_ID = aws_cognito_user_pool_client.this.id
  }

  api_functions = {
    for key, fn in local.functions : key => fn if key != local.cognito_post_confirmation
  }

  trigger_functions = {
    for key, fn in local.functions : key => fn if key == local.cognito_post_confirmation
  }

  lambda_source_hash = filebase64sha256(local.lambda_zip_path)
}

module "api_lambda" {
  source   = "./modules/function"
  for_each = local.api_functions

  function_name      = local.fn_names[each.key]
  handler            = each.value.handler
  runtime            = var.lambda_runtime
  role_arn           = aws_iam_role.lambda.arn
  timeout            = try(each.value.timeout, 6)
  memory_size        = try(each.value.memory, 1024)
  filename           = local.lambda_zip_path
  source_code_hash   = local.lambda_source_hash
  log_retention_days = var.log_retention_days
  environment        = merge(local.env_without_pool[each.key], local.pool_env)
}

module "trigger_lambda" {
  source   = "./modules/function"
  for_each = local.trigger_functions

  function_name      = local.fn_names[each.key]
  handler            = each.value.handler
  runtime            = var.lambda_runtime
  role_arn           = aws_iam_role.lambda.arn
  timeout            = try(each.value.timeout, 6)
  memory_size        = try(each.value.memory, 1024)
  filename           = local.lambda_zip_path
  source_code_hash   = local.lambda_source_hash
  log_retention_days = var.log_retention_days
  environment        = local.env_without_pool[each.key]
}

locals {
  lambda_arn = merge(
    { for key, mod in module.api_lambda : key => mod.arn },
    { for key, mod in module.trigger_lambda : key => mod.arn },
  )
  lambda_invoke_arn = merge(
    { for key, mod in module.api_lambda : key => mod.invoke_arn },
    { for key, mod in module.trigger_lambda : key => mod.invoke_arn },
  )
  lambda_function_name = merge(
    { for key, mod in module.api_lambda : key => mod.function_name },
    { for key, mod in module.trigger_lambda : key => mod.function_name },
  )
}
