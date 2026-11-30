terraform {
  required_version = "~> 1.13.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}

# Credentials in GOOGLE_CREDENTIALS (service account JSON, exported by the Makefile from SOPS).
provider "google" {
  project = var.project_id
  region  = var.region
  zone    = var.zone
}
