# Public DNS and the us-east-1 certificate for CloudFront and the edge API.
#
# The API endpoint type stays EDGE. An edge custom domain presents a
# CloudFront distribution that API Gateway owns, so its certificate is issued
# in us-east-1 (provider alias aws.use1) together with the SPA certificate.
# A certificate in aws_region would be required for a regional custom domain.
# This stack does not create one.

data "aws_route53_zone" "existing" {
  count = var.route53_zone_id != "" ? 1 : 0

  zone_id = var.route53_zone_id
}

resource "aws_route53_zone" "this" {
  count = local.manage_zone ? 1 : 0

  name    = local.zone_domain_name
  comment = "${var.service} ${var.stage}"
}

resource "aws_acm_certificate" "edge" {
  provider = aws.use1
  count    = local.issue_edge_cert ? 1 : 0

  domain_name               = local.edge_cert_primary
  subject_alternative_names = local.edge_cert_sans
  validation_method         = "DNS"

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_route53_record" "edge_cert_validation" {
  for_each = local.issue_edge_cert ? toset(local.edge_cert_domains) : toset([])

  zone_id = local.dns_zone_id
  name = one([
    for dvo in aws_acm_certificate.edge[0].domain_validation_options : dvo.resource_record_name
    if trimsuffix(dvo.domain_name, ".") == each.value
  ])
  type = one([
    for dvo in aws_acm_certificate.edge[0].domain_validation_options : dvo.resource_record_type
    if trimsuffix(dvo.domain_name, ".") == each.value
  ])
  records = [one([
    for dvo in aws_acm_certificate.edge[0].domain_validation_options : dvo.resource_record_value
    if trimsuffix(dvo.domain_name, ".") == each.value
  ])]
  ttl             = 300
  allow_overwrite = true
}

resource "aws_acm_certificate_validation" "edge" {
  provider = aws.use1
  count    = local.issue_edge_cert ? 1 : 0

  certificate_arn         = aws_acm_certificate.edge[0].arn
  validation_record_fqdns = [for record in aws_route53_record.edge_cert_validation : record.fqdn]
}

resource "aws_route53_record" "frontend_a" {
  count = local.frontend_dns_name == "" ? 0 : 1

  zone_id = local.dns_zone_id
  name    = "${local.frontend_dns_name}."
  type    = "A"

  alias {
    name                   = aws_cloudfront_distribution.frontend.domain_name
    zone_id                = aws_cloudfront_distribution.frontend.hosted_zone_id
    evaluate_target_health = false
  }
}

resource "aws_route53_record" "frontend_aaaa" {
  count = local.frontend_dns_name == "" ? 0 : 1

  zone_id = local.dns_zone_id
  name    = "${local.frontend_dns_name}."
  type    = "AAAA"

  alias {
    name                   = aws_cloudfront_distribution.frontend.domain_name
    zone_id                = aws_cloudfront_distribution.frontend.hosted_zone_id
    evaluate_target_health = false
  }
}

resource "aws_api_gateway_domain_name" "api" {
  count = local.api_dns_name == "" ? 0 : 1

  domain_name     = local.api_dns_name
  certificate_arn = aws_acm_certificate_validation.edge[0].certificate_arn
  security_policy = "TLS_1_2"

  endpoint_configuration {
    types = ["EDGE"]
  }
}

resource "aws_api_gateway_base_path_mapping" "api" {
  count = local.api_dns_name == "" ? 0 : 1

  api_id      = aws_api_gateway_rest_api.api.id
  stage_name  = aws_api_gateway_stage.this.stage_name
  domain_name = aws_api_gateway_domain_name.api[0].domain_name
}

resource "aws_route53_record" "api_a" {
  count = local.api_dns_name == "" ? 0 : 1

  zone_id = local.dns_zone_id
  name    = "${local.api_dns_name}."
  type    = "A"

  alias {
    name                   = aws_api_gateway_domain_name.api[0].cloudfront_domain_name
    zone_id                = aws_api_gateway_domain_name.api[0].cloudfront_zone_id
    evaluate_target_health = false
  }
}

resource "aws_route53_record" "api_aaaa" {
  count = local.api_dns_name == "" ? 0 : 1

  zone_id = local.dns_zone_id
  name    = "${local.api_dns_name}."
  type    = "AAAA"

  alias {
    name                   = aws_api_gateway_domain_name.api[0].cloudfront_domain_name
    zone_id                = aws_api_gateway_domain_name.api[0].cloudfront_zone_id
    evaluate_target_health = false
  }
}
