resource "proxmox_virtual_environment_container" "assistant" {
  node_name     = var.node_name
  vm_id         = var.vm_id
  pool_id       = var.pool_id
  description   = "pve-assistant, managed by Terraform"
  tags          = ["pve-assistant", "terraform"]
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
    user_account {
      keys = [trimspace(file(pathexpand(var.ssh_public_key_file)))] # no password at all
    }
  }
  wait_for_ip {
    ipv4 = true
  }

  lifecycle {
    # Both force a new container, which would lose the assistant's memory and audit log.
    ignore_changes = [operating_system[0].template_file_id, initialization[0].user_account]
  }
}

locals {
  api_url = coalesce(var.pve_api_url, "https://${var.node_ssh_host}:8006")
  host    = var.ipv4_address == "dhcp" ? proxmox_virtual_environment_container.assistant.ipv4["eth0"] : split("/", var.ipv4_address)[0]
  vars    = <<-EOT
    APP_REF=${var.app_ref}
    MODEL=${var.model}
    OLLAMA_VERSION=${var.ollama_version}
    INSTALL_OLLAMA=${var.install_ollama ? 1 : 0}
  EOT
}

# Installs or upgrades the application. No secret passes through here, so none can reach the state.
resource "terraform_data" "install" {
  triggers_replace = [
    proxmox_virtual_environment_container.assistant.id,
    local.vars,
    filesha256("${path.module}/../install.sh"),
    filesha256(var.config_file),
  ]

  connection {
    type        = "ssh"
    host        = local.host
    user        = "root"
    agent       = var.ssh_private_key_file == null
    private_key = var.ssh_private_key_file == null ? null : file(pathexpand(var.ssh_private_key_file))
  }

  provisioner "file" {
    source      = "${path.module}/../install.sh"
    destination = "/root/install.sh"
  }
  provisioner "file" {
    source      = var.config_file
    destination = "/root/config.toml"
  }
  provisioner "file" {
    content     = local.vars
    destination = "/root/install.vars"
  }
  provisioner "remote-exec" {
    inline = ["sh /root/install.sh"]
  }
}

# Gives the assistant its own read-only token. Runs on the node that holds the container: the secret never leaves the cluster.
resource "terraform_data" "identity" {
  triggers_replace = [terraform_data.install.id, filesha256("${path.module}/../bootstrap-identity.sh")]

  connection {
    type        = "ssh"
    host        = var.node_ssh_host
    user        = "root"
    agent       = var.node_ssh_private_key_file == null
    private_key = var.node_ssh_private_key_file == null ? null : file(pathexpand(var.node_ssh_private_key_file))
  }

  provisioner "file" {
    source      = "${path.module}/../bootstrap-identity.sh"
    destination = "/root/pve-assistant-bootstrap.sh"
  }
  provisioner "remote-exec" {
    inline = ["sh /root/pve-assistant-bootstrap.sh ${proxmox_virtual_environment_container.assistant.id} ${local.api_url}"]
  }
}
