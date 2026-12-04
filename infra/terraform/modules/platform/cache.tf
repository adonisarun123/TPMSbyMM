# Valkey for agent presence and real-time events (screen pops) between api tasks.
# It holds only staff IDs and statuses; nothing in it is needed after a restart, so one small
# node is enough. Encrypted in transit and at rest, with an auth token.

resource "random_password" "valkey" {
  length  = 40
  special = false
}

resource "aws_security_group" "valkey" {
  name        = "${var.name}-valkey"
  description = "Valkey, reachable only from the app servers"
  vpc_id      = aws_vpc.main.id
}

resource "aws_vpc_security_group_ingress_rule" "valkey_from_app" {
  security_group_id            = aws_security_group.valkey.id
  referenced_security_group_id = aws_security_group.app.id
  from_port                    = 6379
  to_port                      = 6379
  ip_protocol                  = "tcp"
  description                  = "Valkey from the app servers"
}

resource "aws_elasticache_subnet_group" "valkey" {
  name       = "${var.name}-valkey"
  subnet_ids = aws_subnet.app[*].id
}

resource "aws_elasticache_replication_group" "valkey" {
  replication_group_id       = "${var.name}-valkey"
  description                = "Agent presence and real-time events"
  engine                     = "valkey"
  engine_version             = "8.0"
  node_type                  = "cache.t4g.micro"
  num_cache_clusters         = 1
  port                       = 6379
  subnet_group_name          = aws_elasticache_subnet_group.valkey.name
  security_group_ids         = [aws_security_group.valkey.id]
  at_rest_encryption_enabled = true
  kms_key_id                 = aws_kms_key.data.arn
  transit_encryption_enabled = true
  auth_token                 = random_password.valkey.result
  automatic_failover_enabled = false
  apply_immediately          = var.environment != "production"
}

locals {
  valkey_url = "rediss://:${random_password.valkey.result}@${aws_elasticache_replication_group.valkey.primary_endpoint_address}:6379/0"
}
