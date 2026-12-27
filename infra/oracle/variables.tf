# The values come from infra/oracle/secrets.sops.yaml, as TF_VAR_<name> (`sops infra/oracle/secrets.sops.yaml` on the Pi).
# Use a Free Tier account and never upgrade it to Pay As You Go: then it cannot be billed (docs/adr/029). On "Out of host
# capacity", try later or change availability_domain_index. After the apply, add the VM to `k3s_agent` in the inventory.
variable "tenancy_ocid" {
  type = string
}

variable "user_ocid" {
  type = string
}

variable "api_key_fingerprint" {
  type = string
}

variable "api_private_key" {
  description = "PEM of the API signing key"
  type        = string
  sensitive   = true
}

variable "region" {
  description = "The tenancy's HOME region: Always Free resources only exist there"
  type        = string
}

variable "compartment_ocid" {
  description = "Compartment for the resources; empty = the tenancy root"
  type        = string
  default     = ""
}

# Only for a tenancy upgraded to Pay As You Go (ADR 029). A free-only tenancy cannot be billed, so there is
# nothing to guard; budgets only alert, they never stop spending.
variable "payg_budget_guard" {
  type    = bool
  default = false
}

variable "budget_alert_email" {
  description = "Receives the alert when anything starts to be billed (payg_budget_guard only)"
  type        = string
  default     = ""
  sensitive   = true
}

variable "tailscale_auth_key" {
  description = "One-use, short-lived, pre-authorized key tagged tag:homelab-cloud"
  type        = string
  sensitive   = true
}

variable "ssh_public_keys" {
  description = "Control node public keys (ansible_user's authorized_keys)"
  type        = list(string)
}

variable "ansible_user" {
  type    = string
  default = "ansible"
}

variable "node_name" {
  type    = string
  default = "oracle-a1"
}

# Always Free (June 2026): up to 2 OCPUs / 12 GB of Ampere A1 and 200 GB of block storage per tenancy.
variable "ocpus" {
  type    = number
  default = 2
  validation {
    condition     = var.ocpus >= 1 && var.ocpus <= 2
    error_message = "Always Free allows at most 2 A1 OCPUs in total."
  }
}

variable "memory_gb" {
  type    = number
  default = 12
  validation {
    condition     = var.memory_gb >= 1 && var.memory_gb <= 12
    error_message = "Always Free allows at most 12 GB of A1 memory in total."
  }
}

variable "boot_volume_gb" {
  type    = number
  default = 100
  validation {
    condition     = var.boot_volume_gb >= 50 && var.boot_volume_gb <= 200
    error_message = "Always Free allows 200 GB of block storage in total (the minimum boot volume is 50)."
  }
}

variable "ubuntu_version" {
  type    = string
  default = "26.04"
}

variable "availability_domain_index" {
  description = "Try another one when the apply says 'Out of host capacity'"
  type        = number
  default     = 0
}
