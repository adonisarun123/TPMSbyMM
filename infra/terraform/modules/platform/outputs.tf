output "load_balancer_dns" {
  description = "Point the api, booking and pms hostnames at this (CNAME or Route 53 alias)."
  value       = aws_lb.main.dns_name
}

output "cognito" {
  description = "Values the PMS web app needs at build time."
  value = {
    user_pool_id = aws_cognito_user_pool.staff.id
    client_id    = aws_cognito_user_pool_client.pms.id
    domain       = "https://${aws_cognito_user_pool_domain.staff.domain}.auth.${data.aws_region.current.name}.amazoncognito.com"
  }
}

output "ecs" {
  description = "Used by the deployment pipeline."
  value = {
    cluster        = aws_ecs_cluster.main.name
    migrate_task   = aws_ecs_task_definition.migrate.family
    app_subnet_ids = aws_subnet.app[*].id
    services       = [for k, _ in local.services : k]
  }
}

output "jobs_queue_url" {
  value = aws_sqs_queue.jobs.url
}

output "providers_secret_arn" {
  description = "Put WhatsApp, SMS and Exotel credentials here after sign-up."
  value       = aws_secretsmanager_secret.providers.arn
}

output "telephony_webhook_base" {
  description = "Give Exotel these URLs (plus /incoming, /answered, /completed and ?token=<telephony token in the app secret>)."
  value       = "https://${var.domain.api}/webhooks/telephony"
}

output "database_ips" {
  value = local.db_ips
}

output "dr_copies" {
  description = "Where this environment's backups are copied in Hyderabad. A recovery environment restores from these."
  value = {
    data_bucket  = aws_s3_bucket.dr["data"].bucket
    audit_bucket = aws_s3_bucket.dr["audit"].bucket
    kms_key_arn  = aws_kms_key.dr.arn
  }
}
