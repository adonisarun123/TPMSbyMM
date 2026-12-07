# ECS on EC2 (Graviton). Bridge networking with dynamic host ports, because a t4g.medium
# allows only 2 awsvpc tasks. Services: api, worker, web; plus a one-off migrate task.

resource "aws_security_group" "app" {
  name        = "${var.name}-app"
  description = "App servers"
  vpc_id      = aws_vpc.main.id
  egress {
    description = "Database, AWS APIs and providers through the NAT"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_ecs_cluster" "main" {
  name = var.name
}

data "aws_ssm_parameter" "ecs_ami" {
  name = "/aws/service/ecs/optimized-ami/amazon-linux-2023/arm64/recommended/image_id"
}

resource "aws_iam_role" "app_instance" {
  name               = "${var.name}-app-instance"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume.json
}

resource "aws_iam_role_policy_attachment" "app_instance" {
  for_each = toset([
    "arn:aws:iam::aws:policy/service-role/AmazonEC2ContainerServiceforEC2Role",
    "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore",
  ])
  role       = aws_iam_role.app_instance.name
  policy_arn = each.value
}

resource "aws_iam_instance_profile" "app_instance" {
  name = "${var.name}-app-instance"
  role = aws_iam_role.app_instance.name
}

resource "aws_launch_template" "app" {
  name_prefix            = "${var.name}-app-"
  image_id               = data.aws_ssm_parameter.ecs_ami.value
  instance_type          = var.app_instance_type
  vpc_security_group_ids = [aws_security_group.app.id]
  iam_instance_profile {
    arn = aws_iam_instance_profile.app_instance.arn
  }
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1 # containers in bridge mode can't reach the instance's credentials
  }
  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      volume_size = 30
      volume_type = "gp3"
      encrypted   = true
      kms_key_id  = aws_kms_key.data.arn
    }
  }
  user_data = base64encode(<<-EOT
    #!/bin/bash
    cat >> /etc/ecs/ecs.config <<CFG
    ECS_CLUSTER=${aws_ecs_cluster.main.name}
    ECS_ENABLE_TASK_IAM_ROLE=true
    ECS_CONTAINER_STOP_TIMEOUT=60s
    ECS_ENABLE_CONTAINER_METADATA=true
    CFG
  EOT
  )
}

resource "aws_autoscaling_group" "app" {
  name                = "${var.name}-app"
  min_size            = var.app_instance_count
  max_size            = var.app_instance_count + 1
  desired_capacity    = var.app_instance_count
  vpc_zone_identifier = aws_subnet.app[*].id
  health_check_type   = "EC2"
  launch_template {
    id      = aws_launch_template.app.id
    version = "$Latest"
  }
  tag {
    key                 = "Name"
    value               = "${var.name}-app"
    propagate_at_launch = true
  }
}

# ---------------------------------------------------------------- task roles
data "aws_iam_policy_document" "ecs_tasks_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "execution" {
  name               = "${var.name}-task-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
}

resource "aws_iam_role_policy_attachment" "execution" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "execution_secrets" {
  role = aws_iam_role.execution.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = [aws_secretsmanager_secret.app.arn, aws_secretsmanager_secret.providers.arn] },
      { Effect = "Allow", Action = ["kms:Decrypt"], Resource = [aws_kms_key.data.arn] },
    ]
  })
}

resource "aws_iam_role" "api" {
  name               = "${var.name}-api"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
}

resource "aws_iam_role_policy" "api" {
  role = aws_iam_role.api.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["sqs:SendMessage"], Resource = [aws_sqs_queue.jobs.arn] },
      { Effect = "Allow", Action = ["kms:GenerateDataKey", "kms:Decrypt"], Resource = [aws_kms_key.data.arn] },
      # Only the api can read recordings, to sign short-lived playback links.
      { Effect = "Allow", Action = ["s3:GetObject"], Resource = ["${aws_s3_bucket.data.arn}/recordings/*"] },
      # Staff management from the PMS admin screens.
      {
        Effect = "Allow"
        Action = ["cognito-idp:AdminCreateUser", "cognito-idp:AdminAddUserToGroup", "cognito-idp:AdminRemoveUserFromGroup",
          "cognito-idp:AdminDisableUser", "cognito-idp:AdminEnableUser", "cognito-idp:AdminUserGlobalSignOut",
        "cognito-idp:AdminSetUserMFAPreference"]
        Resource = [aws_cognito_user_pool.staff.arn]
      },
    ]
  })
}

resource "aws_iam_role" "worker" {
  name               = "${var.name}-worker"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
}

resource "aws_iam_role_policy" "worker" {
  role = aws_iam_role.worker.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:ChangeMessageVisibility", "sqs:GetQueueAttributes", "sqs:SendMessage"]
        Resource = [aws_sqs_queue.jobs.arn]
      },
      # Recordings: write only. The worker can't play them back.
      { Effect = "Allow", Action = ["s3:PutObject"], Resource = ["${aws_s3_bucket.data.arn}/recordings/*"] },
      # Sealed audit batches: write and read back for the daily check. No delete.
      { Effect = "Allow", Action = ["s3:PutObject", "s3:GetObject", "s3:GetObjectVersion"], Resource = ["arn:aws:s3:::${local.audit_bucket_name}/audit/*"] },
      { Effect = "Allow", Action = ["kms:GenerateDataKey", "kms:Decrypt"], Resource = local.audit_kms_keys },
    ]
  })
}

# ---------------------------------------------------------------- task definitions
locals {
  # A recovery environment keeps sealing audit batches into the copied archive, so the chain continues.
  audit_bucket_name = var.restore_from.enabled ? var.restore_from.audit_bucket : aws_s3_bucket.audit.bucket
  audit_kms_keys = var.restore_from.enabled ? [aws_kms_key.data.arn, aws_kms_key.audit.arn, var.restore_from.kms_key_arn] : [
  aws_kms_key.data.arn, aws_kms_key.audit.arn]

  app_environment = merge({
    MMPMS_ENV                      = var.environment
    MMPMS_AUTH_MODE                = "cognito"
    MMPMS_COGNITO_REGION           = data.aws_region.current.name
    MMPMS_COGNITO_USER_POOL_ID     = aws_cognito_user_pool.staff.id
    MMPMS_COGNITO_CLIENT_ID        = aws_cognito_user_pool_client.pms.id
    MMPMS_QUEUE_BACKEND            = "aws"
    MMPMS_JOBS_QUEUE_URL           = aws_sqs_queue.jobs.url
    MMPMS_AWS_REGION               = data.aws_region.current.name
    MMPMS_AUDIT_BUCKET             = local.audit_bucket_name
    MMPMS_RECORDINGS_BUCKET        = aws_s3_bucket.data.bucket
    MMPMS_PUBLIC_API_URL           = "https://${var.domain.api}"
    MMPMS_CORS_ORIGINS             = "https://${var.domain.booking},https://${var.domain.pms}"
    MMPMS_DATABASE_CA_CERT         = tls_self_signed_cert.db_ca.cert_pem    # public: the app trusts only this CA
    MMPMS_RECORDING_RETENTION_DAYS = tostring(var.recording_retention_days) # S3 deletes the audio on the same day
  }, var.app_settings)

  app_secret_keys = ["MMPMS_APP_SECRET", "MMPMS_DATABASE_URL", "MMPMS_VALKEY_URL", "MMPMS_TELEPHONY_WEBHOOK_TOKEN"]
  provider_secret_keys = ["MMPMS_WHATSAPP_WEBHOOK_SECRET", "MMPMS_SMS_WEBHOOK_SECRET", "MMPMS_META_VERIFY_TOKEN",
  "MMPMS_META_ACCESS_TOKEN", "MMPMS_EXOTEL_API_KEY", "MMPMS_EXOTEL_API_TOKEN"]

  provider_secrets = [for k in local.provider_secret_keys : { name = k, valueFrom = "${aws_secretsmanager_secret.providers.arn}:${k}::" }]

  backend_container = {
    image       = var.images.backend
    essential   = true
    environment = [for k, v in local.app_environment : { name = k, value = v }]
    secrets = concat(
      [for k in local.app_secret_keys : { name = k, valueFrom = "${aws_secretsmanager_secret.app.arn}:${k}::" }],
      local.provider_secrets,
    )
  }
}

resource "aws_cloudwatch_log_group" "service" {
  for_each          = toset(["api", "worker", "web", "migrate", "database"])
  name              = "/${var.name}/${each.key}"
  retention_in_days = var.log_retention_days
}

resource "aws_ecs_task_definition" "api" {
  family                   = "${var.name}-api"
  network_mode             = "bridge"
  requires_compatibilities = ["EC2"]
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.api.arn
  runtime_platform {
    cpu_architecture        = "ARM64"
    operating_system_family = "LINUX"
  }
  container_definitions = jsonencode([merge(local.backend_container, {
    name              = "api"
    memory            = 768
    memoryReservation = 384
    stopTimeout       = 30
    portMappings      = [{ containerPort = 8000, hostPort = 0, protocol = "tcp" }]
    healthCheck = {
      command     = ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=2)"]
      interval    = 30
      timeout     = 3
      retries     = 3
      startPeriod = 20
    }
    logConfiguration = { logDriver = "awslogs", options = {
      awslogs-group = aws_cloudwatch_log_group.service["api"].name, awslogs-region = data.aws_region.current.name, awslogs-stream-prefix = "api"
    } }
  })])
}

resource "aws_ecs_task_definition" "worker" {
  family                   = "${var.name}-worker"
  network_mode             = "bridge"
  requires_compatibilities = ["EC2"]
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.worker.arn
  runtime_platform {
    cpu_architecture        = "ARM64"
    operating_system_family = "LINUX"
  }
  container_definitions = jsonencode([merge(local.backend_container, {
    name              = "worker"
    command           = ["python", "-m", "mmpms.worker.main"]
    memory            = 512
    memoryReservation = 256
    stopTimeout       = 60 # finish the current queue message before stopping
    logConfiguration = { logDriver = "awslogs", options = {
      awslogs-group = aws_cloudwatch_log_group.service["worker"].name, awslogs-region = data.aws_region.current.name, awslogs-stream-prefix = "worker"
    } }
  })])
}

resource "aws_ecs_task_definition" "migrate" {
  family                   = "${var.name}-migrate"
  network_mode             = "bridge"
  requires_compatibilities = ["EC2"]
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.api.arn
  runtime_platform {
    cpu_architecture        = "ARM64"
    operating_system_family = "LINUX"
  }
  # Migrations connect as the schema owner; the api and worker use a role that can't change the schema.
  container_definitions = jsonencode([merge(local.backend_container, {
    name    = "migrate"
    command = ["alembic", "upgrade", "head"]
    memory  = 256
    secrets = concat([for k in local.app_secret_keys : {
      name      = k
      valueFrom = "${aws_secretsmanager_secret.app.arn}:${k == "MMPMS_DATABASE_URL" ? "MMPMS_MIGRATE_DATABASE_URL" : k}::"
    }], local.provider_secrets)
    logConfiguration = { logDriver = "awslogs", options = {
      awslogs-group = aws_cloudwatch_log_group.service["migrate"].name, awslogs-region = data.aws_region.current.name, awslogs-stream-prefix = "migrate"
    } }
  })])
}

resource "aws_ecs_task_definition" "web" {
  family                   = "${var.name}-web"
  network_mode             = "bridge"
  requires_compatibilities = ["EC2"]
  execution_role_arn       = aws_iam_role.execution.arn
  runtime_platform {
    cpu_architecture        = "ARM64"
    operating_system_family = "LINUX"
  }
  container_definitions = jsonencode([{
    name              = "web"
    image             = var.images.web
    essential         = true
    memory            = 128
    memoryReservation = 64
    portMappings      = [{ containerPort = 8080, hostPort = 0, protocol = "tcp" }]
    environment = [
      { name = "BOOKING_HOST", value = var.domain.booking },
      { name = "PMS_HOST", value = var.domain.pms },
      # What the Content-Security-Policy lets the pages connect to.
      { name = "API_ORIGIN", value = "https://${var.domain.api}" },
      { name = "API_WS_ORIGIN", value = "wss://${var.domain.api}" },
      { name = "COGNITO_ORIGIN", value = "https://${aws_cognito_user_pool_domain.staff.domain}.auth.${data.aws_region.current.name}.amazoncognito.com" },
      { name = "RECORDINGS_ORIGIN", value = "https://${aws_s3_bucket.data.bucket}.s3.${data.aws_region.current.name}.amazonaws.com https://${aws_s3_bucket.data.bucket}.s3.amazonaws.com" },
    ]
    logConfiguration = { logDriver = "awslogs", options = {
      awslogs-group = aws_cloudwatch_log_group.service["web"].name, awslogs-region = data.aws_region.current.name, awslogs-stream-prefix = "web"
    } }
  }])
}

# ---------------------------------------------------------------- services
locals {
  services = {
    api    = { task = aws_ecs_task_definition.api.arn, count = 2, tg = aws_lb_target_group.api.arn, port = 8000 }
    worker = { task = aws_ecs_task_definition.worker.arn, count = 2, tg = null, port = null }
    web    = { task = aws_ecs_task_definition.web.arn, count = 2, tg = aws_lb_target_group.web.arn, port = 8080 }
  }
}

resource "aws_ecs_service" "main" {
  for_each        = local.services
  name            = each.key
  cluster         = aws_ecs_cluster.main.id
  task_definition = each.value.task
  desired_count   = each.value.count
  launch_type     = "EC2"

  # Two small servers can't hold a spare copy of every task, so replace one task at a time.
  deployment_minimum_healthy_percent = 50
  deployment_maximum_percent         = 100
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  ordered_placement_strategy {
    type  = "spread"
    field = "attribute:ecs.availability-zone"
  }

  dynamic "load_balancer" {
    for_each = each.value.tg == null ? [] : [1]
    content {
      target_group_arn = each.value.tg
      container_name   = each.key
      container_port   = each.value.port
    }
  }

  lifecycle {
    ignore_changes = [task_definition] # CI deploys new task definitions
  }
  depends_on = [aws_lb_listener.https]
}
