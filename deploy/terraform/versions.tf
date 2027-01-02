terraform {
  required_version = ">= 1.9"
  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "~> 0.127.0" # 0.x: a new minor version may break things, so move it on purpose
    }
  }
}

# The endpoint and the token come from PROXMOX_VE_ENDPOINT and PROXMOX_VE_API_TOKEN: neither is in a file or in state.
provider "proxmox" {}
