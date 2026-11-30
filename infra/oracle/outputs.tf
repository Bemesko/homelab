output "node_public_ip" {
  value = oci_core_instance.node.public_ip
}

output "node_name" {
  value = oci_core_instance.node.display_name
}
