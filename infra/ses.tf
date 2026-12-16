# SES domain identity. Production access is a console request and is not
# represented here. Until that request is approved, SES delivers only to
# verified identities.

resource "aws_ses_domain_identity" "this" {
  count = var.enable_ses_domain ? 1 : 0

  domain = local.ses_domain
}

resource "aws_ses_domain_dkim" "this" {
  count = var.enable_ses_domain ? 1 : 0

  domain = aws_ses_domain_identity.this[0].domain
}

resource "aws_ses_domain_mail_from" "this" {
  count = var.enable_ses_domain && var.enable_ses_mail_from ? 1 : 0

  domain                 = aws_ses_domain_identity.this[0].domain
  mail_from_domain       = local.ses_mail_from_domain
  behavior_on_mx_failure = "UseDefaultValue"
}

resource "aws_route53_record" "ses_verification" {
  count = var.enable_ses_domain ? 1 : 0

  zone_id = local.dns_zone_id
  name    = "_amazonses.${local.ses_domain}."
  type    = "TXT"
  ttl     = 600
  records = [aws_ses_domain_identity.this[0].verification_token]
}

resource "aws_route53_record" "ses_dkim" {
  count = var.enable_ses_domain ? 3 : 0

  zone_id = local.dns_zone_id
  name    = "${aws_ses_domain_dkim.this[0].dkim_tokens[count.index]}._domainkey.${local.ses_domain}."
  type    = "CNAME"
  ttl     = 600
  records = ["${aws_ses_domain_dkim.this[0].dkim_tokens[count.index]}.dkim.amazonses.com"]
}

resource "aws_route53_record" "ses_mail_from_mx" {
  count = var.enable_ses_domain && var.enable_ses_mail_from ? 1 : 0

  zone_id = local.dns_zone_id
  name    = "${local.ses_mail_from_domain}."
  type    = "MX"
  ttl     = 600
  records = ["10 feedback-smtp.${var.aws_region}.amazonses.com"]
}

resource "aws_route53_record" "ses_mail_from_spf" {
  count = var.enable_ses_domain && var.enable_ses_mail_from ? 1 : 0

  zone_id = local.dns_zone_id
  name    = "${local.ses_mail_from_domain}."
  type    = "TXT"
  ttl     = 600
  records = ["v=spf1 include:amazonses.com ~all"]
}

resource "aws_ses_domain_identity_verification" "this" {
  count = var.enable_ses_domain && var.ses_wait_for_verification ? 1 : 0

  domain = aws_ses_domain_identity.this[0].id

  depends_on = [
    aws_route53_record.ses_verification,
    aws_route53_record.ses_dkim,
  ]
}
