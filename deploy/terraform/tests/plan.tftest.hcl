mock_provider "proxmox" {}

variables {
  node_name           = "pve1"
  node_ssh_host       = "192.0.2.10"
  pool_id             = "pve-assistant"
  template_file_id    = "local:vztmpl/test.tar.zst"
  ssh_public_key_file = "tests/test_key.pub"
  ollama_version      = "1.2.3"
  ipv4_address        = "192.0.2.50/24"
  ipv4_gateway        = "192.0.2.1"
  config_file         = "../config.example.toml"
}

run "the_container_is_locked_down" {
  command = plan

  assert {
    condition     = proxmox_virtual_environment_container.assistant.unprivileged
    error_message = "the container must be unprivileged"
  }
  assert {
    condition     = proxmox_virtual_environment_container.assistant.protection
    error_message = "removal protection must be on by default"
  }
}
