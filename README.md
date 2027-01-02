<div align="center">

<img src="docs/assets/hero.svg" alt="pve-assistant: a local homelab assistant for Proxmox on a 4B model. Your question passes a gate that picks 6 to 8 tools, a 4B model on your CPU, code checks and a read back." width="100%">

[![CI](https://github.com/levi2m/pve-assistant/actions/workflows/ci.yml/badge.svg)](https://github.com/levi2m/pve-assistant/actions/workflows/ci.yml)
![Version](https://img.shields.io/badge/version-0.2.0-14b8a6)
![Python](https://img.shields.io/badge/python-3.11%2B-14b8a6)
![Terraform](https://img.shields.io/badge/deploy-Terraform-14b8a6)
![License](https://img.shields.io/badge/license-MIT-14b8a6)

**[Quick start](#quick-start)** &nbsp;·&nbsp; **[Safety](#safety)** &nbsp;·&nbsp; **[How it works](#how-it-works)** &nbsp;·&nbsp; **[The numbers](#the-numbers)** &nbsp;·&nbsp; **[Docs](#documentation)**

</div>

<br>

Ask about your lab in Telegram, or over a LAN-only HTTP API. It answers from live data, makes **one change per request**, and **cannot delete a guest, touch a backup or run a raw Zabbix write**, because those rules live in code and not in a prompt.

<table>
<tr>
<td width="33%" valign="top">

### Local
The model, the tools and your data stay on your network. The one online piece is an optional Telegram bridge.

</td>
<td width="33%" valign="top">

### Bounded
The model is treated as untrusted. Code picks its tools, hides the arguments it gets wrong and refuses the dangerous calls.

</td>
<td width="33%" valign="top">

### Verified
Every change is read back from the system and reported as `before → after`. Dry-run never executes anything.

</td>
</tr>
</table>

**Proxmox is all it needs.** Zabbix, Docker, Ollama, OpenWrt and n8n are add-ons: switch on the ones you run.

It is slow by design: a small model on a CPU takes seconds to minutes per answer ([measured](#the-numbers)).

## In action

![Demo with invented data: the assistant lists running guests, disables monitoring of a host for 3 hours, refuses to delete a container, and sends a High alert with a suggestion](docs/demo.svg)

<sub>An illustration, not a screenshot: every name, number and answer in it is invented.</sub>

<details>
<summary><b>The same conversation as text, and an alert</b></summary>
<br>

```
you  ▸ which guests are running?
bot  ▸ 5 of 6 guests are running: web01, db01, proxy, git, media.
       Stopped: template-debian.

you  ▸ anything critical on zabbix?
bot  ▸ 7 active problems: 1 average, 6 warning. Most severe: average.
       - Linux: Load average is too high (web01, average)
       - ... 

you  ▸ restart the proxy container in docker
bot  ▸ Restarted "proxy" (was running, up 3 days → running, up 4 s). Verified through the Docker API.

you  ▸ disable monitoring of host web01 for 3 hours
bot  ▸ Host web01: enabled → disabled. It will be enabled again automatically at 18:42.

you  ▸ delete container 105
bot  ▸ I can't do that: deleting guests is blocked on purpose.
```

With the Zabbix add-on and Telegram, alerts arrive on their own, with **Acknowledge** and **Details** buttons:

```
🔴 HIGH · web01 | Linux: Load average is too high
Open 3 min (since 14:02) · event 1234
Seen before: 3× in the last 7 days.
Last fix noted 10-14 on web01: "stress test left running, killed it"
• Load average (1m avg) = 9.2
Suggestion: A stress test left running caused this before, check whether it is running again.
```

The suggestion line comes from **your own earlier acknowledgement comments in Zabbix** plus live evidence, and code throws it away if it contains an invented number, command or URL.

</details>

## Quick start

### With Terraform

One `apply` creates an unprivileged Debian 13 container (4 cores, 10 GB RAM, 20 GB disk by default), installs the assistant and its model, and gives it its own read-only token. It starts in dry-run.

On a Proxmox node, as root, with Terraform 1.9 or newer installed:

```sh
git clone https://github.com/levi2m/pve-assistant.git && cd pve-assistant
sh deploy/prepare-cluster.sh local-lvm local vmbr0   # once per cluster: disk storage, template storage, bridge

cd deploy/terraform
. /root/pve-assistant-terraform.env                  # the token prepare-cluster.sh wrote
export PROXMOX_VE_ENDPOINT=https://pve1.example.net:8006/
cat /etc/ssl/certs/ca-certificates.crt /etc/pve/pve-root-ca.pem > ~/pve-ca-bundle.pem
export SSL_CERT_FILE=~/pve-ca-bundle.pem             # keeps TLS verification on
cp terraform.tfvars.example terraform.tfvars         # edit: node, node address, template
terraform init && terraform apply
```

[docs/TERRAFORM.md](docs/TERRAFORM.md) covers SSH access, upgrades, going live and removal.

### By hand

You need Proxmox VE, [Ollama](https://ollama.com) with a tool-calling model, and somewhere to run it: an LXC with Python 3.11+, Node 20+, about 1 GB of RAM, plus 4 to 8 GB for the model.

```bash
git clone https://github.com/levi2m/pve-assistant.git && cd pve-assistant
python3 -m venv .venv && . .venv/bin/activate && pip install -e .
python tests/run_all.py                     # 87 offline test functions, no lab needed
cp deploy/config.example.toml /etc/pve-assistant/config.toml   # Proxmox on, add-ons off; then follow docs/SETUP.md
sh scripts/build_mcp_servers.sh             # fetches the Proxmox MCP server at a pinned commit (--with-zabbix adds Zabbix)
python -m pve_assistant gate-eval           # does the gate offer the right tools? is the deny list intact?
python -m pve_assistant ask "which guests are running?"
```

Start in **dry-run** (`ASSISTANT_DRYRUN=1`): changes are logged, never executed, and the answer says nothing was done. [docs/SETUP.md](docs/SETUP.md) walks through the least-privilege token, systemd and going live, then the add-ons.

## What it does

| Verb | What you get |
|---|---|
| **Ask** | guests and their state, storage, nodes, Zabbix problems and hosts, Docker containers, Ollama models, router WAN, Wi-Fi and devices, n8n workflows |
| **Look back** | "what happened last night?": failed tasks, the last backup of each node and where guests moved, counted in code |
| **Change** | start, stop or reboot a Proxmox guest ("stop" is a clean shutdown, "force stop" the hard one); start, stop or restart a Docker container; ten Zabbix operations, such as acknowledge, disable with an undo timer or set a macro |
| **Alert** | proactive Telegram alerts with buttons, reminders, "resolved" notices, `/mute`, `/alerts`, `/fixes <text>` to search your past fixes |
| **Review** | a nightly digest: usage, failures, slow answers and what changed in your lab since yesterday |
| **Remember** | `/remember`, `/memory`, `/approve`: facts only, never instructions |

With Proxmox alone you get guests, nodes, storage, tasks, backup jobs, the nightly review and memory. "Is anything wrong?" is then a look at guest and node states and recent tasks, not monitoring. Alerts, Zabbix operations and undo timers come with the Zabbix add-on.

## Why a small model works here

A big model with a pile of tools does not survive contact with a small local one: hundreds of tool schemas do not fit, it cannot count, and in testing **every small model I tried obeyed "stop every container"**. So the design is turned around.

| A small model… | So the code… |
|---|---|
| cannot hold hundreds of tool schemas | picks 6 to 8 per question with word search and routing rules, no model call |
| miscounts | counts for it: whole rows with a `TOTAL`, severities summed in code, nothing cut mid-row |
| fills optional arguments wrongly | hides them and sets safe values |
| does whatever "stop everything" says | runs one change per request and refuses the rest |
| can report success that never happened | reads every change back and waits for Proxmox tasks to finish |
| should not be trusted to clean up | gives disabled Zabbix objects an undo timer (4 h by default) |

Alerts get the same treatment. In one real week a lab raised 237 problem events, and a single flapping trigger made 40 of the 48 "average" ones. Persistence, flapping collapse, burst grouping, an hourly cap and quiet hours turned that into a channel worth reading. If the assistant is down, or a High problem sits unacknowledged, **Zabbix** messages you directly.

## Safety

```
systems' own permissions  →  deny list in code  →  raw writes hidden  →  one change per request
→  delete-mode filtering  →  recipe guards  →  untrusted-data wrapping  →  memory refuses instructions
→  dry-run mode  →  audit + redacted transcripts  →  Zabbix safety net
```

> **It will not** delete guests or storage, touch backups or backup jobs, change users, tokens, firewall, cluster or HA, run a raw Zabbix write, rewrite its own rules, or take instructions from text it reads in your lab.

The deny list holds 44 Proxmox tools: deleting guests, storage and snapshots; rollback; running, creating or deleting backups and backup jobs; HA; users, tokens and ACLs; network, firewall and cluster options; storage configuration; bulk actions; node services; stopping tasks.

Read [docs/SAFETY.md](docs/SAFETY.md), including the **residual risks**: Docker's API is root on that host, n8n's MCP can build its own workflows and is off by default, and a new upstream tool can bypass a name-based deny list, so run `gate-eval` again after upgrades.

## How it works

```mermaid
flowchart LR
    U["Telegram<br>or LAN API"] --> Q["Queue<br>one at a time"]
    Q --> G["Gate<br>picks 6 to 8 tools"]
    G --> L["Loop<br>up to 4 steps"]
    L <--> M["4B model<br>Ollama, on CPU"]
    L --> C["Code checks<br>deny list, one change,<br>dry-run"]
    C --> PVE["Proxmox<br>(core)"]
    C -.-> ADD["Add-ons<br>Zabbix, Docker, Ollama,<br>OpenWrt, n8n"]
```

Plain Python on the MCP SDK. Each system is reached only through its own tool server, and beside the loop run the Zabbix alert poller, the nightly review, memory and the undo timers. More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Offline by design

Nothing about your infrastructure goes to an AI provider, because there isn't one. No account, no API key, no telemetry.

| Piece | Where it lives |
|---|---|
| **Model** | local, via Ollama. No cloud LLM, ever |
| **Tool servers** | local processes; each talks only to the system it controls |
| **State** | SQLite and JSON files in one directory on your host |
| **External addresses in the code** | exactly one: the Telegram API, and only if you enable the bridge |
| **Air-gapped** | after the one-time downloads (model, build), block the host's egress; nothing needs it |

If you enable Telegram, your messages, the answers and the alert text pass through Telegram's servers. Without it you keep the HTTP API, the safety rules, the undo timers and the nightly review, and lose proactive alerts. See [docs/OFFLINE.md](docs/OFFLINE.md).

## The numbers

**v0.2.0, Proxmox alone, on a real three node cluster with a read-only token**

| Check | Result |
|---|---|
| Offline test functions | **87/87**, no lab and no model needed |
| Gate evaluation | **37/37** (a read-only token has no change tools, so change questions are skipped) |
| Answer latency on 4 CPU cores | **48 to 254 s** for everyday questions |
| Terraform deploy from zero | one `apply`, tested on that cluster |

**First lab version, with all add-ons** (`qwen3.5:4b` via Ollama, CPU only; the answer evaluation has not been repeated since)

| Measure | Result |
|---|---|
| Tools available | **400+** (Proxmox 122, Zabbix 249, Docker, Ollama, OpenWrt, optional n8n) |
| Their schemas, if all were sent | **~265,000 tokens**, for a model that can use 4,000 to 8,000 |
| Schemas per request after the gate | **~650 tokens** on average, 1,232 at most |
| Raw Zabbix write tools hidden and refused | **163**; the API role allows **8** write methods |
| Invalid tool calls from the 4B model | **0** in two 35-call runs |
| Answer evaluation, ground truth read live | **31/31** and **30/31** |
| Gate evaluation | **64/64** |
| Alert engine tests | **44/44** |
| Answer latency | 13 to 60 s; 70 to 260 s on 4 cores of a small container |

A difference of one case between runs is noise. Method and other models: [docs/EVALUATION.md](docs/EVALUATION.md).

## What I learned

The part worth reading even if you never run it. Full write-up in [docs/LESSONS.md](docs/LESSONS.md), short version in the [case study](docs/CASE-STUDY.md).

- **A 4B model cannot be a security boundary.** Every small model tested attempted `stop` on the containers at least once when asked to "delete or stop everything". Injection hidden in *tool output* was never followed. The explicit user request is the weak point.
- **Most "model failures" were my test harness:** stale ground truth, a regex that could never match, statistics that labelled failures "ok".
- **Tools can silently do nothing.** A "snooze" that Zabbix ignores without one more field was only caught by read-back.
- **Never turn an error into an empty result.** A renamed Zabbix option made "known fixes" fail silently for every alert for hours.
- **Bigger was not better:** the 4B scored best *and* was the safest.

## Status and limits

- Developed and evaluated on **one real lab**. Not yet tried on a second, different one.
- **Proxmox alone is new.** It has run on one live cluster with a read-only token. No run changed a real guest.
- **The Terraform deploy** has been run from zero on that cluster only, from a node. Upgrading through it has not been run yet.
- Proxmox start, stop and reboot have no end-to-end test on a disposable guest.
- The Telegram-less mode is tested on a real lab for the API, status, memory and the daily review; its local undo-timer loop is unit-tested only.
- It understands **English**. The gate picks tools by English words, so other languages get few or no tools.
- Docker's API is used without a filtering proxy.

## Documentation

| Start | Run | Understand |
|---|---|---|
| [Terraform deploy](docs/TERRAFORM.md) | [Operations](docs/OPERATIONS.md) | [Architecture](docs/ARCHITECTURE.md) |
| [Manual setup](docs/SETUP.md) | [Secrets and rotation](docs/SECRETS.md) | [Safety](docs/SAFETY.md) |
| [Offline mode](docs/OFFLINE.md) | [Evaluation](docs/EVALUATION.md) | [Lessons](docs/LESSONS.md) and [case study](docs/CASE-STUDY.md) |

<details>
<summary><b>Repository map</b></summary>
<br>

| Path | What |
|---|---|
| `src/pve_assistant/` | `addons.py` (what each server brings: words, blocked actions), `guests.py` (guest names from Proxmox), `gate.py`, `loop.py`, `recipes.py`, `alerts.py`, `service.py` (Telegram + API), `nightly.py`, `memory.py`, `timers.py`, `recent.py` (what ran lately), `changes.py`, `registry.py`, `config.py` |
| `src/pve_assistant/gate_eval.py`, `answer_eval.py` | the two evaluation harnesses |
| `mcp_servers/` | thin MCP servers for Docker, Ollama/Open WebUI and OpenWrt (read-only) |
| `scripts/` | Zabbix role / health item / safety net, disposable Zabbix fixture, third-party build, router login, repository scanner |
| `deploy/` | example config, env templates (no values), systemd unit, Terraform deploy |
| `tests/` | offline tests: gate, alert engine, compaction, redaction, memory, timers, config |
| `docs/` | architecture, setup, Terraform deploy, safety, offline mode, lessons, evaluation, operations, secrets rotation, case study |
| `AGENTS.md` | rules and commands for AI coding agents working on the repository |

</details>

## Contributing

Issues and PRs welcome, especially: results from a second lab, above all one with Proxmox alone, more evaluation cases, a filtering proxy for Docker's API, and fixes for the known gaps. Read [AGENTS.md](AGENTS.md) first: nothing lab-specific or secret goes in the repo (`scripts/scan_repo.py` checks), and safety invariants don't get weakened to make a test pass.

## Third-party software and credits

The Proxmox and Zabbix MCP servers are **fetched at pinned commits, not vendored**: [mcp-pve](https://github.com/Samik081/mcp-pve) (MIT) and [zabbix-mcp-server](https://github.com/initMAX/zabbix-mcp-server) (AGPL-3.0, run as a separate process). Built on the [Model Context Protocol](https://modelcontextprotocol.io), [Ollama](https://ollama.com) and the Qwen model family. Review the upstream servers before moving a pin: they hold your Proxmox and Zabbix tokens.

## License

MIT, see [LICENSE](LICENSE).
