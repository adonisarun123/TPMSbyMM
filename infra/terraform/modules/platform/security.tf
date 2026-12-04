# Encryption keys, application secrets and staff sign-in (Cognito with TOTP MFA).

resource "aws_kms_key" "data" {
  description             = "${var.name}: database disks, backups, recordings, queues and secrets"
  enable_key_rotation     = true
  deletion_window_in_days = 30
}

resource "aws_kms_alias" "data" {
  name          = "alias/${var.name}-data"
  target_key_id = aws_kms_key.data.key_id
}

resource "aws_kms_key" "audit" {
  description             = "${var.name}: sealed audit log batches"
  enable_key_rotation     = true
  deletion_window_in_days = 30
}

resource "aws_kms_alias" "audit" {
  name          = "alias/${var.name}-audit"
  target_key_id = aws_kms_key.audit.key_id
}

# ---------------------------------------------------------------- secrets
# Values are generated here and never appear in variables or the repository.
resource "random_password" "app_secret" {
  length  = 48
  special = false
}

resource "random_password" "db" {
  for_each = toset(["superuser", "replication", "owner", "app"])
  length   = 32
  special  = false
}

resource "aws_secretsmanager_secret" "app" {
  name       = "${var.name}/app"
  kms_key_id = aws_kms_key.data.arn
}

resource "aws_secretsmanager_secret_version" "app" {
  secret_id = aws_secretsmanager_secret.app.id
  secret_string = jsonencode({
    MMPMS_APP_SECRET           = random_password.app_secret.result
    MMPMS_DATABASE_URL         = local.database_url
    MMPMS_MIGRATE_DATABASE_URL = local.migrate_database_url
    # Fill these in after the providers are signed up (aws secretsmanager put-secret-value).
    MMPMS_WHATSAPP_WEBHOOK_SECRET = "set-after-provider-signup"
    MMPMS_SMS_WEBHOOK_SECRET      = "set-after-provider-signup"
    MMPMS_META_VERIFY_TOKEN       = "set-after-provider-signup"
    MMPMS_META_ACCESS_TOKEN       = "set-after-provider-signup"
  })
  lifecycle {
    ignore_changes = [secret_string] # provider secrets are edited outside Terraform
  }
}

resource "aws_secretsmanager_secret" "db" {
  name       = "${var.name}/database"
  kms_key_id = aws_kms_key.data.arn
}

resource "aws_secretsmanager_secret_version" "db" {
  secret_id = aws_secretsmanager_secret.db.id
  secret_string = jsonencode({
    superuser   = random_password.db["superuser"].result
    replication = random_password.db["replication"].result
    owner       = random_password.db["owner"].result
    app         = random_password.db["app"].result
  })
}

# ---------------------------------------------------------------- staff sign-in
resource "aws_cognito_user_pool" "staff" {
  name                     = "${var.name}-staff"
  mfa_configuration        = "ON"
  deletion_protection      = var.environment == "production" ? "ACTIVE" : "INACTIVE"
  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]

  software_token_mfa_configuration {
    enabled = true # authenticator apps only; SMS codes are not offered
  }

  password_policy {
    minimum_length                   = 12
    require_lowercase                = true
    require_uppercase                = true
    require_numbers                  = true
    require_symbols                  = false
    temporary_password_validity_days = 3
  }

  admin_create_user_config {
    allow_admin_create_user_only = true # staff accounts are created by admins, never self sign-up
  }

  account_recovery_setting {
    recovery_mechanism {
      name     = "verified_email"
      priority = 1
    }
  }
}

resource "aws_cognito_user_group" "roles" {
  for_each     = toset(["ADMIN", "SUPERVISOR", "AGENT", "FRONT_DESK", "DOCTOR", "AUDITOR"])
  name         = each.key
  user_pool_id = aws_cognito_user_pool.staff.id
}

resource "aws_cognito_user_pool_domain" "staff" {
  domain       = "${var.name}-staff"
  user_pool_id = aws_cognito_user_pool.staff.id
}

resource "aws_cognito_user_pool_client" "pms" {
  name                                 = "${var.name}-pms-web"
  user_pool_id                         = aws_cognito_user_pool.staff.id
  generate_secret                      = false # public browser client using PKCE
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["openid", "email"]
  supported_identity_providers         = ["COGNITO"]
  callback_urls                        = ["https://${var.domain.pms}/auth/callback"]
  logout_urls                          = ["https://${var.domain.pms}"]
  access_token_validity                = 15
  id_token_validity                    = 15
  refresh_token_validity               = 12
  token_validity_units {
    access_token  = "minutes"
    id_token      = "minutes"
    refresh_token = "hours"
  }
  prevent_user_existence_errors = "ENABLED"
  enable_token_revocation       = true
}
