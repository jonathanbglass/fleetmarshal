locals {
  catalog   = jsondecode(file("${path.module}/catalog.json"))
  functions = local.catalog

  fn_names = {
    for key, fn in local.functions : key => "${var.service}-${var.stage}-${key}"
  }

  cognito_domain_prefix = var.cognito_domain_prefix != "" ? var.cognito_domain_prefix : "${var.service}-${var.stage}"

  cognito_post_confirmation = one([
    for key, fn in local.functions : key
    if try(fn.cognito_trigger, "") == "PostConfirmation"
  ])

  lambda_zip_path = var.lambda_zip_path != "" ? var.lambda_zip_path : "${path.module}/build/lambda.zip"

  table_names = {
    approved_settings = "${var.service}-approved-settings-${var.stage}"
    connections       = "${var.service}-connections-${var.stage}"
    scan_results      = "${var.service}-scan-results-${var.stage}"
    tenants           = "${var.service}-tenants-${var.stage}"
    users             = "${var.service}-users-${var.stage}"
    audit_trail       = "${var.service}-audit-trail-${var.stage}"
    invitations       = "${var.service}-invitations-${var.stage}"
    snapshots         = "${var.service}-remediation-snapshots-${var.stage}"
    cost_snapshots    = "${var.service}-cost-snapshots-${var.stage}"
    saml_config       = "${var.service}-saml-config-${var.stage}"
    adoption_plans    = "${var.service}-adoption-plans-${var.stage}"
    jobs              = "${var.service}-async-jobs-${var.stage}"
    inventory         = "${var.service}-org-state-inventory-${var.stage}"
    terraform_repos   = "${var.service}-terraform-repos-${var.stage}"
  }

  routes = flatten([
    for key, fn in local.functions : [
      for route in try(fn.routes, []) : {
        key      = "${route.method} ${route.path}"
        method   = route.method
        path     = route.path
        auth     = try(route.auth, true)
        function = key
      }
    ]
  ])

  routes_by_key   = { for route in local.routes : route.key => route }
  all_route_paths = distinct([for route in local.routes : route.path])

  api_path_prefixes = distinct(flatten([
    for path in local.all_route_paths : [
      for index in range(1, length(split("/", path)) + 1) :
      join("/", slice(split("/", path), 0, index))
    ]
  ]))

  api_paths = {
    for path in local.api_path_prefixes : path => {
      depth  = length(split("/", path))
      parent = length(split("/", path)) == 1 ? "" : join("/", slice(split("/", path), 0, length(split("/", path)) - 1))
      part   = element(split("/", path), length(split("/", path)) - 1)
    }
  }

  api_paths_by_depth = {
    for depth in range(1, 7) : depth => {
      for path, meta in local.api_paths : path => meta if meta.depth == depth
    }
  }

  methods_by_path = {
    for path in local.all_route_paths : path => distinct(concat(
      ["OPTIONS"],
      [for route in local.routes : route.method if route.path == path],
    ))
  }

  http_functions = {
    for key, fn in local.functions : key => fn if length(try(fn.routes, [])) > 0
  }

  scheduled_functions = {
    for key, fn in local.functions : key => fn if try(fn.schedule, null) != null
  }

  lambda_role_name = "${var.service}-${var.stage}-${var.aws_region}-lambdaRole"

  frontend_bucket_name = var.frontend_bucket_name != "" ? var.frontend_bucket_name : "${var.service}-frontend-${data.aws_caller_identity.current.account_id}"

  error_alarms = {
    scanWorker      = "scanWorker Lambda errors (org scans)"
    remediateWorker = "remediateWorker Lambda errors (remediation jobs)"
    billingWebhook  = "billingWebhook Lambda errors (Stripe lifecycle)"
  }
}
