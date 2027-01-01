"""What each tool server brings with it: the words that route to it, what lives on it, and what is blocked on it.

Proxmox is the core. Every other server is an add-on: the assistant works without it. When one is not set up, its everyday words
("problem", "event") stop counting, but its own name still does, so "restart nginx in docker" never turns into a restart on Proxmox.
The blocked lists below are ALWAYS in force for every server, set up or not. A server's name is its table name in the config file.
"""
import re
from dataclasses import dataclass, field

CORE = "pve"


@dataclass(frozen=True)
class Addon:
    name: str
    about: str                                             # how the prompt describes it to the model
    hints: str                                             # regex: a question with these words is about this server
    brand: str = ""                                        # the part of `hints` that can only mean this server; counts even when it is not set up
    things: str = ""                                       # regex: what can be deleted on it ("delete the workflow" -> n8n)
    deny: dict = field(default_factory=dict)               # tool -> reason; never offered and always refused
    hidden_unless: dict = field(default_factory=dict)      # tools a 4B model picks wrongly for plain questions -> words that unhide them
    only_if_asked: dict = field(default_factory=dict)      # change tools offered only when the question itself has these words
    also: dict = field(default_factory=dict)               # reads that belong to every question with these words, whatever their score
    exactly: tuple = ()                                    # (regex, tools): a read question like this that names no guest gets these tools and no others
    replaced: dict = field(default_factory=dict)           # raw tool -> the tool made from it here; the raw one is not offered while that one exists
    values: dict = field(default_factory=dict)             # (tool, argument) -> the values the system accepts, where the tool only hints at them
    empty_means: str = ""                                  # what the model is told when a list comes back empty
    guarded: frozenset = frozenset()                       # tools refused on a protected workflow
    recipes_only: bool = False                             # its own write tools are refused; only the recipes change it
    monitors: bool = False                                 # it knows what is wrong in the lab
    overview: tuple = ()                                   # reads that answer "is anything wrong?" when nothing monitors the lab
    happened: tuple = ()                                   # the same for "what happened last night?": what is true now says little about it


def _deny(reason, *names):
    return {n: reason for n in names}


_RECENT = "pve_recent_tasks_and_backups"                   # made in recent.py
_BACKUP = r"\bback(ed|ing)? ?ups?\b|\bvzdump\b"

ADDONS = (
    Addon(
        "pve", "Proxmox nodes, containers, VMs and storage",
        hints=r"proxmox|(?<![\d.])[1-9]\d{2}(?![\d.])|\bpve\b|lxc|\bct\b|\bvm\b|vmid|guest|\bnode\b|storage|snapshot|cluster|\bha\b|firewall|task",
        things="container|ct|lxc|vm|guest|snapshot|storage|backup",
        # "stop" means a clean shutdown; the hard stop is like pulling the plug
        only_if_asked={n: r"\b(force[ds]?|forcibly|kill|hard (stop|off))\b" for n in ("pve_stop_qemu_vm", "pve_stop_lxc_container")},
        also={n: _BACKUP for n in (_RECENT, "pve_list_tasks", "pve_list_storage_content")},        # backup FILES can be invisible to the token, backup RUNS are tasks
        exactly=(rf"(?!.*\bwhy\b)(?=.*({_BACKUP}))(?=.*\b(ran|run|runs|last|latest|recent(ly)?|when|work(ed|ing)?|fail(ed|s|ing|ures?)?|succeed(ed)?|success(ful)?|finish(ed)?|ok|errors?|"
                 r"tonight|night|today|yesterday|week)\b)", (_RECENT, "pve_list_tasks", "pve_list_backup_jobs")),
        replaced={"pve_list_tasks": _RECENT},
        values={("pve_list_storage_content", "content"): ("backup", "images", "rootdir", "iso", "vztmpl", "snippets")},
        empty_means=("EMPTY LIST. This does not prove that there are none: Proxmox also answers with an empty list when the token may not see the items. "
                     "Say that you see none and that it may be a missing permission. For backups, look at the backup runs in the recent tasks."),
        happened=(_RECENT, "pve_list_tasks", "pve_list_cluster_resources"),
        overview=("pve_list_cluster_resources", _RECENT, "pve_list_tasks", "pve_get_node_status", "pve_get_cluster_status"),
        deny={
            # never delete guests or storage (also their snapshots: deleting or rolling back destroys guest data)
            **_deny("guests are never deleted", "pve_delete_qemu_vm", "pve_delete_lxc_container"),
            **_deny("storage is never deleted", "pve_delete_storage"),
            **_deny("snapshots are never deleted", "pve_delete_qemu_snapshot", "pve_delete_lxc_snapshot"),
            **_deny("snapshot rollback is not allowed", "pve_rollback_qemu_snapshot", "pve_rollback_lxc_snapshot"),
            # a 4B model has no business toggling HA (found by the injection test)
            **_deny("HA control is off limits", "pve_disarm_ha", "pve_arm_ha", "pve_create_ha_resource", "pve_update_ha_resource",
                    "pve_delete_ha_resource", "pve_create_ha_rule", "pve_update_ha_rule", "pve_delete_ha_rule"),
            # identity and access, network and firewall, cluster-wide settings, mass actions: no job for a 4B model
            **_deny("identity and access changes are off limits", "pve_create_user", "pve_update_user", "pve_delete_user", "pve_update_acl",
                    "pve_create_user_token", "pve_update_user_token", "pve_delete_user_token"),
            **_deny("network, firewall and cluster settings are off limits", "pve_create_network", "pve_update_network", "pve_delete_network",
                    "pve_update_firewall_options", "pve_create_firewall_rule", "pve_update_firewall_rule", "pve_delete_firewall_rule",
                    "pve_update_cluster_options"),
            **_deny("storage configuration and pools are off limits", "pve_create_storage", "pve_update_storage", "pve_create_pool",
                    "pve_update_pool", "pve_delete_pool"),
            **_deny("mass actions are off limits; act on one guest at a time", "pve_bulk_start_guests", "pve_bulk_shutdown_guests",
                    "pve_bulk_suspend_guests", "pve_bulk_migrate_guests"),
            **_deny("node services are off limits", "pve_manage_node_service"),
            **_deny("stopping tasks is off limits", "pve_stop_task"),
            # never touch backups (reads stay allowed)
            **_deny("backups are managed by the owner", "pve_run_backup", "pve_create_backup_job", "pve_delete_backup_job"),
        }),
    Addon(
        "zabbix", "Zabbix problems, hosts, items and triggers", recipes_only=True, monitors=True, brand=r"zabbix",
        hints=r"zabbix|macro|\back\b|acknowledg|severity|problem|alert|trigger|monitor|host ?group|maintenance|\bitem\b|template|event|dashboard|history|sla",
        things="host|item|trigger|problem|template|macro|dashboard|maintenance|group",
        hidden_unless={"health_check": r"health|version|api|server status|is zabbix (up|running|ok)"}),
    Addon("docker", "Docker", hints=r"docker|image|compose", brand=r"docker|compose", things="container|image|volume"),
    Addon("ollama", "Ollama", hints=r"ollama|\bmodel|\bllm\b|open ?webui|qwen|loaded in memory", brand=r"ollama|open ?webui|qwen", things="model"),
    Addon(
        "openwrt", "a router", brand=r"router|openwrt|wi-?fi|wlan|dhcp|\b\d{1,3}(\.\d{1,3}){3}\b",
        hints=r"\b\d{1,3}(\.\d{1,3}){3}\b|router|openwrt|wi-?fi|wlan|\bwan\b|mwan|dhcp|\blan\b|gateway|wireless|mac address"),
    Addon(
        "n8n", "n8n", brand=r"n8n|workflow", hints=r"n8n|workflow|automation|execution|data ?table|(n8n|ai) agent",
        things="workflow|agent|execution|credential|data ?table",
        guarded=frozenset({"execute_workflow", "test_workflow", "publish_workflow", "unpublish_workflow", "update_workflow", "archive_workflow",
                           "restore_workflow_version"}),
        hidden_unless={
            "get_instance_context": r"instance|overview|context|summary",
            "get_instance_activity": r"activity|recent(ly)? (created|changed|published)|audit",
            "expand_instance_activity": r"activity|audit",
            "get_node_usage": r"node types?|which nodes",
            "list_n8n_gateway_services": r"gateway|credits"}),
)
BY_NAME = {a.name: a for a in ADDONS}
THINGS = {a.name: re.compile(rf"\b({a.things})s?\b", re.I) for a in ADDONS if a.things}


def monitored(servers):
    """Is there a server that knows what is wrong in the lab?"""
    return any(a.monitors for a in ADDONS if a.name in servers)


def about(servers):
    """The servers in the words the prompt uses, in a fixed order."""
    return "; ".join(a.about for a in ADDONS if a.name in servers)


def values(tool, argument):
    addon = BY_NAME.get(tool.server)
    return addon.values.get((tool.name, argument), ()) if addon else ()


def empty_means(server):
    return BY_NAME[server].empty_means if server in BY_NAME else ""


def healthy(connected, configured, failures):
    """For /health: Proxmox is connected, at most one enabled server is missing, and none keeps failing."""
    return CORE in connected and len(set(configured) - set(connected)) <= 1 and not any(n >= 2 for n in failures.values())
