locals {
  workflow_log_bucket_name = (
    var.workflow_log_bucket_name != ""
    ? var.workflow_log_bucket_name
    : "fleetmarshal-workflow-logs-${data.aws_caller_identity.current.account_id}"
  )
  workflow_log_kms_key_id = (
    var.workflow_log_kms_key_arn != ""
    ? var.workflow_log_kms_key_arn
    : "alias/fleetmarshal-workflow-logs"
  )
  workflow_log_writer_role_arn = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/${var.workflow_log_writer_role_name}"
}

resource "aws_s3_bucket" "workflow_logs" {
  count         = var.enable_workflow_log_archive ? 1 : 0
  bucket        = local.workflow_log_bucket_name
  force_destroy = false

  object_lock_enabled = var.workflow_log_object_lock_enabled
}

resource "aws_s3_bucket_versioning" "workflow_logs" {
  count  = var.enable_workflow_log_archive ? 1 : 0
  bucket = aws_s3_bucket.workflow_logs[0].id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "workflow_logs" {
  count  = var.enable_workflow_log_archive ? 1 : 0
  bucket = aws_s3_bucket.workflow_logs[0].id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = local.workflow_log_kms_key_id
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "workflow_logs" {
  count  = var.enable_workflow_log_archive ? 1 : 0
  bucket = aws_s3_bucket.workflow_logs[0].id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "workflow_logs" {
  count  = var.enable_workflow_log_archive ? 1 : 0
  bucket = aws_s3_bucket.workflow_logs[0].id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "workflow_logs" {
  count  = var.enable_workflow_log_archive ? 1 : 0
  bucket = aws_s3_bucket.workflow_logs[0].id

  rule {
    id     = "transition-and-expire-workflow-logs"
    status = "Enabled"

    filter {}

    transition {
      days          = var.workflow_log_transition_days
      storage_class = "GLACIER"
    }

    expiration {
      days = var.workflow_log_expiration_days
    }

    noncurrent_version_expiration {
      noncurrent_days = var.workflow_log_expiration_days
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }

  depends_on = [aws_s3_bucket_versioning.workflow_logs]
}

resource "aws_s3_bucket_object_lock_configuration" "workflow_logs" {
  count  = var.enable_workflow_log_archive && var.workflow_log_object_lock_enabled ? 1 : 0
  bucket = aws_s3_bucket.workflow_logs[0].id

  rule {
    default_retention {
      mode = "GOVERNANCE"
      days = var.workflow_log_object_lock_days
    }
  }

  depends_on = [aws_s3_bucket_versioning.workflow_logs]
}

data "aws_iam_policy_document" "workflow_logs" {
  count = var.enable_workflow_log_archive ? 1 : 0

  statement {
    sid     = "DenyInsecureTransport"
    effect  = "Deny"
    actions = ["s3:*"]
    resources = [
      aws_s3_bucket.workflow_logs[0].arn,
      "${aws_s3_bucket.workflow_logs[0].arn}/*",
    ]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }

  statement {
    sid       = "DenyUnencryptedPuts"
    effect    = "Deny"
    actions   = ["s3:PutObject"]
    resources = ["${aws_s3_bucket.workflow_logs[0].arn}/*"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "StringNotEquals"
      variable = "s3:x-amz-server-side-encryption"
      values   = ["aws:kms"]
    }
  }

  statement {
    sid    = "DenyDeployRoleReadAndDelete"
    effect = "Deny"
    actions = [
      "s3:GetObject",
      "s3:GetObjectVersion",
      "s3:DeleteObject",
      "s3:DeleteObjectVersion",
    ]
    resources = ["${aws_s3_bucket.workflow_logs[0].arn}/*"]

    principals {
      type        = "AWS"
      identifiers = [local.workflow_log_writer_role_arn]
    }
  }
}

resource "aws_s3_bucket_policy" "workflow_logs" {
  count  = var.enable_workflow_log_archive ? 1 : 0
  bucket = aws_s3_bucket.workflow_logs[0].id
  policy = data.aws_iam_policy_document.workflow_logs[0].json

  depends_on = [aws_s3_bucket_public_access_block.workflow_logs]
}
