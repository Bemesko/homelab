variable "project_id" {
  description = "Project with billing enabled (the free tier needs it; the e2-micro itself costs nothing)"
  type        = string
}

# Always Free: one non-preemptible e2-micro per month, only in these regions.
variable "region" {
  type    = string
  default = "us-east1"
  validation {
    condition     = contains(["us-west1", "us-central1", "us-east1"], var.region)
    error_message = "The Always Free e2-micro only exists in us-west1, us-central1 and us-east1."
  }
}

variable "zone" {
  type    = string
  default = "us-east1-b"
}

variable "machine_type" {
  type    = string
  default = "e2-micro"
  validation {
    condition     = var.machine_type == "e2-micro"
    error_message = "Only the e2-micro is in the Always Free tier."
  }
}

variable "boot_disk_gb" {
  type    = number
  default = 30
  validation {
    condition     = var.boot_disk_gb >= 10 && var.boot_disk_gb <= 30
    error_message = "Always Free includes 30 GB of standard persistent disk."
  }
}

variable "ubuntu_image_family" {
  type    = string
  default = "ubuntu-2604-lts-amd64"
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
  default = "gcp-micro"
}
