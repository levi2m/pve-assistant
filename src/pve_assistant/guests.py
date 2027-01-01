"""Guest names, read from Proxmox, so that "is jellyfin running?" works without listing every guest in the config file.

A name only helps to route a question and tells the model the guest's id, type and node. It never allows anything: the gate, the deny
list and the one-change rule stay as they are."""
import asyncio
import re
import time

from .jsonutil import _find_json

SOURCE = "pve_list_cluster_resources"
MAX_AGE = 60                    # ids can be reused, so the model only gets an id that was read this recently (seconds)
TIMEOUT = 10
KIND = {"lxc": "LXC container", "qemu": "QEMU VM"}
WORDS = {"lxc": ["lxc", "container"], "qemu": ["qemu", "vm"]}      # words that the Proxmox tool names use for each kind
# What each verb may do to a guest that is only known by its name. Any other verb ("disable monitoring of web01") offers no change at all.
VERBS = {"start": "start", "restart": "reboot", "reboot": "reboot", "stop": "stop shutdown", "shut": "shutdown stop", "shutdown": "shutdown stop",
         "power": "start shutdown stop", "kill": "stop", "suspend": "suspend", "resume": "resume", "clone": "clone", "migrate": "migrate", "move": "migrate",
         "create": "create", "add": "create update", "update": "update", "change": "update", "set": "update", "rename": "update"}
_NAME = re.compile(r"[a-z0-9][a-z0-9.-]{1,62}", re.I)               # what Proxmox accepts as a guest name, two characters or more


def parse(rows):
    """Cluster resources -> {lower-case name: [guest, ...]}. Two guests can share a name."""
    out = {}
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and r.get("type") in KIND and _NAME.fullmatch(str(r.get("name", ""))):
            out.setdefault(r["name"].lower(), []).append({"name": r["name"], "vmid": r.get("vmid"), "type": r["type"], "node": r.get("node")})
    return out


def named(text, guests):
    """The guests whose whole name appears in the text: "web" is not found in "web-01" or "webhook"."""
    low = text.lower()
    return [g for name, gs in guests.items() if re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w-]|\.\w)", low) for g in gs]


def write_fits(tool_name, text, found):
    """May this Proxmox write be offered for a question that names these guests? The verb and the kind of guest must both match."""
    words = set(tool_name.split("_"))
    wanted = {t for v in re.findall(r"[a-z]+", text.lower()) for t in VERBS.get(v, "").split()}
    return bool(words & wanted) and bool(words & {g["type"] for g in found})


def facts(found):
    """One line for the prompt about the guests the question names."""
    if not found:
        return ""
    line = "Guests named in this question: " + "; ".join(f"{g['name']} is {KIND[g['type']]} {g['vmid']} on node {g['node']}" for g in found[:6]) + "."
    names = [g["name"].lower() for g in found]
    if len(set(names)) < len(names):
        line += " Several guests share a name: ask which one before you change anything."
    return line


class Directory:
    def __init__(self, reg):
        self.reg, self.guests, self.read_at = reg, {}, 0.0

    def fresh(self):
        return time.time() - self.read_at < MAX_AGE

    async def refresh(self):
        """Read the names again when they are old. If that fails the old names still route, but fresh() stays false."""
        if self.fresh() or SOURCE not in getattr(self.reg, "tools", {}):
            return self.guests
        try:
            is_err, text = await asyncio.wait_for(self.reg.call(SOURCE, {"type": "vm"}), TIMEOUT)
            _, rows = _find_json(text)
            if not is_err and isinstance(rows, list):
                self.guests, self.read_at = parse(rows), time.time()
        except Exception:  # noqa: BLE001  the question is still answered, only without names
            pass
        return self.guests
