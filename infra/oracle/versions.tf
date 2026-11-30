terraform {
  required_version = "~> 1.13.0"

  required_providers {
    oci = {
      source  = "oracle/oci"
      version = "9.15.0"
    }
  }
}

# Credentials in the TF_VAR_* variables (exported by the Makefile from SOPS).
provider "oci" {
  tenancy_ocid = var.tenancy_ocid
  user_ocid    = var.user_ocid
  fingerprint  = var.api_key_fingerprint
  private_key  = var.api_private_key
  region       = var.region
}
