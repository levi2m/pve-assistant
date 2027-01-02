<img src="assets/secrets.svg" alt="Secrets and rotation: Create the new one, test it, switch, then revoke." width="100%">

<p align="center">
<a href="../README.md">README</a> ·
<a href="TERRAFORM.md">Terraform</a> ·
<a href="SETUP.md">Setup</a> ·
<a href="OPERATIONS.md">Operations</a> ·
<b>Secrets</b> ·
<a href="OFFLINE.md">Offline</a> ·
<a href="ARCHITECTURE.md">Architecture</a> ·
<a href="SAFETY.md">Safety</a> ·
<a href="EVALUATION.md">Evaluation</a> ·
<a href="LESSONS.md">Lessons</a> ·
<a href="CASE-STUDY.md">Case study</a> ·
<a href="../AGENTS.md">Contributing</a>
</p>

**On this page:** [Where they live](#where-they-live) · [Rotation](#rotation-order-and-checks) · [If one leaked](#if-a-secret-leaked-into-the-repository)

## Where they live

| Secret | File | Used by |
|---|---|---|
| Proxmox API token | `mcp-pve.env` | the Proxmox MCP child process |
| Zabbix API token | `zabbix-mcp.toml` | the Zabbix MCP child process |
| Telegram bot token + your chat id | `telegram.env` | the bridge (and, once, `zabbix_setup.py safetynet`, which copies the token into a Zabbix media type) |
| HTTP API key | `service.env` | the API |
| Router password | `openwrt.env` | the OpenWrt MCP |
| n8n MCP token | `n8n-mcp.env` | optional |
| Terraform's Proxmox token | `/root/pve-assistant-terraform.env` on the node, root only | only the [Terraform deploy](TERRAFORM.md) |

> [!WARNING]
> The assistant's own files are mode 640 `root:assistant`. None are in the repository (`.gitignore` excludes `*.env` and `config.toml`; CI runs `scripts/scan_repo.py`). Never paste a token into a chat, a ticket or a command line (it lands in shell history and `ps`). If you did, rotate it.

## Rotation order and checks

For each secret: **create the new one, test it, switch, then revoke the old one** – never revoke first. After every switch restart the assistant when idle and ask one question that uses that system.

1. **HTTP API key** (lowest risk – try this one first): `openssl rand -hex 24` into `service.env`; update whatever calls the API.
2. **Proxmox**: `pveum user token add assistant@pve assistant2 --privsep 1`, copy the ACL of the old token, put the new id/secret in `mcp-pve.env`, check `ask "list nodes"`, then `pveum user token remove assistant@pve assistant`.
3. **Zabbix**: Users → API tokens → create a new token for the assistant user, update `zabbix-mcp.toml`, check, delete the old token. If you used an administrator token for `scripts/zabbix_setup.py`, delete that one too.
4. **Router**: set a new password on the rpcd login (`uci set rpcd.@login[N].password="$(uhttpd -m 'NEWPASS')"; uci commit rpcd; /etc/init.d/rpcd restart`), update `openwrt.env`.
5. **Telegram**: BotFather → `/revoke` → new token into `telegram.env`; if the safety net is in use, rerun `zabbix_setup.py safetynet --apply` so the Zabbix media type gets the new token.
6. **n8n MCP**: regenerate the token in n8n's MCP settings.

With the [Terraform deploy](TERRAFORM.md):

- The assistant's token is `assistant@pve!ct<ctid>`, so in step 2 the old token is `ct<ctid>`, not `assistant`.
- Terraform's token is used only during `terraform apply`, so you can revoke it first. On the node, run `pveum user token remove terraform@pve deploy` and `rm /root/pve-assistant-terraform.env`, then run `prepare-cluster.sh` again with the same arguments.

## If a secret leaked into the repository

Rotating it is mandatory and sufficient for the secret. Removing it from history is optional hygiene (`git filter-repo`), and does nothing for forks or caches. Run `python scripts/scan_repo.py --values <file with the literal values, outside the repo>` before every push.

---

<div align="center">

← [Operations](OPERATIONS.md) &nbsp;·&nbsp; [README](../README.md) &nbsp;·&nbsp; [Offline](OFFLINE.md) →

</div>
