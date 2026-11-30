locals {
  compartment_id = var.compartment_ocid != "" ? var.compartment_ocid : var.tenancy_ocid
}

data "oci_identity_availability_domains" "this" {
  compartment_id = var.tenancy_ocid
}

data "oci_core_images" "ubuntu" {
  compartment_id           = local.compartment_id
  operating_system         = "Canonical Ubuntu"
  operating_system_version = var.ubuntu_version
  shape                    = "VM.Standard.A1.Flex"
  sort_by                  = "TIMECREATED"
  sort_order               = "DESC"
}

resource "oci_core_vcn" "this" {
  compartment_id = local.compartment_id
  display_name   = "homelab-cloud"
  cidr_blocks    = ["10.99.0.0/24"]
}

resource "oci_core_internet_gateway" "this" {
  compartment_id = local.compartment_id
  vcn_id         = oci_core_vcn.this.id
  display_name   = "homelab-cloud"
}

resource "oci_core_route_table" "this" {
  compartment_id = local.compartment_id
  vcn_id         = oci_core_vcn.this.id
  display_name   = "homelab-cloud"

  route_rules {
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_internet_gateway.this.id
  }
}

# No port 22 from the internet: Ansible reaches the VM through the tailnet. Only the WireGuard port of
# Tailscale comes in (direct connections; without it Tailscale still works through the relays).
resource "oci_core_security_list" "this" {
  compartment_id = local.compartment_id
  vcn_id         = oci_core_vcn.this.id
  display_name   = "homelab-cloud"

  egress_security_rules {
    destination = "0.0.0.0/0"
    protocol    = "all"
  }

  ingress_security_rules {
    source   = "0.0.0.0/0"
    protocol = "17" # UDP
    udp_options {
      min = 41641
      max = 41641
    }
  }
}

resource "oci_core_subnet" "this" {
  compartment_id    = local.compartment_id
  vcn_id            = oci_core_vcn.this.id
  display_name      = "homelab-cloud"
  cidr_block        = "10.99.0.0/24"
  route_table_id    = oci_core_route_table.this.id
  security_list_ids = [oci_core_security_list.this.id]
}

resource "oci_core_instance" "node" {
  compartment_id      = local.compartment_id
  availability_domain = data.oci_identity_availability_domains.this.availability_domains[var.availability_domain_index].name
  display_name        = var.node_name
  shape               = "VM.Standard.A1.Flex"

  shape_config {
    ocpus         = var.ocpus
    memory_in_gbs = var.memory_gb
  }

  source_details {
    source_type             = "image"
    source_id               = data.oci_core_images.ubuntu.images[0].id
    boot_volume_size_in_gbs = var.boot_volume_gb
  }

  create_vnic_details {
    subnet_id        = oci_core_subnet.this.id
    assign_public_ip = true
  }

  metadata = {
    user_data = base64encode(templatefile("${path.module}/../cloud-init/node.yaml.tftpl", {
      hostname           = var.node_name
      ansible_user       = var.ansible_user
      ssh_keys           = var.ssh_public_keys
      tailscale_auth_key = var.tailscale_auth_key
      tailscale_tag      = "tag:homelab-cloud"
      oracle_iptables    = true
    }))
  }

  # A newer image or a new cloud-init (the auth key is one-use) must never recreate the node.
  lifecycle {
    prevent_destroy = true
    ignore_changes  = [source_details, metadata]
  }
}

# Pay As You Go tenancies only: anything that starts to be billed warns by e-mail. A budget alerts, it does
# not stop spending; a free-only tenancy cannot be billed at all, so it does not need one.
resource "oci_budget_budget" "guard" {
  count          = var.payg_budget_guard ? 1 : 0
  compartment_id = var.tenancy_ocid
  display_name   = "homelab-cloud-guard"
  amount         = 1
  reset_period   = "MONTHLY"
  target_type    = "COMPARTMENT"
  targets        = [local.compartment_id]
}

resource "oci_budget_alert_rule" "guard" {
  count          = var.payg_budget_guard ? 1 : 0
  budget_id      = oci_budget_budget.guard[0].id
  display_name   = "any-spend"
  type           = "ACTUAL"
  threshold      = 0.01
  threshold_type = "ABSOLUTE"
  recipients     = var.budget_alert_email
  message        = "homelab-cloud: something outside the Always Free tier is being billed."
}
