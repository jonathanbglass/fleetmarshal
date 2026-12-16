variable "aws_region" {
  type        = string
  default     = "us-east-1"
  description = "Control Tower home region. The landing zone API runs here, and this region must be one of governed_regions."
}

variable "create_organization" {
  type        = bool
  default     = true
  description = "Create the organization and turn on trusted service access. Set false when the management account already has an organization. Enable the service principals in the README on that organization before apply."
}

variable "governed_regions" {
  type        = list(string)
  default     = ["us-east-1"]
  description = "Regions the landing zone governs. Must include aws_region."
}

variable "landing_zone_version" {
  type        = string
  default     = "4.0"
  description = "Landing zone version passed to aws_controltower_landing_zone. This module builds the version 4 manifest."

  validation {
    condition     = can(regex("^4\\.", var.landing_zone_version))
    error_message = "landing_zone_version must be 4.x. The manifest omits organizationStructure, which version 4 removed."
  }
}

variable "security_ou_name" {
  type        = string
  default     = "Security"
  description = "OU directly under the organization root for the log archive and audit accounts. Landing zone 4.0 requires those accounts to share one OU under the root."
}

variable "organizational_unit_names" {
  type        = list(string)
  default     = ["Sandbox"]
  description = "More OUs directly under the root, such as Sandbox. The security OU is created separately."
}

variable "service_access_principals" {
  type = list(string)
  default = [
    "cloudtrail.amazonaws.com",
    "config.amazonaws.com",
    "config-multiaccountsetup.amazonaws.com",
    "controltower.amazonaws.com",
    "member.org.stacksets.cloudformation.amazonaws.com",
    "sso.amazonaws.com",
  ]
  description = "Trusted service principals on the organization when create_organization is true. backup.amazonaws.com is added when enable_backup is true."
}

variable "log_archive_account_name" {
  type        = string
  default     = "Log archive"
  description = "Name of the log archive account."
}

variable "log_archive_account_email" {
  type        = string
  description = "Email address for the log archive account. Use a placeholder such as log-archive@example.com in examples. The address must be unique in AWS."

  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.log_archive_account_email))
    error_message = "log_archive_account_email must be an email address, such as log-archive@example.com."
  }
}

variable "audit_account_name" {
  type        = string
  default     = "Audit"
  description = "Name of the audit (security) account."
}

variable "audit_account_email" {
  type        = string
  description = "Email address for the audit account. Use a placeholder such as audit@example.com in examples. The address must be unique in AWS."

  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.audit_account_email))
    error_message = "audit_account_email must be an email address, such as audit@example.com."
  }
}

variable "account_access_role_name" {
  type        = string
  default     = "OrganizationAccountAccessRole"
  description = "Role Organizations creates in each new account. Control Tower expects OrganizationAccountAccessRole."
}

variable "logging_bucket_retention_days" {
  type        = number
  default     = 365
  description = "Retention for the Control Tower logging bucket."

  validation {
    condition     = var.logging_bucket_retention_days >= 1
    error_message = "logging_bucket_retention_days must be at least 1."
  }
}

variable "access_logging_bucket_retention_days" {
  type        = number
  default     = 3650
  description = "Retention for the Control Tower access-logging bucket."

  validation {
    condition     = var.access_logging_bucket_retention_days >= 1
    error_message = "access_logging_bucket_retention_days must be at least 1."
  }
}

variable "logging_kms_key_arn" {
  type        = string
  default     = ""
  description = "Optional KMS key ARN for centralized logging. Empty lets Control Tower manage encryption."
}

variable "config_logging_bucket_retention_days" {
  type        = number
  default     = 365
  description = "Retention for the AWS Config logging bucket. The audit account is the Config account."

  validation {
    condition     = var.config_logging_bucket_retention_days >= 1
    error_message = "config_logging_bucket_retention_days must be at least 1."
  }
}

variable "config_access_logging_bucket_retention_days" {
  type        = number
  default     = 3650
  description = "Retention for the AWS Config access-logging bucket."

  validation {
    condition     = var.config_access_logging_bucket_retention_days >= 1
    error_message = "config_access_logging_bucket_retention_days must be at least 1."
  }
}

variable "config_kms_key_arn" {
  type        = string
  default     = ""
  description = "Optional KMS key ARN for AWS Config logs. Empty lets Control Tower manage encryption."
}

variable "enable_iam_identity_center" {
  type        = bool
  default     = true
  description = "Set accessManagement.enabled in the manifest. Enable IAM Identity Center in the home region before apply when this is true."
}

variable "enable_backup" {
  type        = bool
  default     = false
  description = "Set backup.enabled and pass the backup account ids. Off leaves backup out of the landing zone."
}

variable "backup_admin_account_id" {
  type        = string
  default     = ""
  description = "Backup administrator account id when enable_backup is true. 12 digits. Example 000000000000."
}

variable "central_backup_account_id" {
  type        = string
  default     = ""
  description = "Central backup account id when enable_backup is true. 12 digits. Example 000000000000."
}

variable "backup_kms_key_arn" {
  type        = string
  default     = ""
  description = "Optional KMS key ARN for AWS Backup. Empty omits the field."
}

variable "controls" {
  type = list(object({
    control_identifier = string
    target_ou_name     = string
    parameters = optional(list(object({
      key   = string
      value = string
    })), [])
  }))
  default     = []
  description = "Optional Control Tower controls. target_ou_name must be the security OU or one of organizational_unit_names. The OU must be registered before AWS accepts the control. control_identifier looks like arn:aws:controltower:us-east-1::control/EXAMPLE."
}

variable "account_factory_accounts" {
  type = list(object({
    name                = string
    email               = string
    ou_name             = string
    sso_user_email      = string
    sso_user_first_name = string
    sso_user_last_name  = string
  }))
  default     = []
  description = "Optional Account Factory accounts. Empty skips vending. Requires enable_iam_identity_center. ou_name must be an OU this module creates."
}

variable "account_factory_product_name" {
  type        = string
  default     = "AWS Control Tower Account Factory"
  description = "Service Catalog product name Control Tower publishes after the landing zone exists."
}

variable "account_factory_provisioning_artifact_name" {
  type        = string
  default     = "AWS Control Tower Account Factory"
  description = "Provisioning artifact name for the Account Factory product. The provider requires an artifact name or id. Change it when the product version uses a different name."
}

variable "account_factory_path_id" {
  type        = string
  default     = ""
  description = "Service Catalog path id. Empty uses the product default path. Set this when the product has more than one path."
}

variable "enable_member_role_stackset" {
  type        = bool
  default     = true
  description = "Deploy infrastructure/fleetmarshal-member-role.yaml org-wide with a service-managed stack set."
}

variable "member_role_stack_set_name" {
  type        = string
  default     = "FleetMarshal-Member-Roles"
  description = "Name of the member-role stack set."
}

variable "member_role_target_ou_ids" {
  type        = list(string)
  default     = []
  description = "OU ids for the member-role stack set. Empty targets the organization root, which covers member accounts and auto-deploys to new ones. Stack sets do not deploy into the management account."
}

variable "member_role_management_account_id" {
  type        = string
  default     = ""
  description = "ManagementAccountId parameter. Empty uses the account running this module. Example override 000000000000."

  validation {
    condition     = var.member_role_management_account_id == "" || can(regex("^[0-9]{12}$", var.member_role_management_account_id))
    error_message = "member_role_management_account_id must be 12 digits or empty."
  }
}

variable "member_role_connected_account_id" {
  type        = string
  default     = ""
  description = "ConnectedAccountId parameter, the account whose FleetMarshalRole may assume the member role. Empty uses member_role_management_account_id."

  validation {
    condition     = var.member_role_connected_account_id == "" || can(regex("^[0-9]{12}$", var.member_role_connected_account_id))
    error_message = "member_role_connected_account_id must be 12 digits or empty."
  }
}
