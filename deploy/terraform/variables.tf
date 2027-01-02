variable "node_name" { type = string }
variable "vm_id" {
  type    = number
  default = null # null: the next free id
}
variable "pool_id" {
  type    = string
  default = "pve-assistant" # the pool prepare-cluster.sh makes
}
variable "datastore" {
  type    = string
  default = "local-lvm"
}
variable "bridge" {
  type    = string
  default = "vmbr0"
}
variable "template_file_id" {
  type        = string
  description = "A Debian 13 standard template already on the node, as local:vztmpl/<file>"
}
variable "cores" {
  type    = number
  default = 4
}
variable "memory_mb" {
  type    = number
  default = 10240 # the assistant plus a 4B model; 8 GB ran out in testing
}
variable "disk_gb" {
  type    = number
  default = 20
}
variable "ipv4_address" {
  type    = string
  default = "dhcp" # or "192.0.2.50/24"
}
variable "ipv4_gateway" {
  type    = string
  default = null
}
variable "protect" {
  type    = bool
  default = true # Proxmox then refuses to remove the container or its disk
}
variable "app_ref" {
  type    = string
  default = "v0.2.0"
  validation {
    condition     = can(regex("^[A-Za-z0-9._/-]+$", var.app_ref))
    error_message = "app_ref must be a tag, branch or commit."
  }
}
variable "ollama_version" {
  type    = string
  default = "0.40.26" # the release tested on a cluster
  validation {
    condition     = can(regex("^[0-9]+\\.[0-9]+\\.[0-9]+$", var.ollama_version))
    error_message = "Give an exact Ollama version, such as 1.2.3."
  }
}
variable "model" {
  type    = string
  default = "qwen3.5:4b"
  validation {
    condition     = can(regex("^[A-Za-z0-9._:/-]+$", var.model))
    error_message = "Not a model name."
  }
}
variable "config_file" {
  type    = string
  default = "../config.example.toml" # or your own copy, config.toml (no secrets in it; git-ignored)
}
variable "node_ssh_host" {
  type        = string
  description = "Address of the node named in node_name; Terraform signs in as root there"
  validation {
    condition     = can(regex("^[A-Za-z0-9.-]+$", var.node_ssh_host))
    error_message = "A host name or an IPv4 address."
  }
}
variable "ssh_private_key_file" {
  type    = string
  default = null # null: use the SSH agent
}
