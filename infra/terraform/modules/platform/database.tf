# Self-hosted PostgreSQL 16 with Patroni (Option B).
#   db-0, db-1: PostgreSQL + Patroni + etcd, one per app AZ, each with its own encrypted EBS volume
#   db-2:       etcd only (t4g.micro witness in the third AZ), so a single AZ loss keeps a quorum
# Failover is automatic. The app connects with a two-host URL and target_session_attrs=read-write,
# so new connections always find the current primary. WAL is archived to S3 every 60 seconds
# with pgBackRest, with a full backup every night.
#
# Validate failover and restore in staging before relying on this in production.

locals {
  db_cluster  = "${var.name}-pg"
  db_names    = ["db-0", "db-1", "db-2"]
  db_ips      = [for i in range(3) : cidrhost(local.db_cidrs[i], 10)]
  db_roles    = ["data", "data", "witness"]
  etcd_hosts  = join(",", [for ip in local.db_ips : "${ip}:2379"])
  etcd_peers  = join(",", [for i in range(3) : "${local.db_names[i]}=http://${local.db_ips[i]}:2380"])
  db_hosts_qs = join("&", [for ip in slice(local.db_ips, 0, 2) : "host=${ip}:5432"])

  database_url         = "postgresql+psycopg://mmpms_app:${random_password.db["app"].result}@/mmpms?${local.db_hosts_qs}&target_session_attrs=read-write&sslmode=prefer"
  migrate_database_url = "postgresql+psycopg://mmpms_owner:${random_password.db["owner"].result}@/mmpms?${local.db_hosts_qs}&target_session_attrs=read-write&sslmode=prefer"
}

resource "aws_security_group" "db" {
  name        = "${var.name}-db"
  description = "PostgreSQL, Patroni and etcd"
  vpc_id      = aws_vpc.main.id
  egress {
    description = "AWS APIs (S3, Secrets Manager, ECR) through the NAT and S3 endpoint"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_vpc_security_group_ingress_rule" "db_from_app" {
  security_group_id            = aws_security_group.db.id
  referenced_security_group_id = aws_security_group.app.id
  from_port                    = 5432
  to_port                      = 5432
  ip_protocol                  = "tcp"
  description                  = "PostgreSQL from the app servers"
}

resource "aws_vpc_security_group_ingress_rule" "db_internal" {
  for_each                     = { postgres = 5432, patroni = 8008, etcd_client = 2379, etcd_peer = 2380 }
  security_group_id            = aws_security_group.db.id
  referenced_security_group_id = aws_security_group.db.id
  from_port                    = each.value
  to_port                      = each.value
  ip_protocol                  = "tcp"
  description                  = "Cluster traffic: ${each.key}"
}

resource "aws_iam_role" "db" {
  name               = "${var.name}-db"
  assume_role_policy = data.aws_iam_policy_document.ec2_assume.json
}

resource "aws_iam_role_policy_attachment" "db" {
  for_each = toset([
    "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore",
    "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly",
  ])
  role       = aws_iam_role.db.name
  policy_arn = each.value
}

locals {
  # Normally backups go to this environment's data bucket. A recovery environment restores from, and
  # keeps archiving to, the copied backups it was given instead.
  backup_bucket_name = var.database_restore.enabled ? var.database_restore.bucket : aws_s3_bucket.data.bucket
  backup_bucket_arn  = "arn:aws:s3:::${local.backup_bucket_name}"
  backup_kms_keys    = var.database_restore.enabled ? [aws_kms_key.data.arn, var.database_restore.kms_key_arn] : [aws_kms_key.data.arn]
}

resource "aws_iam_role_policy" "db" {
  role = aws_iam_role.db.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = [aws_secretsmanager_secret.db.arn] },
      { Effect = "Allow", Action = ["s3:ListBucket"], Resource = [local.backup_bucket_arn], Condition = { StringLike = { "s3:prefix" = ["pgbackrest/*", "pgbackrest"] } } },
      { Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"], Resource = ["${local.backup_bucket_arn}/pgbackrest/*"] },
      { Effect = "Allow", Action = ["kms:Decrypt", "kms:GenerateDataKey"], Resource = local.backup_kms_keys },
    ]
  })
}

resource "aws_iam_instance_profile" "db" {
  name = "${var.name}-db"
  role = aws_iam_role.db.name
}

resource "aws_ebs_volume" "db" {
  count             = 2
  availability_zone = var.azs[count.index]
  size              = var.db_volume_gb
  type              = "gp3"
  encrypted         = true
  kms_key_id        = aws_kms_key.data.arn
  tags              = { Name = "${var.name}-${local.db_names[count.index]}-data" }
  lifecycle {
    prevent_destroy = false # set to true once production holds real data
  }
}

resource "aws_instance" "db" {
  count                  = 3
  ami                    = data.aws_ssm_parameter.al2023_arm.value
  instance_type          = local.db_roles[count.index] == "witness" ? "t4g.micro" : var.db_instance_type
  subnet_id              = aws_subnet.db[count.index].id
  private_ip             = local.db_ips[count.index]
  vpc_security_group_ids = [aws_security_group.db.id]
  iam_instance_profile   = aws_iam_instance_profile.db.name
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1 # containers use host networking, so no extra hop
  }
  root_block_device {
    volume_size = 20
    volume_type = "gp3"
    encrypted   = true
    kms_key_id  = aws_kms_key.data.arn
  }
  user_data = templatefile("${path.module}/templates/db-node.sh.tftpl", {
    role          = local.db_roles[count.index]
    node_name     = local.db_names[count.index]
    ip            = local.db_ips[count.index]
    cluster       = local.db_cluster
    etcd_image    = "quay.io/coreos/etcd:v3.5.17"
    etcd_peers    = local.etcd_peers
    etcd_hosts    = local.etcd_hosts
    db_image      = var.images.database
    region        = data.aws_region.current.name
    secret_arn    = aws_secretsmanager_secret.db.arn
    backup_bucket = local.backup_bucket_name
    restore       = var.database_restore.enabled
    volume_id     = count.index < 2 ? replace(aws_ebs_volume.db[count.index].id, "-", "") : ""
    log_group     = aws_cloudwatch_log_group.service["database"].name
    ecr_registry  = split("/", var.images.database)[0]
  })
  user_data_replace_on_change = false
  tags                        = { Name = "${var.name}-${local.db_names[count.index]}", Role = local.db_roles[count.index] }
  lifecycle {
    ignore_changes = [ami, user_data]
  }
}

resource "aws_volume_attachment" "db" {
  count       = 2
  device_name = "/dev/sdf"
  volume_id   = aws_ebs_volume.db[count.index].id
  instance_id = aws_instance.db[count.index].id
}
