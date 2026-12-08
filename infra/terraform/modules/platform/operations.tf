# Timed messages (EventBridge Scheduler -> SQS) and the alarms that page someone.

resource "aws_iam_role" "scheduler" {
  name = "${var.name}-scheduler"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "scheduler.amazonaws.com" } }]
  })
}

resource "aws_iam_role_policy" "scheduler" {
  role = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["sqs:SendMessage"], Resource = [aws_sqs_queue.jobs.arn] },
      { Effect = "Allow", Action = ["kms:GenerateDataKey", "kms:Decrypt"], Resource = [aws_kms_key.data.arn] },
    ]
  })
}

resource "aws_scheduler_schedule" "jobs" {
  for_each = {
    tick              = "rate(1 minute)"
    audit_export      = "rate(5 minutes)"
    audit_verify      = "cron(0 2 * * ? *)"  # daily, 07:30 IST
    data_requests_due = "cron(30 3 * * ? *)" # daily, 09:00 IST
    retention         = "cron(0 21 * * ? *)" # daily, 02:30 IST
  }
  name = "${var.name}-${replace(each.key, "_", "-")}"
  flexible_time_window {
    mode = "OFF"
  }
  schedule_expression = each.value
  target {
    arn      = aws_sqs_queue.jobs.arn
    role_arn = aws_iam_role.scheduler.arn
    input    = jsonencode({ type = each.key })
  }
}

# ---------------------------------------------------------------- alarms
resource "aws_sns_topic" "alerts" {
  name              = "${var.name}-alerts"
  kms_master_key_id = "alias/aws/sns"
}

resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

resource "aws_cloudwatch_log_metric_filter" "audit_chain" {
  name           = "${var.name}-audit-chain-problem"
  log_group_name = aws_cloudwatch_log_group.service["worker"].name
  pattern        = "\"AUDIT_CHAIN_PROBLEM\""
  metric_transformation {
    name      = "AuditChainProblems"
    namespace = var.name
    value     = "1"
  }
}

resource "aws_cloudwatch_log_metric_filter" "data_request_overdue" {
  name           = "${var.name}-data-request-overdue"
  log_group_name = aws_cloudwatch_log_group.service["worker"].name
  pattern        = "\"DATA_REQUEST_OVERDUE\""
  metric_transformation {
    name      = "DataRequestsOverdue"
    namespace = var.name
    value     = "1"
  }
}

resource "aws_cloudwatch_log_metric_filter" "webhook_gave_up" {
  name           = "${var.name}-webhook-gave-up"
  log_group_name = aws_cloudwatch_log_group.service["worker"].name
  pattern        = "\"WEBHOOK_EVENT_GAVE_UP\""
  metric_transformation {
    name      = "WebhookEventsGaveUp"
    namespace = var.name
    value     = "1"
  }
}

# Nightly database backups (backup-if-primary.sh) report into the database log group.
resource "aws_cloudwatch_log_metric_filter" "backups" {
  for_each       = { BackupsOk = "BACKUP_OK", BackupsFailed = "BACKUP_FAILED" }
  name           = "${var.name}-${each.key}"
  log_group_name = aws_cloudwatch_log_group.service["database"].name
  pattern        = "\"${each.value}\""
  metric_transformation {
    name          = each.key
    namespace     = var.name
    value         = "1"
    default_value = "0"
  }
}

# No successful backup for 26 hours: every hourly period in that span had none (missing counts).
resource "aws_cloudwatch_metric_alarm" "backup_missing" {
  alarm_name          = "${var.name}-backup-missing"
  alarm_description   = "No successful database backup in 26 hours. Check mmpms-backup.service on the primary database node; the Hyderabad copy expires old backups by age."
  namespace           = var.name
  metric_name         = "BackupsOk"
  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = 26
  datapoints_to_alarm = 26
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_log_metric_filter" "api_alerts" {
  for_each = {
    BreakGlassGrants       = "BREAK_GLASS_ALERT"
    BreakGlassFrequentUse  = "BREAK_GLASS_FREQUENT"
    SensitiveAccessGranted = "SENSITIVE_ACCESS_GRANTED"
    OtpDailyLimit          = "OTP_DAILY_LIMIT"
  }
  name           = "${var.name}-${each.key}"
  log_group_name = aws_cloudwatch_log_group.service["api"].name
  pattern        = "\"${each.value}\""
  metric_transformation {
    name      = each.key
    namespace = var.name
    value     = "1"
  }
}

locals {
  alarms = {
    break-glass = {
      description = "Someone opened a restricted record with break-glass access. Review it within one working day."
      namespace   = var.name
      metric      = "BreakGlassGrants"
      dimensions  = {}
      statistic   = "Sum"
      threshold   = 0
      period      = 60
    }
    break-glass-frequent = {
      description = "A staff member has used break-glass access more than 3 times in 7 days."
      namespace   = var.name
      metric      = "BreakGlassFrequentUse"
      dimensions  = {}
      statistic   = "Sum"
      threshold   = 0
      period      = 300
    }
    sensitive-access = {
      description = "An admin gave a staff account a sensitive department's records (no break-glass needed), or made a department not sensitive. Check it was intended."
      namespace   = var.name
      metric      = "SensitiveAccessGranted"
      dimensions  = {}
      statistic   = "Sum"
      threshold   = 0
      period      = 60
    }
    otp-daily-limit = {
      description = "A phone number reached the daily limit for sign-in codes; someone may be guessing codes for it."
      namespace   = var.name
      metric      = "OtpDailyLimit"
      dimensions  = {}
      statistic   = "Sum"
      threshold   = 0
      period      = 300
    }
    backup-failed = {
      description = "Last night's database backup failed. Check mmpms-backup.service and the database log group."
      namespace   = var.name
      metric      = "BackupsFailed"
      dimensions  = {}
      statistic   = "Sum"
      threshold   = 0
      period      = 300
    }
    audit-chain = {
      description = "The daily audit check found a gap or a changed batch."
      namespace   = var.name
      metric      = "AuditChainProblems"
      dimensions  = {}
      statistic   = "Sum"
      threshold   = 0
      period      = 300
    }
    data-request-overdue = {
      description = "A patient's data request or grievance is past its due date. See the PMS Data requests page."
      namespace   = var.name
      metric      = "DataRequestsOverdue"
      dimensions  = {}
      statistic   = "Sum"
      threshold   = 0
      period      = 300
    }
    webhook-gave-up = {
      description = "A provider event failed 5 times and is no longer retried. Check webhook_events.error."
      namespace   = var.name
      metric      = "WebhookEventsGaveUp"
      dimensions  = {}
      statistic   = "Sum"
      threshold   = 0
      period      = 300
    }
    jobs-dlq = {
      description = "Queue messages failed 5 times and moved to the dead-letter queue."
      namespace   = "AWS/SQS"
      metric      = "ApproximateNumberOfMessagesVisible"
      dimensions  = { QueueName = aws_sqs_queue.jobs_dlq.name }
      statistic   = "Maximum"
      threshold   = 0
      period      = 300
    }
    api-5xx = {
      description = "The api is returning server errors."
      namespace   = "AWS/ApplicationELB"
      metric      = "HTTPCode_Target_5XX_Count"
      dimensions  = { LoadBalancer = aws_lb.main.arn_suffix, TargetGroup = aws_lb_target_group.api.arn_suffix }
      statistic   = "Sum"
      threshold   = 20
      period      = 300
    }
    api-unhealthy = {
      description = "Fewer than two healthy api tasks."
      namespace   = "AWS/ApplicationELB"
      metric      = "UnHealthyHostCount"
      dimensions  = { LoadBalancer = aws_lb.main.arn_suffix, TargetGroup = aws_lb_target_group.api.arn_suffix }
      statistic   = "Maximum"
      threshold   = 0
      period      = 60
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "main" {
  for_each            = local.alarms
  alarm_name          = "${var.name}-${each.key}"
  alarm_description   = each.value.description
  namespace           = each.value.namespace
  metric_name         = each.value.metric
  dimensions          = each.value.dimensions
  statistic           = each.value.statistic
  period              = each.value.period
  evaluation_periods  = 1
  threshold           = each.value.threshold
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

# CloudTrail for API activity, kept with the other logs.
resource "aws_cloudtrail" "main" {
  name                          = var.name
  s3_bucket_name                = aws_s3_bucket.trail.id
  include_global_service_events = true
  is_multi_region_trail         = true
  enable_log_file_validation    = true
  depends_on                    = [aws_s3_bucket_policy.trail]
}

resource "aws_s3_bucket" "trail" {
  bucket = "${var.name}-trail-${data.aws_caller_identity.current.account_id}"
}

resource "aws_s3_bucket_public_access_block" "trail" {
  bucket                  = aws_s3_bucket.trail.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "trail" {
  bucket = aws_s3_bucket.trail.id
  rule {
    id     = "keep-180-days"
    status = "Enabled"
    filter {}
    expiration {
      days = max(180, var.log_retention_days)
    }
  }
}

resource "aws_s3_bucket_policy" "trail" {
  bucket = aws_s3_bucket.trail.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "AclCheck", Effect = "Allow", Principal = { Service = "cloudtrail.amazonaws.com" }, Action = "s3:GetBucketAcl", Resource = aws_s3_bucket.trail.arn },
      {
        Sid       = "Write", Effect = "Allow", Principal = { Service = "cloudtrail.amazonaws.com" }, Action = "s3:PutObject",
        Resource  = "${aws_s3_bucket.trail.arn}/AWSLogs/${data.aws_caller_identity.current.account_id}/*",
        Condition = { StringEquals = { "s3:x-amz-acl" = "bucket-owner-full-control" } }
      },
    ]
  })
}
