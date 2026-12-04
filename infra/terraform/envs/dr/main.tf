# Disaster recovery environment in Hyderabad (ap-south-2).
#
# Applied only when the Mumbai region is lost (see docs/runbooks/disaster-recovery.md). The database
# is rebuilt from production's backups, which are copied to Hyderabad continuously; everything else
# is created fresh. Rehearse it twice a year with a test hostname.
#
#   terraform init && terraform apply -var-file=dr.tfvars
terraform {
  required_version = ">= 1.10"
  backend "s3" {
    # Keep this state in a bucket in Hyderabad, so it's reachable when Mumbai isn't.
    bucket       = "REPLACE-WITH-HYDERABAD-STATE-BUCKET"
    key          = "mmpms/dr.tfstate"
    region       = "ap-south-2"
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
  region = "ap-south-2" # Hyderabad
  default_tags {
    tags = { Project = "mmpms", Environment = "dr", ManagedBy = "terraform" }
  }
}

# While running in Hyderabad, copies go back to Mumbai, ready for when it returns.
provider "aws" {
  alias  = "dr"
  region = "ap-south-1"
  default_tags {
    tags = { Project = "mmpms", Environment = "dr", ManagedBy = "terraform" }
  }
}

module "platform" {
  source = "../../modules/platform"
  providers = {
    aws    = aws
    aws.dr = aws.dr
  }

  name                 = "mmpms-dr"
  environment          = "production"
  azs                  = ["ap-south-2a", "ap-south-2b", "ap-south-2c"]
  domain               = var.domain
  certificate_arn      = var.certificate_arn
  images               = var.images
  alert_email          = var.alert_email
  app_instance_count   = 2
  audit_retention_days = var.audit_retention_days
  app_settings         = var.app_settings

  restore_from = {
    enabled      = true
    data_bucket  = var.production_copies.data_bucket
    audit_bucket = var.production_copies.audit_bucket
    kms_key_arn  = var.production_copies.kms_key_arn
  }
}

variable "production_copies" {
  description = "Production's dr_copies output: the Hyderabad copies of its backups and audit archive, and their key."
  type        = object({ data_bucket = string, audit_bucket = string, kms_key_arn = string })
}
variable "domain" {
  type = object({ api = string, booking = string, pms = string })
}
variable "certificate_arn" {
  description = "An ACM certificate in ap-south-2 for the same hostnames."
  type        = string
}
variable "images" {
  description = "Image URIs in an ECR registry reachable from Hyderabad (replicate ECR to ap-south-2)."
  type        = object({ backend = string, web = string, database = string })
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

output "platform" {
  value = {
    load_balancer_dns = module.platform.load_balancer_dns
    cognito           = module.platform.cognito
    ecs               = module.platform.ecs
  }
}
