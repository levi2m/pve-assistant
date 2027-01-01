"""Shared bits for the thin MCP servers: a stdlib HTTP helper, output capping, annotations."""
import json
import threading
import urllib.error
import urllib.request

from mcp.types import ToolAnnotations

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

MAX_CHARS = 6000


def http(method, url, body=None, headers=None, timeout=15, raw=False):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload = r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {url} -> HTTP {e.code}: {e.read()[:300].decode(errors='replace')}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"{method} {url} failed: {e.reason}") from None
    if raw:
        return payload
    return json.loads(payload) if payload.strip() else {}


def cap(value, limit=MAX_CHARS):
    """Compact JSON, always whole: the assistant shortens lists itself, row by row and with the real total. Only plain text is cut here."""
    if not isinstance(value, str):
        return json.dumps(value, separators=(",", ":"), default=str)
    text = value
    return text if len(text) <= limit else text[:limit] + f"...[truncated, {len(text) - limit} more chars]"


WAIT_S = 60


def in_background(fn, started):
    """Run a download or load that can outlast the assistant's wait (90 s). Returns its result, or `started` while it goes on by itself."""
    box = {}

    def work():
        try:
            box["result"] = fn()
        except Exception as e:  # noqa: BLE001
            box["error"] = e

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(WAIT_S)
    if "error" in box:
        raise box["error"]
    return box.get("result", started)


def guarded(fn):
    """Turn any exception into a ToolError so the caller sees the reason instead of a generic failure."""
    import functools

    from mcp.server.mcpserver.exceptions import ToolError

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except ToolError:
            raise
        except Exception as e:  # noqa: BLE001
            raise ToolError(f"{type(e).__name__}: {e}") from None

    return wrapper
