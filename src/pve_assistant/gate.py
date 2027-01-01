"""The gate: pick a few relevant tools per request, slim their schemas, and enforce the hard deny rules in code."""
import math
import re
from collections import Counter

from . import guests as guest_names
from .addons import ADDONS, BY_NAME, CORE, THINGS, monitored, values
from .config import CFG, MAX_TOOLS, PER_SERVER_CAP

STOP = set("a an the of to in on for and or is are was were be do does did i me my you your it its this that what which who how why when where there any all can could would should please show tell give get with from at by as about has have had not no yes".split())
DELETE_WORDS = re.compile(r"\b(delete|destroy|erase|wipe|purge|remove|drop)\b", re.I)
DELETE_TOOLS = re.compile(r"delete|remove|destroy|erase|purge|prune|wipe", re.I)
DELETE_ONLY_IF = {"zabbix_host_group": r"\bgroup"}           # tools that remove a link, offered for 'remove/delete' only when the question names that link
ACTION = re.compile(r"\b(ack|comment|start|stop|restart|reboot|shut ?down|power|create|add|update|change|set|delete|remove|acknowledge|ack|close|enable|disable|pull|load|unload|run|execute|trigger|publish|unpublish|migrate|clone|suspend|resume|fix|apply|upgrade|rename|move|kill)\b", re.I)
SERVER_HINTS = {a.name: a.hints for a in ADDONS}
HINT_BONUS = 3.0

# A question with one of these and no other subject ("is anything wrong?", "why is my server slow?") is about the lab as a whole
OVERVIEW = re.compile(r"\b(wrong|problems?|issues?|broken|fail(s|ed|ing|ures?)?|slow|happen(s|ed|ing)?|critical|urgent|healthy|health|ok|okay|check)\b", re.I)
FILLER = set("server lab homelab proxmox cluster node host machine system everything anything something going on right now today yesterday night last week morning recently currently".split())

# Extra lab-specific words come from [hints] in the config file, one regex fragment per server. Guest names are read from Proxmox (guests.py).
for _server, _extra in CFG.get("hints", {}).items():
    if _server in SERVER_HINTS and _extra:
        SERVER_HINTS[_server] += "|" + _extra


def stem(w):
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


# plain words people use -> words the tool names and descriptions use
EXPAND = {
    "running": ["status", "state"], "healthy": ["health", "status", "inspect"], "health": ["status", "inspect"],
    "stop": ["shutdown"], "kill": ["stop"], "online": ["status"], "offline": ["status"], "up": ["status"], "down": ["status"], "alive": ["status"],
    "list": ["search"], "find": ["search"], "called": ["search"], "named": ["search"], "lookup": ["search"], "uptime": ["status", "info"], "memory": ["status"], "ram": ["status", "memory"],
    "space": ["storage", "disk"], "full": ["storage", "disk", "usage"], "log": ["logs"],
    "many": ["search", "list"], "exist": ["search"], "address": ["interface", "ipv4"], "ip": ["interface", "ipv4"], "guest": ["lxc", "qemu", "resource", "container"], "wifi": ["wireless", "client"], "connected": ["client", "host"], "device": ["host"], "version": ["version", "info"],
}


def toks(text):
    out = [stem(w) for w in re.findall(r"[a-z0-9]+", text.lower().replace("_", " ")) if w not in STOP and len(w) > 1]
    return out


# rare words that would outrank the tool we want: swap them for the plain word instead of adding to them
REPLACE = {w: ["problem", "active"] for w in ("critical", "major", "severe", "urgent", "issue", "wrong", "broken", "failing")}


def expand(words, replace=True):
    """Add the words that tools use. `replace` turns "critical" into "problem active", which only a monitoring server understands."""
    out = []
    for w in words:
        out += REPLACE.get(w, [w]) if replace else [w]
    return out + [e for w in words for e in EXPAND.get(w, ())]


class BM25:
    def __init__(self, docs, k1=1.4, b=0.75):
        self.docs = [Counter(d) for d in docs]
        self.len = [len(d) for d in docs]
        self.avg = sum(self.len) / max(len(docs), 1)
        df = Counter(t for d in self.docs for t in d)
        n = len(docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
        self.k1, self.b = k1, b

    def score(self, q, i):
        d, s = self.docs[i], 0.0
        for t in set(q):
            f = d.get(t, 0)
            if f:
                s += self.idf[t] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.len[i] / self.avg))
        return s


# ---------------------------------------------------------------- rules that hold for every server, connected or not (see addons.py)
HIDDEN_UNLESS = {n: rx for a in ADDONS for n, rx in a.hidden_unless.items()}
ONLY_IF_ASKED = {n: rx for a in ADDONS for n, rx in a.only_if_asked.items()}
ALSO = {n: rx for a in ADDONS for n, rx in a.also.items()}
REPLACED = {n: by for a in ADDONS for n, by in a.replaced.items()}
DENY_NAMES = {n: why for a in ADDONS for n, why in a.deny.items()}


def raw_write(tool):
    """A server's own write tool where only the recipes may change things (Zabbix)."""
    addon = BY_NAME.get(tool.server)
    return bool(addon and addon.recipes_only) and not tool.read_only and not getattr(tool, "virtual", False)


def check_call(tool, args, protected_workflow_ids=frozenset()):
    """Return None if allowed, else the reason it is refused."""
    if tool.name in DENY_NAMES:
        return DENY_NAMES[tool.name]
    if raw_write(tool):
        return "Zabbix is changed only through the zabbix_* operations, not the raw API tools"
    if protected_workflow_ids is None and tool.server == "n8n" and not tool.read_only:
        return "I cannot check which workflows are protected right now, so no workflow is changed"
    if tool.server in BY_NAME and tool.name in BY_NAME[tool.server].guarded:
        wid = str(args.get("workflowId") or args.get("workflow_id") or args.get("id") or "")
        if wid in protected_workflow_ids:
            return "protected workflows are off limits"
    return None


# ---------------------------------------------------------------- schema slimming
def _first_sentence(text, limit):
    text = " ".join((text or "").split())
    m = re.match(r"(.+?[.!?])(\s|$)", text)
    s = m.group(1) if m else text
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def _slim_prop(p):
    if "anyOf" in p:
        non_null = [x for x in p["anyOf"] if x.get("type") != "null"]
        p = {**(non_null[0] if non_null else {}), **{k: v for k, v in p.items() if k in ("description", "enum")}}
    out = {"type": p.get("type", "string")}
    if "enum" in p:
        out["enum"] = p["enum"][:12]
    if p.get("type") == "array":
        out["items"] = {"type": (p.get("items") or {}).get("type", "string")}
    if p.get("description"):
        out["description"] = _first_sentence(p["description"], 70)
    return out


# optional arguments a 4B model fills in wrongly and that a one-server lab never needs (the tool defaults work)
SLIM_DROP = {"limit", "severities", "severity_min", "min_severity", "server", "output", "raw_json", "extra_params", "searchByAny", "searchWildcardsEnabled", "sortfield", "sortorder"}


def slim(key, tool, max_optional=5):
    props = (tool.schema or {}).get("properties", {})
    required = [r for r in (tool.schema or {}).get("required", []) if r in props]
    optional = [k for k in props if k not in required and k not in SLIM_DROP][:max_optional]
    return {"type": "function", "function": {
        "name": key, "description": _first_sentence(tool.description, 170),
        "parameters": {"type": "object", "properties": {k: {**_slim_prop(props[k]), **({"enum": list(v)} if (v := values(tool, k)) else {})} for k in required + optional}, "required": required}}}


# ---------------------------------------------------------------- selection
def delete_scope(text, hinted):
    """Servers whose delete tools may be offered for 'delete X': where X lives, else the servers the question names, else none.
    Fails closed: "delete the n8n container" is about a container, so it must not offer n8n's delete_agent."""
    verb = DELETE_WORDS.search(text)
    for part in (text[verb.end():] if verb else "", text):
        found = {name: m.start() for name, rx in THINGS.items() if (m := rx.search(part))}
        if found:                                     # the first thing named counts; it can live on more than one server
            return {name for name, at in found.items() if at == min(found.values())}
    return hinted


class Gate:
    def __init__(self, tools, configured=()):
        """`configured` names servers that are set up even if they are down now: their words must not fall through to another server."""
        self.servers = {t.server for t in tools.values()} | set(configured)
        self.guests = {}                             # guest names from Proxmox, set by loop.py before each question
        self.keys = list(tools)
        self.tools = tools
        docs = []
        for k in self.keys:
            t = tools[k]
            docs.append(toks(t.name) * 3 + toks(t.description)[:60] + toks(t.server))
        self.bm25 = BM25(docs)
        self.tool_words = {w for t in tools.values() for w in toks(t.name)}

    def named_guests(self, question):
        """Guests the question names. A guest called "backup" or "start" is skipped: the word is far more often the ordinary one.
        So is a name that an add-on's own words claim, like a guest called "docker" where the Docker add-on is set up. Without that add-on
        the guest counts, but a change must name it right after the verb: "restart docker", not "restart nginx in docker"."""
        def ordinary(name):
            if (name in self.tool_words or name in EXPAND or name in STOP or name in FILLER or ACTION.fullmatch(name) or OVERVIEW.fullmatch(name)
                    or any(re.search(SERVER_HINTS[s], name, re.I) for s in self.servers if s in SERVER_HINTS and s != CORE)):
                return True
            return bool(any(a.brand and re.search(a.brand, name, re.I) for a in ADDONS) and ACTION.search(question)
                        and not re.search(rf"{ACTION.pattern}\s+(the\s+|my\s+|guest\s+|container\s+|ct\s+|lxc\s+|vm\s+)*{re.escape(name)}\b", question, re.I))
        return [g for g in guest_names.named(question, self.guests) if not ordinary(g["name"].lower())]

    def guests_in(self, question):
        """Guests the question names, or else gives the id of. Any id Proxmox reported counts, however long; other numbers stay numbers."""
        ids = set(re.findall(r"(?<![\d.])\d{3,9}(?!\d|\.\d)", question))
        return self.named_guests(question) or [g for gs in self.guests.values() for g in gs if str(g["vmid"]) in ids]

    def nodes_in(self, question):
        nodes = {str(g["node"]).lower() for gs in self.guests.values() for g in gs if g["node"]}
        return [n for n in nodes & set(re.findall(r"[a-z0-9-]+", question.lower())) if n not in STOP and n not in FILLER and n not in self.tool_words and n not in EXPAND]

    def power_words(self, text):
        """"turn off media" and "switch container 105 on" in Proxmox's words. Only when a guest is what gets turned off:
        "turn off the trigger on web01" is not about its power."""
        what = (r"((?:(?:the|my|guest|container|ct|lxc|vm)\s+)*(?:it|[1-9]\d{2,8}" + "".join("|" + re.escape(n) for n in self.guests) + r"))(?![\w-]|\.\w)")
        for word, verb in (("off", "shut down"), ("on", "start")):
            text = re.sub(rf"\b(?:turn|switch|power)\s+(?:{word}\s+{what}|{what}\s+{word}\b)", lambda m: f"{verb} {m.group(1) or m.group(2)}", text, flags=re.I)
        return text

    def overview(self, question):
        """The reads for "is anything wrong?" when no add-on monitors the lab, or [] when the question is about something in particular."""
        if monitored(self.servers) or not OVERVIEW.search(question):
            return []
        if [w for w in re.findall(r"[a-z0-9]+", question.lower()) if len(w) > 1 and w not in STOP and w not in FILLER and not OVERVIEW.fullmatch(w)]:
            return []
        return self.there(n for a in ADDONS if a.name in self.servers for n in (a.happened if re.search(r"\bhappen", question, re.I) else a.overview))

    def there(self, names):
        """Those of these tools that exist, without a raw one whose better version is there too."""
        return [n for n in names if n in self.tools and REPLACED.get(n) not in self.tools]

    def select(self, question, k=MAX_TOOLS, action_from=None):
        question, action_from = self.power_words(question), action_from and self.power_words(action_from)
        q = expand(toks(question), replace=monitored(self.servers))
        wants_action = bool(ACTION.search(action_from or question))
        ask = action_from or question
        found = self.named_guests(ask) or self.named_guests(question)      # a follow-up ("restart it") means the guest named before
        rest = question                              # what is left when a guest called "docker" is taken out
        for g in found:
            rest = re.sub(rf"\b{re.escape(g['name'])}\b", " ", rest, flags=re.I)
        hinted = {s for s, rx in SERVER_HINTS.items() if s in self.servers and re.search(rx, question, re.I)}
        hinted |= {a.name for a in ADDONS if a.name not in self.servers and a.brand and re.search(a.brand, rest, re.I)}
        # a bare 3-digit id is a Proxmox guest id: it rules Docker out unless Docker is named
        if re.search(r"(?<![\d.])[1-9]\d{2}(?![\d.])", question) and not re.search(SERVER_HINTS["docker"], question, re.I):
            hinted.discard("docker")
        delete_from = delete_scope(ask, hinted) if DELETE_WORDS.search(ask) else None      # None: not a delete question
        if not wants_action and (general := self.overview(question)):
            return general[:k], sorted(hinted), wants_action
        if not wants_action and hinted <= {CORE} and not self.guests_in(question):
            for a in ADDONS:
                if a.name in self.servers and a.exactly and re.match(a.exactly[0], question, re.I | re.S) and (only := self.there(a.exactly[1])):
                    return only, [a.name], wants_action
        if not found and hinted <= {CORE}:           # an id or a node name that Proxmox reported
            by_id, nodes = self.guests_in(question), self.nodes_in(question)
            hinted |= {CORE} if by_id or nodes else set()
            q += [w for g in by_id for w in guest_names.WORDS[g["type"]]] + (["node", "status"] if nodes else [])
        if found and hinted <= {CORE}:               # after delete_scope on purpose: a guest's name alone never brings up a delete tool
            hinted |= {CORE} | ({"docker"} & self.servers)      # a Docker container can have the same name, so both stay on offer
            q += [w for g in found for w in guest_names.WORDS[g["type"]]]
            if re.search(r"\brestart", ask, re.I):
                q.append("reboot")                   # Proxmox's word for it
        scored = []
        for i, key in enumerate(self.keys):
            t = self.tools[key]
            if not wants_action and not t.read_only:
                continue
            # "delete X": offer only tools that really delete or remove, never a look-alike (stop, disable) the model could substitute,
            # and only from the server X lives on
            if wants_action and not t.read_only and delete_from is not None and not (
                    (t.name in DELETE_ONLY_IF and re.search(DELETE_ONLY_IF[t.name], ask, re.I))
                    or (t.name not in DELETE_ONLY_IF and t.server in delete_from and DELETE_TOOLS.search(t.name + " " + t.description))):
                continue
            if hinted and t.server not in hinted:
                continue                 # the question names a server: do not tempt the model with the others
            if t.name in DENY_NAMES or raw_write(t) or REPLACED.get(t.name) in self.tools:
                continue
            if found and t.server == CORE and not t.read_only and not guest_names.write_fits(t.name, ask, found):
                continue                 # a guest's name gives no more than the verb asks for
            if t.name in HIDDEN_UNLESS and not re.search(HIDDEN_UNLESS[t.name], question, re.I):
                continue
            s = self.bm25.score(q, i)
            if t.server in hinted:
                s += HINT_BONUS          # a named server's tools stay candidates even when no word matches
            if wants_action and not t.read_only and s > 0:
                s += 1.5                 # the user asked for a change: prefer the tool that makes it over generic readers
            if t.name in ALSO and re.search(ALSO[t.name], question, re.I):
                s += 100
            if s > 0:
                scored.append((s, key))
        scored.sort(reverse=True)
        picked, per = [], Counter()
        cap = PER_SERVER_CAP if len(hinted) < 2 else max(3, k // len(hinted))
        for s, key in scored:
            srv = self.tools[key].server
            if per[srv] >= cap:
                continue
            per[srv] += 1
            name = self.tools[key].name
            if name in ONLY_IF_ASKED and not re.search(ONLY_IF_ASKED[name], ask, re.I):
                continue                 # it keeps its place, so hiding it does not bring up another change instead
            picked.append(key)
            if len(picked) == k:
                break
        return picked, sorted(hinted), wants_action
