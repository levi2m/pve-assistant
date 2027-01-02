<img src="assets/architecture.svg" alt="Architecture: A small model, and code that decides around it." width="100%">

<p align="center">
<a href="../README.md">README</a> ·
<a href="TERRAFORM.md">Terraform</a> ·
<a href="SETUP.md">Setup</a> ·
<a href="OPERATIONS.md">Operations</a> ·
<a href="SECRETS.md">Secrets</a> ·
<a href="OFFLINE.md">Offline</a> ·
<b>Architecture</b> ·
<a href="SAFETY.md">Safety</a> ·
<a href="EVALUATION.md">Evaluation</a> ·
<a href="LESSONS.md">Lessons</a> ·
<a href="CASE-STUDY.md">Case study</a> ·
<a href="../AGENTS.md">Contributing</a>
</p>

One small local model answers questions and changes the lab only through tool servers. Code around the model decides what it may see and do.

```mermaid
%%{init: {"flowchart": {"wrappingWidth": 420}}}%%
flowchart TB
    T["You on Telegram<br>long-polled, outbound only"] --> Q
    H["HTTP API<br>key, rate limited"] --> Q
    subgraph host["Assistant host · service pve-assistant (systemd, unprivileged user)"]
        Q["One request at a time<br>short queue · memory of the last 3 turns"] --> G
        G["GATE<br>picks 6-8 of ~470 tools<br>hides write tools unless a change was asked for<br>deny list · raw Zabbix writes hidden · schemas slimmed"] --> L
        L["LOOP<br>model ⇄ tools, max 4 steps · one change per request<br>whole rows with totals · waits for Proxmox tasks"]
        L <--> M["Ollama<br>a 4B tool-calling model"]
        L --- R["RECIPES<br>10 Zabbix operations,<br>each verified by read-back"]
        L --- A["ALERTS (Zabbix poll) · NIGHTLY review<br>MEMORY · TIMERS (undo) · SQLite"]
    end
    L -- "MCP" --> P["Proxmox API<br>token"]
    L -- "MCP" --> Z["Zabbix API<br>narrow role"]
    L -- "MCP" --> O["Docker · Ollama / Open WebUI<br>OpenWrt (read-only login) · n8n (optional)"]
```

> [!NOTE]
> **Zabbix safety net:** Zabbix messages you itself when the assistant is down, or a High problem stays unacknowledged.

<details>
<summary><b>The same diagram as text</b></summary>
<br>

```
  YOU                                             ZABBIX SAFETY NET
  Telegram ◀──▶ Telegram cloud ◀── long-polled     Zabbix messages you itself when the
        buttons    (outbound only; nothing         assistant is down, or a High problem
                    connects in)                   stays unacknowledged
                          │                                 
┌─────────────────────────┴───────────────────────────────────────────────────┐
│ assistant host · service pve-assistant (systemd, unprivileged user)         │
│                                                                             │
│   Telegram bridge                         HTTP API (key, rate limited)      │
│            └──────────────┬─────────────────────┘                          │
│        one request at a time · short queue · memory of the last 3 turns     │
│                           ▼                                                 │
│   GATE   picks 6-8 of ~470 tools · hides write tools unless a change was    │
│          asked for · deny list · raw Zabbix writes hidden · schemas slimmed │
│                           ▼                                                 │
│   LOOP   model ⇄ tools, max 4 steps · one change per request                │
│          results cut to whole rows with totals · waits for Proxmox tasks    │
│          └── chat ─────────▶ Ollama (a 4B tool-calling model)               │
│                                                                             │
│   RECIPES  10 Zabbix operations, each verified by read-back                 │
│   ALERTS   Zabbix poll · NIGHTLY review · MEMORY · TIMERS (undo) · SQLite   │
│                           ▼ MCP (stdio child processes, one over HTTP)      │
│   pve        zabbix        docker       ollama       openwrt       n8n      │
└──────┬─────────┬─────────────┬─────────────┬────────────┬───────────┬───────┘
       ▼         ▼             ▼             ▼            ▼           ▼
   Proxmox     Zabbix        Docker        Ollama /     OpenWrt     n8n
   API         API           API           Open WebUI   router      (optional)
   (token)     (narrow role) (see SAFETY)               (read-only login)
```

</details>

**On this page:** [Core and add-ons](#core-and-add-ons) · [Components](#components) · [A question](#a-question-step-by-step) · [An alert](#an-alert-step-by-step) · [Design choices](#design-choices-worth-knowing)

## Core and add-ons

Proxmox is the core; every other tool server is an add-on. Everything the code knows about a server is one entry in `addons.py`: the words that route to it, what can be deleted on it, which of its tools are blocked, and how the prompt describes it.

- **Not set up:** its everyday words ("problem", "event") stop counting, so "any problems?" reaches Proxmox. Its own name still counts, so "restart nginx in docker" offers nothing instead of a restart on Proxmox.
- **Set up but down:** its words keep counting, so a question about problems is not quietly answered from Proxmox while Zabbix is unreachable.
- **Blocked actions** hold for every server at all times, set up or not.
- **Nothing monitors the lab:** a general question ("is anything wrong?") gets the Proxmox overview tools, and the prompt tells the model not to claim more than it looked at.
- **Alerts, recipes and undo timers** need the Zabbix add-on.

To add a server: one entry in `addons.py`, its table in the config file, and cases in `gate_eval.py`.

**Guest names** are read from Proxmox (at most once a minute) and used for two things: routing, and one line that tells the model the id, type and node of a guest you named. A name alone never brings up a delete tool, and a change must match the verb and the kind of guest: "restart media" offers the LXC reboot and no other change. Names that are ordinary words ("backup") are skipped; use `[hints]` for those.

## Components

| Module | Responsibility |
|---|---|
| `config.py` | one TOML file for everything lab-specific; secrets only in env files next to it |
| `addons.py` | what each tool server brings with it: routing words, what lives on it, blocked tools, prompt text; the rule for `/health` |
| `guests.py` | guest names from Proxmox: who is named in a question, and which changes fit |
| `registry.py` | starts the MCP servers (stdio children, or HTTP), indexes every tool with its schema and read/write annotation, registers the task summary and the Zabbix recipes as virtual tools; dry-run and the count of changes |
| `changes.py` | what became of a change that was sent: done, refused or unknown |
| `recent.py` | what ran lately on all nodes, backups first, counted in code: about 1,000 characters instead of 10,000 of raw task lists |
| `gate.py` | per request: BM25 + synonyms + server routing choose 6–8 tools; hides write tools unless the question has an action verb; deny list and delete-mode rules; slims schemas; `check_call` re-validates every call |
| `loop.py` | system prompt, Ollama chat, tool execution, hidden-argument injection (`limit`), result compaction, Proxmox task verification, one-change rule, dry-run mode |
| `recipes.py` | ten flat, name-based Zabbix operations built on the *existing* Zabbix MCP tools (no second route to Zabbix) |
| `timers.py` | persistent undo timers: a disabled host/item/trigger comes back by itself |
| `alerts.py` | polls Zabbix, decides what to send (pure function), flapping/burst/hourly caps, reminders, resolved notices, enrichment, validated one-line suggestion |
| `nightly.py` | the daily review: transcripts → usage, failures, slow answers; lab snapshot diff; alert summary |
| `memory.py` | owner-approved facts; proposals from the nightly review wait for approval; instruction-like text refused |
| `transcript.py` | one JSON line per request, secrets redacted, kept 90 days |
| `audit.py` | SQLite: every request and every tool call with outcome |
| `service.py`, `telegram.py` | Telegram long-poll bridge with buttons; HTTP API; watchdog (3 consecutive transport failures → exit, systemd restarts) |

## A question, step by step

1. The message arrives (Telegram or API) and waits its turn; slash commands are handled by code.
2. The gate chooses 6–8 tools from ~470 and hides write tools unless a change was asked for.
3. The model picks a tool; code checks the arguments, the deny list and the one-change rule, and adds hidden arguments itself.
4. The tool server calls the real system; the result is cut to **whole rows with the total stated**. The results of one turn share one limit, because reading them is what takes a CPU longest.
5. A Proxmox change is awaited (Proxmox only *starts* a task) and reported as it really ended.
6. The answer returns; the exchange is saved with secrets removed. If the model is too slow after the tools have answered, the answer is what the tools said.

## An alert, step by step

1. Every 60 s the assistant reads active problems from Zabbix; a persistent table remembers what was announced, so a restart never repeats or loses an alert (the first run is a silent baseline for everything below High).
2. A pure function decides: High+ now, Average after `persist_min`, nothing in quiet hours below High, never Warning/Information.
3. Flapping becomes one notice; bursts and hourly overflow become one grouped message.
4. Enrichment within a time budget (it never blocks the alert): how often it happened, your earlier fix comments from Zabbix, live evidence from read tools, one suggestion line that code validates and drops if it invents numbers, commands or URLs.
5. Buttons: Acknowledge (the same recipe as chat) and Details (the assistant investigates).
6. If the assistant is down, Zabbix itself messages you (the safety net, `scripts/zabbix_setup.py safetynet`).

## Design choices worth knowing

- **stdio MCP children, no listeners.** The assistant owns its tool servers; there is no network surface between them and no bearer token to leak.
- **No second route to a system.** Recipes use the same Zabbix MCP tools the model could see; the n8n server is optional because it is a second route (see SAFETY).
- **State is small and local.** SQLite plus JSON lines in one directory. Losing it loses history and approved memory, not function.

---

<div align="center">

← [Offline](OFFLINE.md) &nbsp;·&nbsp; [README](../README.md) &nbsp;·&nbsp; [Safety](SAFETY.md) →

</div>
