<img src="assets/setup.svg" alt="Setup: Least privilege first, then dry-run, then live." width="100%">

<p align="center">
<a href="../README.md">README</a> ·
<a href="TERRAFORM.md">Terraform</a> ·
<b>Setup</b> ·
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

On Proxmox you can have Terraform do sections 0 to 4: see [TERRAFORM.md](TERRAFORM.md).

> [!IMPORTANT]
> Order matters: tokens and roles first (least privilege from the start), then the assistant, then dry-run, then live. Sections 1 to 5 need Proxmox and Ollama only; add-ons come after, one at a time.

| Step | What you do | Needed for |
|:---:|---|---|
| **0** | [Pick where it runs](#0-where-it-runs) | everyone |
| **1** | [Create the Proxmox token](#1-proxmox-token) | everyone |
| **2** | [Build the tool server](#2-build-the-tool-server) | everyone |
| **3** | [Configure](#3-configure) | everyone |
| **4** | [Install and first run](#4-install-and-first-run) | everyone |
| **5** | [Go live](#5-go-live) | everyone |
| **6** | [Switch on add-ons](#6-add-ons) | only the ones you run |

## 0. Where it runs

A small LXC container or VM next to Ollama is enough: Debian 12/13, Python ≥ 3.11, Node ≥ 20, ~1 GB RAM for the assistant (the unit caps it at 1200 MB). Ollama needs 4–8 GB depending on the model and context. Give the assistant host its own unprivileged user (`assistant` below).

```
useradd --system --home /var/lib/pve-assistant --shell /usr/sbin/nologin assistant
install -d -o assistant -g assistant -m 750 /var/lib/pve-assistant
install -d -o root -g assistant -m 750 /etc/pve-assistant
```

## 1. Proxmox token

The assistant only needs what you want it to be able to do. Create a dedicated user and token; do not reuse root's.

```
pveum user add assistant@pve
pveum user token add assistant@pve assistant --privsep 1      # the secret is shown once: put it in mcp-pve.env
pveum aclmod / --users assistant@pve --roles PVEAuditor                       # read-only start: the user ...
pveum aclmod / --tokens 'assistant@pve!assistant' --roles PVEAuditor          # ... and the token. Both are needed.
# when you want changes (start/stop/reboot) add PVEVMAdmin the same way, for the user AND the token, on the paths you choose, not on /
```

> [!WARNING]
> With `--privsep 1` a token can never do more than its user, so a role given to the token alone gives nothing: Proxmox then answers with empty lists, not with an error, and the assistant sees no guests and no storage.

`PVEAuditor` does not show backup **files**: Proxmox answers with an empty list. The assistant then says that it sees none and that a permission may be missing, and it looks at the backup **tasks**, which a read-only token can see.

The deny list in code (see SAFETY.md) is a second wall; the Proxmox role is the first. Prefer `PVEAuditor` plus `PVEVMAdmin` on specific guests/pools over `PVEAdmin` on `/`.

## 2. Build the tool server

```
sh scripts/build_mcp_servers.sh /opt/pve-assistant
```

This clones `mcp-pve` at the pinned tag, **refuses if the full commit id differs from the pin**, builds it without install scripts, and creates the venv. With `--with-zabbix` in front of the path it does the same for `zabbix-mcp-server`. Review upstream diffs before you move a pin: these programs hold your Proxmox token and your Zabbix token.

## 3. Configure

```
cp deploy/config.example.toml /etc/pve-assistant/config.toml        # edit: timezone, [lab], [hints]; only Proxmox is enabled
for f in mcp-pve service; do cp deploy/$f.env.example /etc/pve-assistant/$f.env; done
chown root:assistant /etc/pve-assistant/*; chmod 640 /etc/pve-assistant/*     # edit the values first
```

What decides answer quality most is `[lab] description`: the names of your nodes, in a sentence. Guest names are read from Proxmox, so "is web01 running?" works without listing web01 anywhere. `[hints]` is for the rest: node nicknames, Docker container names, and a guest whose name is an ordinary word.

## 4. Install and first run

```
python3 -m venv /opt/pve-assistant/venv && /opt/pve-assistant/venv/bin/pip install mcp==2.3.0
install -d /opt/pve-assistant/app && cp -r src/pve_assistant /opt/pve-assistant/app/
cp deploy/pve-assistant.service /etc/systemd/system/
# 1) check the gate without a model (it exits with an error if a blocked action is not blocked), 2) look at a real answer, 3) only then start the service
runuser -u assistant -- env PYTHONPATH=/opt/pve-assistant/app ASSISTANT_CONFIG=/etc/pve-assistant/config.toml \
    /opt/pve-assistant/venv/bin/python -m pve_assistant gate-eval
runuser -u assistant -- env PYTHONPATH=/opt/pve-assistant/app ASSISTANT_CONFIG=/etc/pve-assistant/config.toml \
    ASSISTANT_DRYRUN=1 /opt/pve-assistant/venv/bin/python -m pve_assistant ask "which guests are running?"
mkdir -p /etc/systemd/system/pve-assistant.service.d
printf '[Service]\nEnvironment=ASSISTANT_DRYRUN=1\n' > /etc/systemd/system/pve-assistant.service.d/dryrun.conf    # changes are logged, not executed: questions, alert buttons and undo timers
systemctl daemon-reload && systemctl enable --now pve-assistant
```

Pull the model once: `ollama pull qwen3.5:4b`. The first answer is slow while the model loads; the service warms it up at start.

## 5. Go live

Run `answer-eval` (EVALUATION.md) with dry-run on, read every failing answer, then remove the drop-in and restart **when the queue is empty** (`/status` shows `Queue: 0`):

```
rm /etc/systemd/system/pve-assistant.service.d/dryrun.conf && systemctl daemon-reload && systemctl restart pve-assistant
```

> [!TIP]
> Test the first write on something disposable (a throwaway container), not on a service you care about.

## 6. Add-ons

Each add-on is a table in `config.toml` with `enabled = false`. Set up its credentials, switch it on, run `gate-eval`, restart when idle. Every new file in `/etc/pve-assistant/` needs the same owner and mode as in section 3.

### Zabbix (alerts, Zabbix operations, undo timers)

1. In the Zabbix UI create a user group `Assistant` with **read** access to all host groups and **read-write** only to the host groups you want it to change (it cannot create groups).
2. Create the narrow API role: `python scripts/zabbix_setup.py role --role-name "Assistant API"` (dry run), then `--apply`. The role allows every `*.get`, plus exactly: `event.acknowledge`, `host.update`, `item.update`, `trigger.update`, `usermacro.create`, `usermacro.update`, `hostgroup.massadd`, `hostgroup.massremove`. Zabbix itself then refuses deletes and creates, even if the assistant is manipulated.
3. Create the user `assistant` with that role and group, and generate an **API token** for it (Users → API tokens). It goes into `zabbix-mcp.toml` (see `deploy/zabbix-mcp.toml.example`), mode 600.
4. Optional: `python scripts/zabbix_setup.py health --host <assistant host in Zabbix> --health-url http://<assistant>:8099/health` adds an HTTP item and a High trigger so Zabbix notices when the assistant is down. `safetynet` wires Zabbix → Telegram for that case.
5. Build and enable it: `sh scripts/build_mcp_servers.sh --with-zabbix /opt/pve-assistant`, `cp deploy/zabbix-mcp.toml.example /etc/pve-assistant/zabbix-mcp.toml`, then `enabled = true` under `[servers.zabbix]`.

Environment for these scripts: `ZABBIX_URL`, `ZABBIX_TOKEN` (an administrator's token; use it once, then revoke it).

### Telegram (chat from your phone; alerts need it together with Zabbix)

Create a bot with @BotFather, send it one message, read your numeric chat id from `https://api.telegram.org/bot<token>/getUpdates`. The bridge answers **only that chat id**. Put both values in `/etc/pve-assistant/telegram.env` (see `deploy/telegram.env.example`).

### Docker, OpenWrt, Ollama, n8n

- **Docker:** enable the API on a host you trust. It is unauthenticated unless you front it, see SAFETY.
- **OpenWrt:** `scripts/openwrt_readonly_login.sh` on the router creates a read-only login; copy `deploy/openwrt.env.example` to `/etc/pve-assistant/openwrt.env`.
- **Ollama:** lets you ask about installed and loaded models. The assistant itself does not need it to use the model.
- **n8n:** read the warning in SAFETY.md first.

---

<div align="center">

← [Terraform](TERRAFORM.md) &nbsp;·&nbsp; [README](../README.md) &nbsp;·&nbsp; [Operations](OPERATIONS.md) →

</div>
