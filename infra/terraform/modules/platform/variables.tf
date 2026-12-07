variable "name" {
  description = "Prefix for every resource, e.g. mmpms-staging."
  type        = string
}

variable "environment" {
  description = "staging or production. Production turns on Object Lock compliance mode and deletion protection."
  type        = string
  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "environment must be staging or production."
  }
}

variable "vpc_cidr" {
  type    = string
  default = "10.40.0.0/16"
}

variable "azs" {
  description = "Three availability zones: the first two run the app and database, the third only the etcd witness."
  type        = list(string)
  default     = ["ap-south-1a", "ap-south-1b", "ap-south-1c"]
}

variable "domain" {
  description = "Hostnames served by the load balancer."
  type = object({
    api     = string
    booking = string
    pms     = string
  })
}

variable "certificate_arn" {
  description = "ACM certificate (in ap-south-1) covering the three hostnames."
  type        = string
}

variable "images" {
  description = "Container image URIs (with tags) for the backend, web and database images."
  type = object({
    backend  = string
    web      = string
    database = string
  })
}

variable "app_instance_type" {
  type    = string
  default = "t4g.medium"
}

variable "app_instance_count" {
  type    = number
  default = 2
}

variable "db_instance_type" {
  type    = string
  default = "t4g.medium"
}

variable "db_volume_gb" {
  type    = number
  default = 100
}

variable "audit_retention_days" {
  description = "How long sealed audit batches are locked. At least 180 days for CERT-In."
  type        = number
  default     = 365
  validation {
    condition     = var.audit_retention_days >= 180
    error_message = "CERT-In requires at least 180 days."
  }
}

variable "recording_retention_days" {
  description = "How long call recordings are kept, here and in Hyderabad. The app marks the calls expired on the same day."
  type        = number
  default     = 180
  validation {
    # Grievances must be answered within 90 days (DPDP Rules), so the recording outlives that.
    condition     = var.recording_retention_days > 90
    error_message = "Keep recordings for more than 90 days, the grievance deadline."
  }
}

variable "log_retention_days" {
  type    = number
  default = 180
}

variable "alert_email" {
  description = "Where alarms are sent. Confirm the SNS subscription email after the first apply."
  type        = string
}

variable "app_settings" {
  description = "Non-secret MMPMS_ settings passed to the api and worker."
  type        = map(string)
  default     = {}
}

variable "restore_from" {
  description = <<-EOT
    Disaster recovery only. When enabled, this environment carries on from another environment's
    Hyderabad copies: the database is built from its backups (and keeps archiving there), and audit
    batches keep being sealed into, and checked against, its copied audit archive, so the hash chain
    continues unbroken. kms_key_arn is the key those copies are encrypted with.
  EOT
  type = object({
    enabled      = bool
    data_bucket  = string
    audit_bucket = string
    kms_key_arn  = string
  })
  default = { enabled = false, data_bucket = "", audit_bucket = "", kms_key_arn = "" }
}

variable "telephony_webhook_cidrs" {
  description = "Exotel's published IP ranges. When set, the WAF blocks /webhooks/telephony from anywhere else."
  type        = list(string)
  default     = []
}
