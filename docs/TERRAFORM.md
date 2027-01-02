<img src="assets/terraform.svg" alt="Deploy with Terraform: One apply: container, assistant and a read-only token." width="100%">

<p align="center">
<a href="../README.md">README</a> ·
<b>Terraform</b> ·
<a href="SETUP.md">Setup</a> ·
<a href="OPERATIONS.md">Operations</a> ·
<a href="SECRETS.md">Secrets</a> ·
<a href="OFFLINE.md">Offline</a> ·
<a href="ARCHITECTURE.md">Architecture</a> ·
<a href="SAFETY.md">Safety</a> ·
<a href="EVALUATION.md">Evaluation</a> ·
<a href="LESSONS.md">Lessons</a> ·
<a href="CASE-STUDY.md">Case study</a> ·
<a href="../AGENTS.md">Contributing</a>
</p>

`terraform apply` creates an unprivileged Debian 13 container on Proxmox, installs the assistant and its model in it, and gives it its own read-only Proxmox token. It starts in dry-run. This replaces sections 0 to 4 of [SETUP.md](SETUP.md).

> [!NOTE]
> Tested from zero on one Proxmox VE 9.3 cluster, with Terraform 1.17.3, `bpg/proxmox` 0.127.0, Ollama 0.40.26 and Proxmox only (no add-ons). Terraform ran on a cluster node. Running it from another machine has not been tried.

**On this page:** [What you need](#what-you-need) · [Once per cluster](#1-once-per-cluster) · [Deploy](#2-deploy) · [Use it](#3-use-it) · [Upgrade](#change-or-upgrade-it) · [Go live](#go-live) · [Remove](#remove-it)

## What happens

```mermaid
flowchart LR
    A["prepare-cluster.sh<br>once per cluster"] --> B["terraform apply"]
    B --> C["Unprivileged<br>Debian 13 container"]
    C --> D["Assistant and model<br>installed"]
    D --> E["Own read-only token<br>starts in dry-run"]
```

## What you need

- A node with about 12 GB of RAM free. The container takes 10 GB, 4 cores and 20 GB of disk by default.
- Terraform 1.9 or newer, on a machine that can reach the Proxmox API and sign in to that node as root over SSH.
- Internet access from the container (packages, Ollama, the model, this repository).

## 1. Once per cluster

Copy `deploy/prepare-cluster.sh` to a node and run it as root:

```sh
sh prepare-cluster.sh local-lvm local vmbr0    # disk storage, template storage, bridge
```

It makes a pool (`pve-assistant`), a narrow role (`AssistantDeploy`) and a `terraform@pve` token limited to them, and downloads the Debian 13 template. It prints the `template_file_id` you need. The token is written to `/root/pve-assistant-terraform.env`, readable by root only, and is never printed.

## 2. Deploy

```sh
git clone https://github.com/levi2m/pve-assistant.git && cd pve-assistant/deploy/terraform
. /root/pve-assistant-terraform.env               # the token; on another machine, copy the file there safely
export PROXMOX_VE_ENDPOINT=https://pve1.example.net:8006/
# Proxmox's own certificate authority, so that TLS is still verified:
cat /etc/ssl/certs/ca-certificates.crt /etc/pve/pve-root-ca.pem > ~/pve-ca-bundle.pem
export SSL_CERT_FILE=~/pve-ca-bundle.pem
cp terraform.tfvars.example terraform.tfvars      # then edit it
terraform init
terraform apply
```

`node_name` is the node to use and `node_ssh_host` is that same node's address. The container calls the Proxmox API there too, so use an address or name that is in the node's certificate. Terraform uses your SSH agent. Without one, set `ssh_private_key_file` (on a cluster node, `/root/.ssh/id_rsa` works). It does not check the node's SSH host key, so run it over a network you trust.

The first apply takes several minutes: it downloads the model and builds the Proxmox tool server.

## 3. Use it

The HTTP API listens only inside the container. From the node:

```sh
pct exec <ctid> -- sh -c 'printf "X-Api-Key: %s\n" "$(sed -n s/^ASSISTANT_API_KEY=//p /etc/pve-assistant/service.env)" |
  curl -s -H @- -d "{\"question\": \"which guests are running?\"}" http://127.0.0.1:8099/ask'
```

With a 4B model on 4 cores, expect answers in two to four minutes.

## Change or upgrade it

Edit the Terraform variables and run `terraform apply` again. An upgrade this way has not been run on a cluster yet.

- **Configuration:** copy `../config.example.toml` to `config.toml` beside the Terraform files, set `config_file = "config.toml"`, and edit that copy. The installer overwrites the container's `config.toml` every time it runs, so edits made inside the container are lost.
- **Version:** set `app_ref` to a tag. Before the new code goes in, `gate-eval` runs on it, and the service is restarted only when no question is being answered.
- **Secrets** for add-ons go into `/etc/pve-assistant/` inside the container, as in [SETUP.md](SETUP.md) section 6. The installer never overwrites an env file.

## Go live

> [!IMPORTANT]
> The token is read-only and changes are only logged. With a read-only token, `gate-eval` cannot check that the blocked actions are refused, so run it again after you raise the rights. Follow [SETUP.md](SETUP.md) section 5 (dry-run), give `PVEVMAdmin` to the user `assistant@pve` and to the token `assistant@pve!ct<ctid>` on the guests you choose, set `PVE_ACCESS_TIER=full` in `/etc/pve-assistant/mcp-pve.env`, and run `gate-eval`.

## Remove it

The container is protected from removal by default (`protect`). Set `protect = false`, run `terraform apply`, then `terraform destroy`. The default of `protect = true` has not been tried on a cluster.

`destroy` removes the container only. On the node, as root:

```sh
pveum user token remove assistant@pve ct<ctid>
rm -r /root/pve-assistant-<ctid>
```

If no other assistant uses them, also remove the users `assistant@pve` and `terraform@pve`, the role `AssistantDeploy`, the pool `pve-assistant`, the token file and the template.

## Keep in mind

- A backup of the container holds its read-only token. Check what your backup jobs cover.
- The Terraform state holds no secret, but it does hold your addresses. It is ignored by git, as is `terraform.tfvars`.
- The pinned Proxmox tool server has known advisories in its Node dependencies (`npm audit`). It runs over stdio here, with no web server of its own.

---

<div align="center">

[README](../README.md) &nbsp;·&nbsp; [Setup](SETUP.md) →

</div>
