resource "proxmox_virtual_environment_container" "assistant" {
  node_name   = var.node_name
  vm_id       = var.vm_id
  pool_id     = var.pool_id
  description = "pve-assistant, managed by Terraform"
  # No tags: Proxmox checks them against /vms/<id> only, not the pool, so a pool-scoped token cannot set them on create.
  unprivileged  = true
  start_on_boot = true
  protection    = var.protect

  features {
    nesting = true # the only feature flag an API token may set; systemd's sandboxing needs it
  }
  cpu {
    cores = var.cores
  }
  memory {
    dedicated = var.memory_mb
    swap      = 0
  }
  disk {
    datastore_id = var.datastore
    size         = var.disk_gb
  }
  operating_system {
    template_file_id = var.template_file_id
    type             = "debian"
  }
  network_interface {
    name   = "eth0"
    bridge = var.bridge
  }
  initialization {
    hostname = "pve-assistant"
    ip_config {
      ipv4 {
        address = var.ipv4_address
        gateway = var.ipv4_gateway
      }
    }
  }
  wait_for_ip {
    ipv4 = true
  }

  lifecycle {
    # A newer template would force a new container, which would lose the assistant's memory and audit log.
    ignore_changes = [operating_system[0].template_file_id]
  }
}

locals {
  ctid = proxmox_virtual_environment_container.assistant.id
  dir  = "/root/pve-assistant-${local.ctid}" # on the node
  vars = <<-EOT
    APP_REF=${var.app_ref}
    MODEL=${var.model}
    OLLAMA_VERSION=${var.ollama_version}
  EOT
}

# Installs or upgrades the assistant and, once, gives it a read-only token. Everything goes through the node with pct, so the
# container needs no SSH key or password, and no secret passes through Terraform or reaches its state.
resource "terraform_data" "install" {
  triggers_replace = [
    local.ctid,
    local.vars,
    filesha256("${path.module}/../install.sh"),
    filesha256("${path.module}/../into-container.sh"),
    filesha256(var.config_file),
  ]

  connection {
    type        = "ssh"
    host        = var.node_ssh_host
    user        = "root"
    agent       = var.ssh_private_key_file == null
    private_key = var.ssh_private_key_file == null ? null : file(pathexpand(var.ssh_private_key_file))
  }

  provisioner "remote-exec" {
    inline = ["mkdir -p ${local.dir}"]
  }
  provisioner "file" {
    source      = "${path.module}/../into-container.sh"
    destination = "${local.dir}/into-container.sh"
  }
  provisioner "file" {
    source      = "${path.module}/../install.sh"
    destination = "${local.dir}/install.sh"
  }
  provisioner "file" {
    source      = var.config_file
    destination = "${local.dir}/config.toml"
  }
  provisioner "file" {
    content     = local.vars
    destination = "${local.dir}/install.vars"
  }
  provisioner "remote-exec" {
    inline = ["sh ${local.dir}/into-container.sh ${local.ctid} https://${var.node_ssh_host}:8006"]
  }
}
