# Buckets and queues.
#  - data bucket: database backups (pgBackRest) and, from phase 2, call recordings
#  - audit bucket: sealed audit batches, locked with S3 Object Lock
#  - both copied to Hyderabad (ap-south-2) for disaster recovery
#  - jobs queue with a dead-letter queue

locals {
  object_lock_mode = var.environment == "production" ? "COMPLIANCE" : "GOVERNANCE"
}

resource "aws_s3_bucket" "data" {
  bucket = "${var.name}-data-${data.aws_caller_identity.current.account_id}"
}

resource "aws_s3_bucket" "audit" {
  bucket              = "${var.name}-audit-${data.aws_caller_identity.current.account_id}"
  object_lock_enabled = true
}

resource "aws_s3_bucket_object_lock_configuration" "audit" {
  bucket = aws_s3_bucket.audit.id
  rule {
    default_retention {
      # COMPLIANCE can't be shortened or removed by anyone until it expires. Staging uses GOVERNANCE.
      mode = local.object_lock_mode
      days = var.audit_retention_days
    }
  }
}

resource "aws_s3_bucket_versioning" "main" {
  for_each = { data = aws_s3_bucket.data.id, audit = aws_s3_bucket.audit.id }
  bucket   = each.value
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "data" {
  bucket = aws_s3_bucket.data.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.data.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "audit" {
  bucket = aws_s3_bucket.audit.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.audit.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "main" {
  for_each                = { data = aws_s3_bucket.data.id, audit = aws_s3_bucket.audit.id }
  bucket                  = each.value
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

data "aws_iam_policy_document" "tls_only" {
  for_each = { data = aws_s3_bucket.data.arn, audit = aws_s3_bucket.audit.arn }
  statement {
    sid       = "DenyPlainHttp"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [each.value, "${each.value}/*"]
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
}

resource "aws_s3_bucket_policy" "tls_only" {
  for_each = { data = aws_s3_bucket.data.id, audit = aws_s3_bucket.audit.id }
  bucket   = each.value
  policy   = data.aws_iam_policy_document.tls_only[each.key].json
}

resource "aws_s3_bucket_lifecycle_configuration" "data" {
  bucket = aws_s3_bucket.data.id
  rule {
    id     = "recordings-to-instant-retrieval"
    status = "Enabled"
    filter {
      prefix = "recordings/"
    }
    transition {
      days          = 90
      storage_class = "GLACIER_IR" # cheaper, still plays instantly
    }
  }
  rule {
    id     = "expire-old-backup-versions"
    status = "Enabled"
    filter {
      prefix = "pgbackrest/"
    }
    noncurrent_version_expiration {
      noncurrent_days = 7
    }
  }
}

# ---------------------------------------------------------------- Hyderabad copies
resource "aws_kms_key" "dr" {
  provider                = aws.dr
  description             = "${var.name}: disaster recovery copies"
  enable_key_rotation     = true
  deletion_window_in_days = 30
}

resource "aws_s3_bucket" "dr" {
  for_each            = toset(["data", "audit"])
  provider            = aws.dr
  bucket              = "${var.name}-${each.key}-dr-${data.aws_caller_identity.current.account_id}"
  object_lock_enabled = each.key == "audit"
}

resource "aws_s3_bucket_versioning" "dr" {
  for_each = aws_s3_bucket.dr
  provider = aws.dr
  bucket   = each.value.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_public_access_block" "dr" {
  for_each                = aws_s3_bucket.dr
  provider                = aws.dr
  bucket                  = each.value.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_object_lock_configuration" "dr_audit" {
  provider = aws.dr
  bucket   = aws_s3_bucket.dr["audit"].id
  rule {
    default_retention {
      mode = local.object_lock_mode
      days = var.audit_retention_days
    }
  }
}

data "aws_iam_policy_document" "replication_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["s3.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "replication" {
  name               = "${var.name}-s3-replication"
  assume_role_policy = data.aws_iam_policy_document.replication_assume.json
}

data "aws_iam_policy_document" "replication" {
  statement {
    actions   = ["s3:GetReplicationConfiguration", "s3:ListBucket"]
    resources = [aws_s3_bucket.data.arn, aws_s3_bucket.audit.arn]
  }
  statement {
    actions = ["s3:GetObjectVersionForReplication", "s3:GetObjectVersionAcl", "s3:GetObjectVersionTagging",
    "s3:GetObjectRetention", "s3:GetObjectLegalHold"]
    resources = ["${aws_s3_bucket.data.arn}/*", "${aws_s3_bucket.audit.arn}/*"]
  }
  statement {
    actions   = ["s3:ReplicateObject", "s3:ReplicateDelete", "s3:ReplicateTags", "s3:ObjectOwnerOverrideToBucketOwner"]
    resources = [for b in aws_s3_bucket.dr : "${b.arn}/*"]
  }
  statement {
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.data.arn, aws_kms_key.audit.arn]
  }
  statement {
    actions   = ["kms:Encrypt", "kms:GenerateDataKey"]
    resources = [aws_kms_key.dr.arn]
  }
}

resource "aws_iam_role_policy" "replication" {
  role   = aws_iam_role.replication.id
  policy = data.aws_iam_policy_document.replication.json
}

resource "aws_s3_bucket_replication_configuration" "to_dr" {
  for_each   = { data = aws_s3_bucket.data.id, audit = aws_s3_bucket.audit.id }
  depends_on = [aws_s3_bucket_versioning.main, aws_s3_bucket_versioning.dr]
  bucket     = each.value
  role       = aws_iam_role.replication.arn
  rule {
    id     = "to-hyderabad"
    status = "Enabled"
    filter {}
    delete_marker_replication {
      status = "Disabled"
    }
    source_selection_criteria {
      sse_kms_encrypted_objects {
        status = "Enabled"
      }
    }
    destination {
      bucket        = aws_s3_bucket.dr[each.key].arn
      storage_class = "STANDARD_IA"
      encryption_configuration {
        replica_kms_key_id = aws_kms_key.dr.arn
      }
    }
  }
}

# ---------------------------------------------------------------- jobs queue
resource "aws_sqs_queue" "jobs_dlq" {
  name                      = "${var.name}-jobs-dlq"
  message_retention_seconds = 1209600
  kms_master_key_id         = aws_kms_key.data.id
}

resource "aws_sqs_queue" "jobs" {
  name                       = "${var.name}-jobs"
  visibility_timeout_seconds = 120
  receive_wait_time_seconds  = 20
  kms_master_key_id          = aws_kms_key.data.id
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.jobs_dlq.arn
    maxReceiveCount     = 5
  })
}
