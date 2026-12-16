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

  # DNS names are lowercased and have no trailing dot. Route 53 and ACM both
  # treat them that way. An empty string means "not configured".
  zone_domain_name     = lower(trimsuffix(var.domain_name, "."))
  frontend_dns_name    = lower(trimsuffix(var.frontend_hostname, "."))
  api_dns_name         = lower(trimsuffix(var.api_hostname, "."))
  frontend_alias_names = [for name in var.frontend_aliases : lower(trimsuffix(name, "."))]

  # route53_zone_id selects an existing zone. domain_name creates one. The
  # data source is read only when an existing zone id is set.
  dns_zone_name = var.route53_zone_id != "" ? lower(trimsuffix(data.aws_route53_zone.existing[0].name, ".")) : local.zone_domain_name
  manage_zone   = local.zone_domain_name != "" && var.route53_zone_id == ""
  dns_zone_id = var.route53_zone_id != "" ? var.route53_zone_id : (
    local.manage_zone ? aws_route53_zone.this[0].zone_id : ""
  )

  ses_domain = lower(trimsuffix(var.ses_domain != "" ? var.ses_domain : local.dns_zone_name, "."))
  ses_mail_from_domain = lower(trimsuffix(
    var.ses_mail_from_domain != "" ? var.ses_mail_from_domain : "mail.${local.ses_domain}",
    ".",
  ))

  # One us-east-1 certificate covers the SPA alias and, when set, the edge
  # API hostname. The API is edge-optimized, so that hostname does not need
  # a certificate in aws_region.
  issue_edge_cert   = local.frontend_dns_name != "" || local.api_dns_name != ""
  edge_cert_primary = local.frontend_dns_name != "" ? local.frontend_dns_name : local.api_dns_name
  edge_cert_domains = distinct(compact(concat(
    [local.frontend_dns_name],
    [local.api_dns_name],
    local.frontend_dns_name != "" ? local.frontend_alias_names : [],
  )))
  edge_cert_sans = [for name in local.edge_cert_domains : name if name != local.edge_cert_primary]

  cloudfront_aliases = distinct(compact(concat(
    local.frontend_alias_names,
    local.frontend_dns_name == "" ? [] : [local.frontend_dns_name],
  )))
  cloudfront_certificate_arn = (
    local.frontend_dns_name != "" ? aws_acm_certificate_validation.edge[0].certificate_arn : var.frontend_acm_certificate_arn
  )

  csp_connect_extra = trimspace(join(" ", compact([
    var.csp_extra_connect_src,
    local.api_dns_name == "" ? "" : "https://${local.api_dns_name}",
  ])))

  zone_record_names = compact(concat(
    local.edge_cert_domains,
    var.enable_ses_domain ? [local.ses_domain] : [],
    var.enable_ses_domain && var.enable_ses_mail_from ? [local.ses_mail_from_domain] : [],
  ))
  names_fit_zone = alltrue([
    for name in local.zone_record_names :
    local.dns_zone_name != "" && (name == local.dns_zone_name || endswith(name, ".${local.dns_zone_name}"))
  ])
  zone_name_matches = (
    local.zone_domain_name == "" || var.route53_zone_id == "" || local.zone_domain_name == local.dns_zone_name
  )

  ses_from_domain = (
    length(split("@", lower(var.ses_from_email))) > 1
    ? element(split("@", lower(var.ses_from_email)), length(split("@", lower(var.ses_from_email))) - 1)
    : ""
  )
  sender_domain = (
    length(split("@", lower(var.sender_email))) > 1
    ? element(split("@", lower(var.sender_email)), length(split("@", lower(var.sender_email))) - 1)
    : ""
  )
  ses_from_ok = (
    var.ses_from_email == "" || !var.enable_ses_domain || (
      local.ses_from_domain == local.ses_domain || endswith(local.ses_from_domain, ".${local.ses_domain}")
    )
  )
  sender_ok = (
    var.sender_email == "" || !var.enable_ses_domain || (
      local.sender_domain == local.ses_domain || endswith(local.sender_domain, ".${local.ses_domain}")
    )
  )
}
