"""Connects to every MCP server, keeps one session each, and exposes a flat tool table.

Every call goes through call() or call_raw(), so what must hold for every change lives here: dry-run, and whether a change was sent."""
import asyncio
import contextlib
import os
import re
from dataclasses import dataclass

import httpx2
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from .changes import CHANGES, DRY_RUN, refused
from .config import SERVERS

_READ_NAME = re.compile(r"(^|_)(get|list|search|read|find|show|describe|query|status|info|version|check|validate|discover|expand|prepare)(_|$)")

CONNECT_S = 60             # a server that starts but never answers must not block the others
CALL_S = 90
# An error that means the system behind the server is gone or rejects the login, not that one question was wrong.
_NO_ACCESS = re.compile(r"(failed:|HTTP) 401\b|fetch failed|timed? ?out|aborted|ECONN|ENOTFOUND|EHOSTUNREACH|not authori[sz]ed|session terminated", re.I)


@dataclass
class Tool:
    server: str
    name: str
    description: str
    schema: dict
    read_only: bool
    virtual: bool = False          # a recipe implemented in this process on top of other MCP tools
    handler: object = None


class Registry:
    def __init__(self):
        self.tools: dict[str, Tool] = {}
        self.sessions: dict[str, ClientSession] = {}
        self.errors: dict[str, str] = {}
        self.failures: dict[str, int] = {}      # consecutive transport failures per server (a dead child process)
        self.no_access: dict[str, int] = {}     # consecutive answers that mean "cannot reach it" or "login rejected"; counts for /health only
        self.dry_run = os.environ.get("ASSISTANT_DRYRUN") == "1"      # changes are logged, never executed, whoever asks for them
        self._stack = contextlib.AsyncExitStack()

    async def start(self, only=None):
        await self._stack.__aenter__()
        for server, spec in SERVERS.items():
            if only and server not in only:
                continue
            stack = contextlib.AsyncExitStack()
            try:
                async with asyncio.timeout(CONNECT_S):
                    session = await self._connect(stack, spec)
                    await self._index(server, session)
                self.sessions[server] = session
                self._stack.push_async_exit(stack)
            except BaseException as e:  # noqa: BLE001  one broken server must not take the assistant down
                self.errors[server] = f"no answer in {CONNECT_S} s" if isinstance(e, TimeoutError) else f"{type(e).__name__}: {str(e)[:200]}"
                with contextlib.suppress(BaseException):
                    await stack.aclose()
                if asyncio.current_task().cancelling():
                    raise
        self.add_recipes()
        return self

    async def _connect(self, stack, spec):
        if "url" in spec:
            client = await stack.enter_async_context(httpx2.AsyncClient(headers={"Authorization": f"Bearer {spec['token']}"}, timeout=60))
            r, w = await stack.enter_async_context(streamable_http_client(spec["url"], http_client=client))
        else:
            params = StdioServerParameters(command=spec["cmd"], args=spec["args"], env=spec["env"])
            r, w = await stack.enter_async_context(stdio_client(params, errlog=open(os.devnull, "w")))
        session = await stack.enter_async_context(ClientSession(r, w))
        await session.initialize()
        return session

    async def _index(self, server, session):
        for t in (await session.list_tools()).tools:
            ann = t.annotations
            hint = getattr(ann, "read_only_hint", None) if ann else None
            read_only = hint if hint is not None else bool(_READ_NAME.search(t.name))
            key = t.name if t.name not in self.tools else f"{server}__{t.name}"
            self.tools[key] = Tool(server, t.name, t.description or "", t.input_schema or {}, read_only)

    def add_recipes(self):
        """Register the tools made here from other tools: the Proxmox task summary, and the flat Zabbix recipes. Only if every tool they call is there."""
        from . import recent, recipes
        if all(t in self.tools for t in recent.NEEDS):
            self.tools[recent.TOOL] = Tool("pve", recent.TOOL, recent.DESCRIPTION, recent.SCHEMA, True, virtual=True, handler=recent.recent)
        if "zabbix" not in self.sessions:
            return
        missing = [t for t in recipes.NEEDS if t not in self.tools]
        if missing:
            self.errors["recipes"] = f"zabbix tools missing: {missing}"
            return
        for name, (desc, schema, handler) in recipes.RECIPES.items():
            self.tools[name] = Tool("zabbix", name, desc, schema, False, virtual=True, handler=handler)

    async def call_raw(self, key, args):
        """Call a real MCP tool directly (used by recipes; the gate is bypassed on purpose, dry-run and the change count are not)."""
        tool = self.tools[key]
        if self.dry_run and not tool.read_only:
            return True, DRY_RUN
        outcome = "unknown"
        try:
            res = await self.sessions[tool.server].call_tool(tool.name, args, read_timeout_seconds=CALL_S)
            is_err, text = bool(res.is_error), "".join(getattr(c, "text", "") for c in res.content)
            outcome = "done" if not is_err else "refused" if refused(text) else "unknown"
        except asyncio.CancelledError:             # the caller stopped waiting (guests.py does after a few seconds)
            self.no_access[tool.server] = self.no_access.get(tool.server, 0) + 1
            raise
        except Exception:
            self.failures[tool.server] = self.failures.get(tool.server, 0) + 1
            raise
        finally:
            if not tool.read_only and CHANGES.get() is not None:
                CHANGES.get().append(outcome)
        self.failures[tool.server] = 0
        self.no_access[tool.server] = self.no_access.get(tool.server, 0) + 1 if is_err and _NO_ACCESS.search(text) else 0
        return is_err, text

    async def call(self, key, args):
        tool = self.tools[key]
        if self.dry_run and not tool.read_only:    # also before a recipe starts, so it does not set an undo timer for nothing
            return True, DRY_RUN
        return await (tool.handler(self, args) if tool.virtual else self.call_raw(key, args))

    async def close(self):
        await self._stack.aclose()
