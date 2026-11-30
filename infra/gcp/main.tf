resource "google_compute_network" "this" {
  name                    = "homelab-cloud"
  auto_create_subnetworks = true
}

# No port 22 from the internet: Ansible reaches the VM through the tailnet. Only the WireGuard port of
# Tailscale comes in (direct connections; without it Tailscale still works through the relays).
resource "google_compute_firewall" "tailscale_direct" {
  name          = "homelab-cloud-tailscale-direct"
  network       = google_compute_network.this.name
  direction     = "INGRESS"
  source_ranges = ["0.0.0.0/0"]

  allow {
    protocol = "udp"
    ports    = ["41641"]
  }
}

data "google_compute_image" "ubuntu" {
  family  = var.ubuntu_image_family
  project = "ubuntu-os-cloud"
}

resource "google_compute_instance" "node" {
  name         = var.node_name
  machine_type = var.machine_type
  zone         = var.zone

  boot_disk {
    initialize_params {
      image = data.google_compute_image.ubuntu.self_link
      size  = var.boot_disk_gb
      type  = "pd-standard"
    }
  }

  network_interface {
    network = google_compute_network.this.id
    # Ephemeral public IP: free while attached to a running VM, and the node needs it to reach the internet.
    access_config {}
  }

  metadata = {
    user-data = templatefile("${path.module}/../cloud-init/node.yaml.tftpl", {
      hostname           = var.node_name
      ansible_user       = var.ansible_user
      ssh_keys           = var.ssh_public_keys
      tailscale_auth_key = var.tailscale_auth_key
      tailscale_tag      = "tag:homelab-cloud"
      oracle_iptables    = false
    })
  }

  # A newer image or a new cloud-init (the auth key is one-use) must never recreate the node.
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [boot_disk, metadata]
  }
}
