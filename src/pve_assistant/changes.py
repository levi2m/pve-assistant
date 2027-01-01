"""What happened to a change that was sent: done, refused, or unknown. Shared by the registry (sends), the loop (counts) and the recipes.

One change per request is counted by what was SENT. A change whose answer never came may have happened, so it uses up the allowance too;
only a clear "no" from the system gives it back."""
import contextvars
import re

DRY_RUN = "DRY-RUN: nothing was changed and nothing was done (test mode)."

# One entry per change sent for the request being answered: "done", "refused" or "unknown".
CHANGES = contextvars.ContextVar("changes", default=None)

# The system itself said no: an HTTP 4xx, Proxmox's 500 before it starts a task, a Zabbix API error. Anything else, like a timeout, is unknown.
_REFUSED = re.compile(r"failed: (4(?!08)\d\d|50[01])\b|HTTP 4(?!08)\d\d\b|Zabbix rejected|configured as read-only|validation error|invalid arguments", re.I)


def refused(text):
    return bool(_REFUSED.search(text))
