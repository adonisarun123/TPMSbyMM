# Production environment. Create the state bucket once by hand (versioned, encrypted), then:
#   terraform init && terraform plan -var-file=production.tfvars
terraform {
  required_version = ">= 1.10"
  backend "s3" {
    bucket       = "REPLACE-WITH-STATE-BUCKET"
    key          = "mmpms/production.tfstate"
    region       = "ap-south-1"
    encrypt      = true
    use_lockfile = true
  }
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.80"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

provider "aws" {
  region = "ap-south-1" # Mumbai
  default_tags {
    tags = { Project = "mmpms", Environment = "production", ManagedBy = "terraform" }
  }
}

provider "aws" {
  alias  = "dr"
  region = "ap-south-2" # Hyderabad, for disaster recovery copies
  default_tags {
    tags = { Project = "mmpms", Environment = "production", ManagedBy = "terraform" }
  }
}

module "platform" {
  source = "../../modules/platform"
  providers = {
    aws    = aws
    aws.dr = aws.dr
  }

  name                 = "mmpms-production"
  environment          = "production"
  domain               = var.domain
  certificate_arn      = var.certificate_arn
  images               = var.images
  alert_email          = var.alert_email
  app_instance_count   = 2
  audit_retention_days = var.audit_retention_days
  app_settings         = var.app_settings

  telephony_webhook_cidrs = var.telephony_webhook_cidrs
}

variable "domain" {
  type = object({ api = string, booking = string, pms = string })
}
variable "certificate_arn" { type = string }
variable "images" {
  type = object({ backend = string, web = string, database = string })
}
variable "alert_email" { type = string }
variable "audit_retention_days" {
  type    = number
  default = 365
}
variable "app_settings" {
  type    = map(string)
  default = {}
}
variable "telephony_webhook_cidrs" {
  description = "Exotel's IP ranges; leave empty until Exotel confirms them."
  type        = list(string)
  default     = []
}

output "platform" {
  value = {
    load_balancer_dns    = module.platform.load_balancer_dns
    cognito              = module.platform.cognito
    ecs                  = module.platform.ecs
    providers_secret_arn = module.platform.providers_secret_arn
    dr_copies            = module.platform.dr_copies
  }
}
