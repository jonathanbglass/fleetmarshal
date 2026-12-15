resource "aws_s3_bucket" "frontend" {
  bucket        = local.frontend_bucket_name
  force_destroy = false
}

resource "aws_s3_bucket_versioning" "frontend" {
  bucket = aws_s3_bucket.frontend.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "frontend" {
  bucket = aws_s3_bucket.frontend.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_public_access_block" "frontend" {
  bucket = aws_s3_bucket.frontend.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "frontend" {
  bucket = aws_s3_bucket.frontend.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_cloudfront_origin_access_control" "frontend" {
  name                              = "${var.service}-${var.stage}-frontend"
  description                       = "${var.service} ${var.stage} SPA"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

resource "aws_cloudfront_function" "spa" {
  name    = "${var.service}-${var.stage}-spa-router"
  runtime = "cloudfront-js-2.0"
  comment = "Rewrite client routes to index.html"
  publish = true
  code    = file("${path.module}/cloudfront/spa-router.js")
}

resource "aws_cloudfront_function" "headers" {
  name    = "${var.service}-${var.stage}-security-headers"
  runtime = "cloudfront-js-2.0"
  comment = "Add HTTP security headers"
  publish = true
  code = templatefile("${path.module}/cloudfront/security-headers.js.tftpl", {
    api_origin        = "https://${aws_api_gateway_rest_api.api.id}.execute-api.${var.aws_region}.amazonaws.com"
    cognito_idp       = "https://cognito-idp.${var.aws_region}.amazonaws.com"
    extra_connect_src = var.csp_extra_connect_src
  })
}

resource "aws_cloudfront_distribution" "frontend" {
  enabled             = true
  comment             = "${var.service} ${var.stage}"
  default_root_object = "index.html"
  price_class         = "PriceClass_100"
  aliases             = var.frontend_aliases
  http_version        = "http2and3"
  is_ipv6_enabled     = true

  origin {
    domain_name              = aws_s3_bucket.frontend.bucket_regional_domain_name
    origin_id                = "s3"
    origin_access_control_id = aws_cloudfront_origin_access_control.frontend.id
  }

  default_cache_behavior {
    target_origin_id       = "s3"
    viewer_protocol_policy = "redirect-to-https"
    allowed_methods        = ["GET", "HEAD", "OPTIONS"]
    cached_methods         = ["GET", "HEAD"]
    compress               = true
    cache_policy_id        = data.aws_cloudfront_cache_policy.caching_optimized.id

    function_association {
      event_type   = "viewer-request"
      function_arn = aws_cloudfront_function.spa.arn
    }

    function_association {
      event_type   = "viewer-response"
      function_arn = aws_cloudfront_function.headers.arn
    }
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = length(var.frontend_aliases) == 0
    acm_certificate_arn            = length(var.frontend_aliases) == 0 ? null : var.frontend_acm_certificate_arn
    ssl_support_method             = length(var.frontend_aliases) == 0 ? null : "sni-only"
    minimum_protocol_version       = length(var.frontend_aliases) == 0 ? "TLSv1" : "TLSv1.2_2021"
  }

  custom_error_response {
    error_code         = 403
    response_code      = 200
    response_page_path = "/index.html"
  }

  custom_error_response {
    error_code         = 404
    response_code      = 200
    response_page_path = "/index.html"
  }

  lifecycle {
    precondition {
      condition     = length(var.frontend_aliases) == 0 || var.frontend_acm_certificate_arn != ""
      error_message = "frontend_acm_certificate_arn is required when frontend_aliases is set."
    }
  }
}

data "aws_iam_policy_document" "frontend" {
  statement {
    sid     = "AllowCloudFrontRead"
    actions = ["s3:GetObject"]
    resources = [
      "${aws_s3_bucket.frontend.arn}/*",
    ]

    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.frontend.arn]
    }
  }
}

resource "aws_s3_bucket_policy" "frontend" {
  bucket = aws_s3_bucket.frontend.id
  policy = data.aws_iam_policy_document.frontend.json

  depends_on = [aws_s3_bucket_public_access_block.frontend]
}
