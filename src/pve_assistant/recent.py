"""What ran lately on Proxmox, read and counted by code: one short text instead of hundreds of raw task rows per node.

A 4B model on a CPU needs minutes to read raw task lists, and it guesses node names and content types to get at the backups. This is a read
tool like any other, built on the Proxmox server's own task list, so it needs no more rights than that."""
import asyncio
import contextlib
import datetime
import re
import time

from .config import TZ
from .jsonutil import _find_json

TOOL = "pve_recent_tasks_and_backups"
NEEDS = ("pve_list_nodes", "pve_list_tasks")
LOG = "pve_get_task_log"       # a move is listed under the node it left; only its log names the node it went to
FETCH = 500                    # newest tasks read per node
MOVES_READ = 12                # newest moves whose log is read for the node they went to
SHOW = 4                       # single runs shown per kind of task
BACKUP_DAYS = 7
SCHEMA = {"type": "object", "properties": {"days": {"type": "integer", "description": "how many days back: 1 is the last 24 hours (default), 7 a week"}}, "required": []}
DESCRIPTION = "What ran on all nodes lately, with times and results: the last backup of each node, failed tasks, and every other kind of task."
KINDS = {"vzdump": "backup", "aptupdate": "package list update", "vzmigrate": "container moved", "qmigrate": "VM moved", "vzstart": "container started", "qmstart": "VM started",
         "vzshutdown": "container shut down", "qmshutdown": "VM shut down", "vzstop": "container hard stop", "qmstop": "VM hard stop", "vzreboot": "container rebooted", "qmreboot": "VM rebooted",
         "vncproxy": "console opened", "vncshell": "console opened", "termproxy": "console opened", "spiceproxy": "console opened", "startall": "guests started with the node", "stopall": "guests stopped with the node",
         "hamigrate": "move requested through HA"}
MOVES = ("vzmigrate", "qmigrate", "hamigrate")
_TARGET = re.compile(r"migration (?:of|for) (?:CT|VM) \d+ to node '?([\w.-]+)")


def _rows(text):
    _, data = _find_json(text)
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


def _at(ts):
    return datetime.datetime.fromtimestamp(ts, TZ).strftime("%b %d %H:%M")


def _result(t):
    status = str(t.get("status") or "")
    return "still running" if not t.get("endtime") and not status else "OK" if status == "OK" else re.sub(r"[\[\]{}\s]+", " ", status).strip()[:80] or "no result given"


def _failed(t):
    return _result(t) not in ("OK", "still running") and not _result(t).startswith("WARNINGS")


def _where(t):
    guest = f"guest {t['id']}" if t.get("id") else ""
    if t.get("type") in MOVES:         # both nodes in one place, or the model fills in the missing one
        return f"{guest} from {t['node']} to {t.get('target') or 'a node I could not read: say that you do not know which'}"
    return f"on {t['node']}" + (f", {guest}" if guest else "")


def _line(t):
    end = f" to {_at(t['endtime'])[-5:]}" if t.get("endtime") else ""
    return f"{_at(t['starttime'])}{end} {_where(t)}: {_result(t)}"


def summary(tasks, nodes, days, now, notes=()):
    """`tasks` of all nodes -> the text the model reads. Every number in it is counted here."""
    tasks = sorted((t for t in tasks if t.get("starttime")), key=lambda t: -t["starttime"])
    since = now - days * 86400
    window = [t for t in tasks if t["starttime"] >= since]
    out = [f"LAST {days * 24} HOURS, since {_at(since)} (now {_at(now)}), nodes {', '.join(nodes)}: {len(window)} tasks."]
    out += notes
    bad = [t for t in window if _failed(t)]
    out.append(f"FAILED: {len(bad)}" if bad else "FAILED: none")
    out += [f"- {KINDS.get(t.get('type'), t.get('type'))} {_line(t)}" + (f" (node {t['node']}, upid {t['upid']})" if t.get("upid") else "") for t in bad[:5]] + ([f"- and {len(bad) - 5} earlier"] if len(bad) > 5 else [])
    backups = [t for t in tasks if t.get("type") == "vzdump"]
    out.append("LAST BACKUP RUN OF EACH NODE:")
    for n in nodes:
        mine = [t for t in backups if t["node"] == n]
        out.append(f"- {_line(mine[0])}" if mine else f"- {n}: none in its task list")
    lately = [t for t in backups if t["starttime"] >= now - BACKUP_DAYS * 86400]
    wrong = [t for t in lately if _failed(t)]
    out.append(f"BACKUP RUNS IN THE LAST {BACKUP_DAYS} DAYS: {len(lately)}, failed: {len(wrong)}" + ("".join("; " + _line(t) for t in wrong[:5])))
    kinds = {}
    for t in window:
        kinds.setdefault(KINDS.get(t.get("type"), str(t.get("type"))), []).append(t)
    if window:
        out.append("ALL TASKS BY KIND:")
    for kind, ts in sorted(kinds.items(), key=lambda kv: -kv[1][0]["starttime"])[:15]:
        runs = "; ".join(f"{_at(t['starttime'])} {_where(t)}" + (" FAILED" if _failed(t) else "") for t in ts[:SHOW])
        out.append(f"- {kind}: {len(ts)}, failed {sum(map(_failed, ts))}: {runs}" + (f" and {len(ts) - SHOW} earlier" if len(ts) > SHOW else ""))
    return "\n".join(out)


async def recent(reg, args):
    days = max(1, min(int(args.get("days") or 1), 31))
    is_err, text = await reg.call_raw("pve_list_nodes", {})
    rows = _rows(text)
    if is_err or not rows:
        return True, f"I could not read the list of nodes: {text[:200]}"
    nodes = sorted(str(r.get("node")) for r in rows if r.get("node"))

    async def one(node, **only):
        try:
            return await reg.call_raw("pve_list_tasks", {"node": node, **only})
        except Exception as e:  # noqa: BLE001  one node that does not answer must not hide the others
            return True, f"{type(e).__name__}: {e}"

    # the backups are asked for on their own: on a busy node they can be older than the newest FETCH tasks
    asks = [(n, only) for n in nodes for only in ({"limit": FETCH}, {"limit": 50, "typefilter": "vzdump"})]
    got = await asyncio.gather(*(one(n, **only) for n, only in asks))
    tasks, notes, now = {}, [], time.time()
    for (node, only), (bad, text) in zip(asks, got):
        found = _rows(text)
        if bad:
            note = f"NOT READ: {node} ({' '.join(text.split())[:100]}). Say that its tasks are missing here."
            notes += [note] if not any(n.startswith(f"NOT READ: {node} ") for n in notes) else []
        elif "typefilter" not in only and len(found) >= FETCH and min(t.get("starttime", 0) for t in found) > now - days * 86400:
            notes.append(f"{node} had more tasks than I read: its counts are too low.")
        for t in found:
            t = {**t, "node": str(t.get("node") or node)}
            tasks[t.get("upid") or (t["node"], t.get("starttime"), t.get("type"), t.get("id"))] = t
    if not tasks and not notes:
        return False, ("NO TASKS SEEN on " + ", ".join(nodes) + ". This does not prove that nothing ran: Proxmox also shows none when the token may not see them. Say so.")
    moves = sorted((t for t in tasks.values() if t.get("type") in MOVES and t.get("upid") and t.get("starttime", 0) >= now - days * 86400), key=lambda t: -t["starttime"])[:MOVES_READ]

    async def target(t):
        with contextlib.suppress(Exception):       # without the log the summary says that the node is not known
            bad, text = await reg.call_raw(LOG, {"node": t["node"], "upid": t["upid"]})
            if not bad and (m := _TARGET.search(text)) and m.group(1) in nodes:
                t["target"] = m.group(1)
    if LOG in reg.tools:
        await asyncio.gather(*map(target, moves))
    return False, summary(tasks.values(), nodes, days, now, notes)
