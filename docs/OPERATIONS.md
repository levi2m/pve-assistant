# Operations

## Commands (Telegram, from the configured chat only)

`/status` queue, uptime, tool servers, open undo timers · `/clear` forget the last turns · `/remember <fact>` · `/memory` · `/approve N` `/reject N` `/forget N` · `/digest` last daily review · `/review` run it now · `/alerts` what is open and what was sent · `/fixes <text>` search past fixes in Zabbix · `/mute <hours>` Average-level alerts only · `/unmute` · `/help`.

"Add to your memory that …" is handled by code on every channel (it is really saved; instruction-like text is refused).

## HTTP API

`POST /ask {"question": "...", "session": "optional"}`, `GET /status` (both need header `X-Api-Key`), `GET /health` (no key; 503 when Proxmox or more than one enabled server is not connected, a tool server keeps failing, or Proxmox cannot be reached or rejects the token; the assistant looks once a minute – meant for Zabbix or another monitor). Rate limit 10 requests/min, 1000 characters per question. Bind it to the interface you need (`ASSISTANT_API_BIND`); without `ASSISTANT_API_KEY` the API is disabled.

## Files

| Path | Content |
|---|---|
| `/etc/pve-assistant/` | `config.toml` and the env files (secrets) |
| `/var/lib/pve-assistant/audit.db` | every request and tool call (redacted, 90 days, mode 0600), memory, alerts, undo timers |
| `…/log/YYYY-MM-DD.jsonl` | transcripts (redacted, 90 days, mode 0600) |
| `…/snapshots`, `…/digests` | nightly lab snapshots and review texts |
| `…/eval-*.json`, `eval-candidates.jsonl` | evaluation results; failures worth turning into cases |

## Deploying a change

1. Edit, run `python tests/run_all.py`, copy `src/pve_assistant` to `/opt/pve-assistant/app/`.
2. `python -m pve_assistant gate-eval` on the assistant host.
3. Restart **only when idle**: poll `/status` until `Queue: 0`, then `systemctl restart pve-assistant`.
4. The service exits on its own after 3 consecutive transport failures of a tool server and systemd restarts it after 15 s. If Proxmox was down when it started, it keeps running and tries again every minute (add-ons every 5 minutes); when the server answers, it restarts itself once to connect.

If you deployed with [Terraform](TERRAFORM.md), do not copy files: set `app_ref` to a tag or commit id of this repository and run `terraform apply`. The installer runs `gate-eval`, waits until the service is idle and restarts it.

## Slow answers

One turn of the model may take `[limits] model_timeout_s` (300 s). When it is slower, the answer starts with "The model was too slow to put this into words" and shows what the tools said. If you see that often, give Ollama more cores or a GPU, or lower `result_chars`, before you raise the limit.

In one test container with 8 GB and no GPU, Ollama grew to about 8 GB over a day and was killed for lack of memory; questions failed until it was back. If answers stop with "Connection refused", look at its memory first.

## Routine

- Read the **nightly digest**: "answers to review" are the places where the model was probably wrong; "lab changes" is a free inventory diff; "eval candidates" are tomorrow's test cases.
- After a Proxmox/Zabbix/MCP upgrade: `gate-eval` with `PVE_ACCESS_TIER=full` (deny list still complete?), then `answer-eval`.
- A new guest is known by name within a minute; `/status` shows how many are. Add to `[hints]` only Docker container names and guests whose name is an ordinary word.
- Open undo timers (`/status`) are things the assistant disabled and will re-enable; they survive restarts.

## Backups

The assistant keeps its state in one directory and can be rebuilt from this repository and your env files. Back that directory up with your normal tooling if you want to keep memory and history. The assistant is **not** allowed to touch backups or backup jobs – by design, see SAFETY.md – so schedule and verify backups yourself.
