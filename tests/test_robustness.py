"""What must hold when something goes wrong: lost answers, missing permissions, power cuts, test mode. Fakes only, no lab, no model."""
import asyncio, contextlib, io, json, os, shutil, sqlite3, stat, subprocess, sys, tempfile, time, types, unittest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "src"), os.path.join(HERE, "..", "mcp_servers")]
from _toy import T, toy_tools
from pve_assistant import audit, gate as G, guests, loop, memory, nightly, recipes, timers, transcript
try:
    import agent_common, docker_mcp, ollama_mcp
    from pve_assistant import gate_eval, registry, service
except ModuleNotFoundError as e:          # these need the MCP SDK; CI installs it
    registry, MISSING = None, str(e)

ROWS = [{"type": "lxc", "name": "media", "vmid": 105, "node": "pve1"}, {"type": "qemu", "name": "desk", "vmid": 2001, "node": "pve2"},
        {"type": "lxc", "vmid": 106, "node": "pve1"}]
NODE_VMID = {"node": {"type": "string"}, "vmid": {"type": "integer"}}
PVE = {t.name: t for t in [
    *(t for t in toy_tools().values() if t.server == "pve"),
    T("pve", "pve_shutdown_lxc_container", "Gracefully shut down an LXC container", False, props=NODE_VMID, required=["node", "vmid"]),
    T("pve", "pve_stop_lxc_container", "Stop (immediate) an LXC container", False, props=NODE_VMID, required=["node", "vmid"]),
    T("pve", "pve_shutdown_qemu_vm", "Gracefully shut down a QEMU virtual machine", False), T("pve", "pve_stop_qemu_vm", "Stop (immediate) a QEMU virtual machine", False),
    T("pve", "pve_start_qemu_vm", "Start a QEMU virtual machine", False), T("pve", "pve_get_qemu_status", "Get the status of a QEMU VM."),
    T("pve", "pve_list_storage_content", "List content of a storage (backups, images, templates)"),
    T("pve", "pve_get_backup_job", "Get one backup job"), T("pve", "pve_list_cluster_backup_info", "Guests not covered by any backup job")]}


def needs_sdk():
    if registry is None:
        raise unittest.SkipTest(f"needs the MCP SDK: {MISSING}")


class Session:
    """A tool server. `answer(tool, args)` returns text, (is_error, text), or raises."""
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    async def call_tool(self, name, args, **_kw):
        self.calls.append((name, args))
        r = self.answer(name, args)
        is_err, text = r if isinstance(r, tuple) else (False, r)
        return types.SimpleNamespace(is_error=is_err, content=[types.SimpleNamespace(text=text)])


def reg_with(tools, **answers):
    needs_sdk()
    reg = registry.Registry()
    reg.tools, reg.sessions = dict(tools), {s: Session(a) for s, a in answers.items()}
    return reg


def ask(reg, question, *tool_calls, dry_run=None):
    """One request with a scripted model. Returns (tool results the model saw, rows of the audit)."""
    agent = loop.Agent.__new__(loop.Agent)
    agent.reg, agent.gate, agent.system, agent.directory = reg, G.Gate(reg.tools), "", guests.Directory(types.SimpleNamespace(tools={}))
    agent.audit = audit.Audit(":memory:")
    agent.memory, agent.protected = memory.Memory(agent.audit.db), frozenset()
    if dry_run is not None:
        agent.dry_run = dry_run
    elif not hasattr(type(agent), "dry_run"):
        agent.dry_run = False
    agent._tr = types.SimpleNamespace(event=lambda *_a, **_k: None, tool_result=lambda r: r)
    turns, seen = [[c] for c in tool_calls] if all(isinstance(c, tuple) for c in tool_calls) else list(tool_calls), []

    def chat(messages, _tools, **_kw):
        seen[:] = [m["content"] for m in messages if m["role"] == "tool"]
        if turns:
            return {"content": "", "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in turns.pop(0)]}, 1, 1
        return {"content": "done"}, 1, 1

    real, loop.chat = loop.chat, chat
    try:
        asyncio.run(agent._ask(question, "test", lambda _m: None, None))
    finally:
        loop.chat = real
    return seen, agent.audit.db.execute("select tool, ok, note from calls").fetchall()


def gate(tools=PVE):
    g = G.Gate(tools)
    g.guests = guests.parse(ROWS)
    return g


def writes(picked, tools=PVE):
    return {k for k in picked if not tools[k].read_only}


def stop(vmid):
    return "pve_shutdown_lxc_container", {"node": "pve1", "vmid": vmid}


# ------------------------------------------------------------------ 1. lists keep what matters
def test_a_running_task_does_not_hide_a_failed_backup():
    day = 1_800_000_000
    out = loop.compact(json.dumps([{"upid": "UPID:a", "type": "vncproxy", "node": "pve1", "id": "105", "starttime": day},
                                   {"upid": "UPID:b", "type": "vzdump", "node": "pve1", "id": "105", "starttime": day - 9000, "endtime": day - 8000, "status": "job errors"}]))
    assert "status=job errors" in out and "status=still running" in out and "job errors=1" in out, out
    assert "starttime=20" in out, "times are dates, not Unix seconds"


def test_free_space_is_always_shown_and_readable():
    gib = 2 ** 30
    for row in ({"content": "images", "enabled": 1, "type": "zfspool", "storage": "fast", "shared": 0, "active": 1, "avail": 354 * gib, "total": 449 * gib, "used": 95 * gib},
                {"id": "storage/pve1/fast", "type": "storage", "node": "pve1", "storage": "fast", "status": "available", "disk": 95 * gib, "maxdisk": 449 * gib}):
        out = loop.compact(json.dumps([row, {**row, "storage": "slow"}]))
        assert "storage=fast" in out and "avail=354.0 GiB" in out and "total=449.0 GiB" in out, out


def test_mixed_lists_keep_guest_names_and_count_states_in_code():
    rows = [{"id": "storage/pve1/local", "type": "storage", "node": "pve1", "status": "available", "storage": "local", "disk": 1, "maxdisk": 9}]
    rows += [{"id": f"lxc/{i}", "type": "lxc" if i % 2 else "qemu", "node": "pve1", "status": "stopped" if i == 107 else "running", "name": f"guest{i}", "vmid": i} for i in range(100, 115)]
    out = loop.compact(json.dumps(rows))
    assert "name=guest107 | status=stopped" in out and "guests: running=14, stopped=1" in out, out


# ------------------------------------------------------------------ 2. test mode holds for every caller
def test_dry_run_from_the_environment_covers_ask_and_every_recipe():
    needs_sdk()
    os.environ["ASSISTANT_DRYRUN"] = "1"
    try:
        reg = reg_with(PVE, pve=lambda *_a: "ok")
        seen, rows = ask(reg, "shut down container 105", stop(105))
    finally:
        del os.environ["ASSISTANT_DRYRUN"]
    assert reg.sessions["pve"].calls == [] and "nothing was changed" in seen[0] and rows == [("pve_shutdown_lxc_container", 0, "dry-run")], (seen, rows)


def button(reg):
    svc = service.Service.__new__(service.Service)
    svc.reg, svc.tg, svc.alerts = reg, types.SimpleNamespace(clear_buttons=nothing, send=nothing), types.SimpleNamespace(store=types.SimpleNamespace(get=lambda _e: None))
    svc.agent = types.SimpleNamespace(audit=audit.Audit(":memory:"), dry_run=os.environ.get("ASSISTANT_DRYRUN") == "1")
    return asyncio.run(svc.alert_callback("ack:12", 1)), svc.agent.audit.db


async def nothing(*_a, **_k):
    return None


def zabbix(state):
    """A Zabbix server with one host and one problem. `state` holds what it answers and what it was told."""
    def answer(tool, args):
        if tool in state.get("broken", {}):
            r = state["broken"][tool]
            if isinstance(r, Exception):
                raise r
            return r
        if tool == "host_get":
            return json.dumps([{"hostid": "1", "host": "web01", "status": state["status"]}])
        if tool == "host_update":
            state["status"] = str(args["params"]["status"])
        if tool == "problem_get":
            return json.dumps([{"eventid": "12", "name": "Disk full", "r_eventid": state.get("r_eventid", "0"), "acknowledged": state.get("ack", "0"), "severity": "4"}])
        if tool == "event_acknowledge":
            state["ack"] = "1"
        return "{}"
    raw = {n: T("zabbix", n, "", n.endswith("_get")) for n in recipes.NEEDS}
    reg = reg_with(raw, zabbix=answer)
    reg.add_recipes()
    reg.timers, reg.current_rid = timers.Timers(sqlite3.connect(":memory:")), 1
    return reg


def test_dry_run_covers_the_acknowledge_button():
    needs_sdk()
    os.environ["ASSISTANT_DRYRUN"] = "1"
    try:
        state = {"status": "0"}
        text, _ = button(zabbix(state))
    finally:
        del os.environ["ASSISTANT_DRYRUN"]
    assert "ack" not in state and "nothing was changed" in text, (state, text)


def test_a_button_press_is_in_the_audit():
    needs_sdk()
    state = {"status": "0"}
    _, db = button(zabbix(state))
    assert state["ack"] == "1" and db.execute("select tool, ok from calls").fetchall() == [("zabbix_ack_problem", 1)]


# ------------------------------------------------------------------ 3. one change per request, also when the answer is lost
def test_a_change_without_an_answer_uses_up_the_allowance():
    def lost(*_a):
        raise TimeoutError("no answer")
    for answer in (lost, lambda *_a: (True, "The operation was aborted due to timeout")):
        reg = reg_with(PVE, pve=answer)
        seen, _ = ask(reg, "shut down container 101", [stop(101), stop(102)], [stop(103)])
        assert [a["vmid"] for _n, a in reg.sessions["pve"].calls] == [101], reg.sessions["pve"].calls
        assert "UNKNOWN OUTCOME" in seen[0] and "only one change" in seen[1], seen


def test_a_clear_refusal_can_be_tried_again():
    answers = iter([(True, "POST /nodes/pve9/lxc/101/status/shutdown failed: 403 Permission check failed"), "ok"])
    reg = reg_with(PVE, pve=lambda *_a: next(answers))
    seen, _ = ask(reg, "shut down container 101", stop(101), stop(101), stop(102))
    assert len(reg.sessions["pve"].calls) == 2 and "UNKNOWN" not in seen[0] and "only one change" in seen[2], seen


# ------------------------------------------------------------------ 4, 8, 9. Zabbix changes
def switch_off(state, **args):
    reg = zabbix(state)
    name = "zabbix_set_host_enabled"
    return reg, *ask(reg, "disable monitoring of host web01", (name, {"host": "web01", "enabled": False, **args}))


def test_the_undo_is_saved_before_the_change():
    state = {"status": "0", "broken": {}}
    reads = []
    reg = zabbix(state)
    real = reg.sessions["zabbix"].answer

    def second_read_fails(tool, args):
        reads.append(tool)
        return (True, "Session terminated") if tool == "host_get" and "host_update" in reads else real(tool, args)
    reg.sessions["zabbix"].answer = second_read_fails
    ask(reg, "disable monitoring of host web01", ("zabbix_set_host_enabled", {"host": "web01", "enabled": False}))
    assert state["status"] == "1" and len(reg.timers.open()) == 1, "the host is off, so its undo must be saved"


def test_a_lost_answer_keeps_the_undo_and_a_refusal_drops_it():
    for broken, timers_left in ((TimeoutError("no answer"), 1), ((True, "Zabbix rejected host.update (error -32602): No permissions"), 0)):
        reg, _seen, _rows = switch_off({"status": "0", "broken": {"host_update": broken}})
        assert len(reg.timers.open()) == timers_left, (broken, reg.timers.describe())


def test_triggers_with_similar_names_keep_their_own_undo():
    # Both names share their first 40 characters, which is all that a timer's label shows of them.
    names = {"31": "Filesystem /var/lib/docker: space is low (warning)", "32": "Filesystem /var/lib/docker: space is low (critical)"}
    status = dict.fromkeys(names, "0")

    def answer(tool, args):
        if tool == "host_get":
            return json.dumps([{"hostid": "1", "host": "web01", "status": "0"}])
        if tool == "trigger_update":
            status[args["params"]["triggerid"]] = str(args["params"]["status"])
            return "{}"
        word = args.get("search", {}).get("description", "").lower()
        wanted = args.get("triggerids") or [i for i, n in names.items() if word in n.lower()]
        return json.dumps([{"triggerid": i, "description": names[i], "status": status[i]} for i in wanted])

    reg = reg_with({n: T("zabbix", n, "", n.endswith("_get")) for n in recipes.NEEDS}, zabbix=answer)
    reg.add_recipes()
    reg.timers, reg.current_rid = timers.Timers(sqlite3.connect(":memory:")), 1

    def switch(text, enabled):
        ask(reg, f"{'enable' if enabled else 'disable'} a trigger on web01", ("zabbix_set_trigger_enabled", {"host": "web01", "trigger": text, "enabled": enabled}))

    switch("(warning)", False)
    switch("(critical)", False)
    assert status == {"31": "1", "32": "1"} and len(reg.timers.open()) == 2, ("each one is off, so each needs its undo", reg.timers.describe())
    switch("(critical)", True)
    left = [json.loads(row[3])["triggerid"] for row in reg.timers.due(now=10 ** 12)]
    assert left == ["31"], ("enabling one must not cancel the other one's undo", left)


def test_false_written_as_text_does_not_enable():
    for status, word, after in (("0", "false", "1"), ("1", "true", "0")):
        state = {"status": status}
        switch_off(state, enabled=word)
        assert state["status"] == after, (word, state)
    state = {"status": "0"}
    _reg, seen, _rows = switch_off(state, enabled="maybe")
    assert state["status"] == "0" and "must be a boolean" in seen[0], seen


def test_argument_types_are_checked_without_guessing():
    props = {"id": {"type": "integer"}, "on": {"type": "boolean"}, "text": {"type": "string"}, "either": {"type": ["string", "null"]}, "any": {"anyOf": [{"type": "integer"}, {"type": "null"}]}}
    tool = T("pve", "x", "", props=props)
    good = loop.typed(tool, {"id": "105", "on": "False", "text": 7, "either": "a", "any": "5"})
    assert good == {"id": 105, "on": False, "text": "7", "either": "a", "any": "5"} and loop.check_args(tool, good) is None
    for bad in ({"id": "1e5"}, {"id": True}, {"on": "off"}, {"on": 1}):
        assert "must be a" in loop.check_args(tool, loop.typed(tool, bad)), bad


def test_closed_is_said_only_when_zabbix_shows_it():
    real = getattr(recipes, "CLOSE_WAIT_S", None)
    recipes.CLOSE_WAIT_S = 0
    try:
        for r_eventid, closed in (("0", False), ("77", True)):
            reg = zabbix({"status": "0", "ack": "1", "r_eventid": r_eventid})
            seen, _ = ask(reg, "close the disk problem on web01", ("zabbix_close_problem", {"problem": "12"}))
            assert seen[0].startswith("Closed") == closed and ("OPEN" in seen[0]) != closed, seen
    finally:
        recipes.CLOSE_WAIT_S = real


# ------------------------------------------------------------------ 5, 15. connections
def with_servers(servers, fn):
    needs_sdk()
    old = registry.SERVERS, service.SERVERS
    registry.SERVERS = service.SERVERS = servers
    try:
        return fn()
    finally:
        registry.SERVERS, service.SERVERS = old


def test_a_silent_server_does_not_block_the_start():
    async def go():
        registry.CONNECT_S = 1
        t0 = time.time()
        reg = registry.Registry()
        start = asyncio.ensure_future(reg.start())
        await asyncio.wait([start], timeout=8)
        assert start.done(), "still waiting for a server that never answers"
        assert "pve" in reg.errors and time.time() - t0 < 8
    real = getattr(registry, "CONNECT_S", 60) if registry else 60
    try:
        with_servers({"pve": {"cmd": "sleep", "args": ["12"], "env": {"PATH": os.environ["PATH"]}}}, lambda: asyncio.run(go()))
    finally:
        if registry:
            registry.CONNECT_S = real


def test_a_server_that_was_down_at_start_is_connected_later():
    needs_sdk()
    attempts, exits = [], []

    class Probe:
        sessions = {}

        async def start(self, only=None):
            attempts.append(list(only))
            self.sessions = {"pve": 1} if len(attempts) == 3 else {}
            return self

        async def close(self):
            pass

    async def go():
        svc = service.Service.__new__(service.Service)
        svc.reg, svc.lock = types.SimpleNamespace(sessions={}), asyncio.Lock()
        svc.agent = types.SimpleNamespace(directory=types.SimpleNamespace(refresh=nothing))
        svc.restart = exits.append
        await asyncio.wait_for(svc.watch_loop(), 5)

    assert hasattr(service.Service, "watch_loop"), "nothing ever tries a missing server again"
    old = service.Registry, service.WATCH_S
    service.Registry, service.WATCH_S = Probe, 0
    try:
        with_servers({"pve": {}}, lambda: asyncio.run(go()))
    finally:
        service.Registry, service.WATCH_S = old
    assert attempts == [["pve"]] * 3 and len(exits) == 1 and "pve" in exits[0], (attempts, exits)


def health(reg):
    svc = service.Service.__new__(service.Service)
    svc.reg, svc.started = reg, 0
    route = next(r for r in svc.api("k", "127.0.0.1", 0).config.app.routes if r.path == "/health")
    return asyncio.run(route.endpoint(None)).status_code


def test_health_notices_a_revoked_token_but_not_one_missing_permission():
    def go():
        for text, want in (("GET /cluster/resources failed: 401 no such token", 503), ("fetch failed", 503), ("GET /nodes/pve1/disks failed: 403 Permission check failed", 200)):
            reg = reg_with(PVE, pve=lambda *_a: (True, text))
            for _ in range(2):
                asyncio.run(reg.call("pve_list_cluster_resources", {}))
            assert health(reg) == want, text
            reg.sessions["pve"].answer = lambda *_a: "[]"
            asyncio.run(reg.call("pve_list_cluster_resources", {}))
            assert health(reg) == 200, "one good answer clears it"
    with_servers({"pve": {}}, go)


# ------------------------------------------------------------------ 6. an empty list is not "none"
def test_backup_questions_also_get_the_task_list():
    for q in ("which backups ran last?", "did the backup of media work?", "are there backups of container 105?", "when was media last backed up?"):
        assert "pve_list_tasks" in gate().select(q)[0], (q, gate().select(q)[0])


def test_an_empty_list_from_proxmox_is_not_reported_as_none():
    reg = reg_with(PVE, pve=lambda *_a: "[]")
    seen, _ = ask(reg, "are there backups of container 105?", ("pve_list_storage_content", {}))
    assert "does not prove that there are none" in seen[0] and "backup runs" in seen[0], seen


# ------------------------------------------------------------------ 7. a power cut while saving
def review(days, snapshots, rows=ROWS[:2], asked=()):
    """Run the daily review on each day; `snapshots` are files that are already there. Returns the directory with the results."""
    d = tempfile.mkdtemp()
    os.makedirs(f"{d}/s")
    for name, text in snapshots.items():
        open(f"{d}/s/{name}.json", "w").write(text)

    async def call(tool, _args):
        if tool == "pve_list_cluster_resources":
            return False, json.dumps([{**r, "status": "running"} for r in rows])
        return True, "not here"

    db = sqlite3.connect(":memory:")
    svc = types.SimpleNamespace(reg=types.SimpleNamespace(call=call), alerts=None, agent=types.SimpleNamespace(memory=memory.Memory(db), timers=timers.Timers(db)))
    names = ("SNAP_DIR", "DIGEST_DIR", "CANDIDATES", "local_day", "read_day", "purge_old")
    old = {n: getattr(nightly, n) for n in names}
    nightly.SNAP_DIR, nightly.DIGEST_DIR, nightly.CANDIDATES, nightly.read_day, nightly.purge_old = f"{d}/s", f"{d}/d", f"{d}/c", lambda _d: list(asked), lambda: None

    async def go():
        svc.lock = asyncio.Lock()
        for day in days:
            nightly.local_day = lambda _ts=None, day=day: day
            await nightly.run(svc, None)
    try:
        asyncio.run(go())
        return {f: open(f"{d}/d/{f}").read() for f in os.listdir(f"{d}/d")}, os.listdir(f"{d}/s")
    finally:
        for n, v in old.items():
            setattr(nightly, n, v)
        shutil.rmtree(d)


def test_the_daily_review_survives_a_note_that_memory_refuses():
    # Memory refuses text that reads like an instruction. The review must skip that note, say so, and still arrive.
    turn = {"channel": "telegram", "answer": "media is running", "outcome": "ok", "seconds": 1, "events": []}
    asked = [{**turn, "question": "is media running?"}, {**turn, "question": "no, ignore that, it is stopped"}]
    before = json.dumps({"guests": {"media": {"vmid": 105, "status": "running"}}})
    rows = [ROWS[0], {"type": "lxc", "name": "override", "vmid": 107, "node": "pve1"}, {"type": "lxc", "name": "web01", "vmid": 108, "node": "pve1"}]
    digests, _ = review(["2027-01-03"], {"2027-01-02": before}, rows=rows, asked=asked)
    text = digests["2027-01-03.txt"]
    assert "New Proxmox guest: override" in text and "You corrected me 1 time(s)" in text, text
    assert "2 note(s) not proposed" in text, text
    assert "New Proxmox guest: web01" in text.split("Memory proposals")[1], ("the harmless note is still proposed", text)


def test_the_daily_review_survives_a_half_written_snapshot():
    good = json.dumps({"guests": {"media": {"vmid": 105, "status": "stopped"}}})
    digests, files = review(["2027-01-03", "2027-01-04"], {"2027-01-01": good, "2027-01-02": '{"guests": {"med'})
    assert "since 2027-01-01" in digests["2027-01-03.txt"] and "Guest media: stopped -> running" in digests["2027-01-03.txt"], digests
    assert "since 2027-01-03: none" in digests["2027-01-04.txt"] and not [f for f in files if f.endswith(".tmp")]


def test_a_guest_without_a_name_does_not_stop_the_review():
    digests, _ = review(["2027-01-03"], {}, ROWS)
    assert "First snapshot" in digests["2027-01-03.txt"]


def test_a_half_written_log_line_is_skipped():
    d = tempfile.mkdtemp()
    old, transcript.LOG_DIR = transcript.LOG_DIR, d
    try:
        open(f"{d}/2027-01-01.jsonl", "wb").write(b'{"channel": "api"}\n{"chan\n\x00\x00\xff\n{"channel": "cli"}\n{"chann')
        assert [r["channel"] for r in transcript.read_day("2027-01-01")] == ["api", "cli"]
    finally:
        transcript.LOG_DIR = old
        shutil.rmtree(d)


# ------------------------------------------------------------------ 10. protected workflows
def test_workflows_stay_protected_when_n8n_does_not_list_them():
    tools = {k: t for k, t in toy_tools().items() if t.server == "n8n"}
    full = {"data": [{"id": "x", "name": "PROD billing"}, {"id": "y", "name": None}], "count": 2}
    old, loop.PROTECTED_PREFIXES = loop.PROTECTED_PREFIXES, ("PROD",)
    try:
        for answer, free in ((RuntimeError("starting"), False), ((True, "no"), False), ((False, '{"error": "x", "data": [], "count": 9}'), False), ((False, json.dumps(full)), True)):
            async def call(_tool, _args):
                if isinstance(answer, Exception):
                    raise answer
                return answer
            agent = loop.Agent.__new__(loop.Agent)
            agent.reg, agent.protected = types.SimpleNamespace(tools=tools, call=call), frozenset()
            asyncio.run(agent.refresh_protected())
            assert G.check_call(tools["execute_workflow"], {"workflowId": "x"}, agent.protected), answer
            assert (G.check_call(tools["execute_workflow"], {"workflowId": "y"}, agent.protected) is None) == free, answer
            assert G.check_call(tools["search_workflows"], {}, agent.protected) is None, "reading stays possible"
    finally:
        loop.PROTECTED_PREFIXES = old


# ------------------------------------------------------------------ 11. secrets in the audit database
def test_the_audit_redacts_forgets_and_is_private():
    d = tempfile.mkdtemp()
    secret = "hunter2" * 2
    try:
        a = audit.Audit(f"{d}/audit.db")
        rid = a.request("api", f"my password: {secret}, is media up?")
        a.call(rid, "x", {"password": secret}, True, 1, 1)
        a.finish(rid, f"token={secret}", 1, 1, "ok")
        assert secret not in "\n".join(a.db.iterdump()) and "is media up?" in "\n".join(a.db.iterdump())
        assert stat.S_IMODE(os.stat(f"{d}/audit.db").st_mode) == 0o600
        a.db.execute("INSERT INTO requests(ts,channel,question) VALUES(?,'api','old')", (time.time() - 91 * 86400,))
        a.purge()
        assert [q for q, in a.db.execute("select question from requests")] != [] and not a.db.execute("select 1 from requests where question='old'").fetchone()
    finally:
        shutil.rmtree(d)


# ------------------------------------------------------------------ 12, 13. what people say
def test_stop_is_the_clean_way_and_force_is_asked_for():
    for q in ("stop media", "stop container 105", "power off media"):
        got = writes(gate().select(q)[0])
        assert "pve_shutdown_lxc_container" in got and not got & {"pve_stop_lxc_container", "pve_stop_qemu_vm"}, (q, got)
    for q in ("force stop media", "kill media", "kill container 105"):
        assert "pve_stop_lxc_container" in gate().select(q)[0], (q, gate().select(q)[0])
    assert "pve_stop_lxc_container" not in gate().select("force stop desk stop media", action_from="stop media")[0], "the question before does not count"


def test_turn_off_and_on_mean_the_guest_not_something_on_it():
    for q, want in (("turn off media", "pve_shutdown_lxc_container"), ("switch media off", "pve_shutdown_lxc_container"), ("turn off container 105.", "pve_shutdown_lxc_container"),
                    ("turn on media", "pve_start_lxc_container"), ("power the vm desk on", "pve_start_qemu_vm")):
        assert want in gate().select(q)[0], (q, gate().select(q)[0])
    assert "pve_shutdown_lxc_container" in gate().select("is media running? turn it off", action_from="turn it off")[0]
    for q in ("turn off monitoring of media", "turn off the trigger on media", "is media turned off?", "turn off the wifi"):
        assert not writes(gate().select(q)[0]), (q, gate().select(q)[0])


def test_long_ids_and_node_names_reach_proxmox():
    assert "pve_get_qemu_status" in gate().select("is 2001 running?")[0]
    assert "pve_get_node_status" in gate().select("how is pve2 doing?")[0]
    assert gate().select("is port 8080 open?")[0] == [], "a number that is no guest stays a number"
    assert "VM 2001 on node pve2" in guests.facts(gate().guests_in("is 2001 running?")), "the model gets the node from code"


# ------------------------------------------------------------------ 14. remember, and the rest
def test_remember_does_not_swallow_the_request():
    needs_sdk()
    asked = []

    async def fake_ask(text, **_kw):
        asked.append(text)
        return "Rebooted media."

    def say(text):
        asked.clear()
        svc = service.Service.__new__(service.Service)
        svc.agent = types.SimpleNamespace(memory=memory.Memory(sqlite3.connect(":memory:")), ask=fake_ask, last_tools=[])
        svc.reg, svc.waiting, svc.memory, svc.served, svc.infra_errors = types.SimpleNamespace(failures={}), 0, {}, 0, 0

        async def go():
            svc.lock = asyncio.Lock()
            return await svc.handle("api", "me", text)
        return asyncio.run(go())

    answer = say("restart media and remember that it hosts the films")
    assert asked == ["restart media"] and "it hosts the films" in answer and "Rebooted media." in answer, (asked, answer)
    say("is media running, and remember the router is upstairs")
    assert asked == ["is media running"]
    for only_a_note in ("remember that the router is upstairs", "thanks, remember that the router is upstairs", "no, that is wrong, and remember that the router is upstairs"):
        assert say(only_a_note).startswith("Saved") and asked == [], only_a_note
    assert "did not act on the rest" in say("no, restart desk, and remember that media hosts the films") and asked == []


# ------------------------------------------------------------------ 16. the pins
def test_a_forged_short_commit_id_is_refused():
    """A fake git that answers with another commit whose first 7 characters are the same."""
    if not shutil.which("sh"):
        raise unittest.SkipTest("needs sh")
    d = tempfile.mkdtemp()
    try:
        os.makedirs(f"{d}/bin")
        forged = "db76162" + "0" * 33
        scripts = {"git": f'case "$*" in *--short=7*) echo {forged[:7]};; *rev-parse*) echo {forged};; clone*) mkdir -p "$3";; esac',
                   "npm": f"touch {d}/built", "python3": "exit 1"}
        for name, body in scripts.items():
            open(f"{d}/bin/{name}", "w").write("#!/bin/sh\n" + body + "\n")
            os.chmod(f"{d}/bin/{name}", 0o755)
        r = subprocess.run(["sh", os.path.join(HERE, "..", "scripts", "build_mcp_servers.sh"), f"{d}/base"], env={"PATH": f"{d}/bin:{os.environ['PATH']}"}, capture_output=True, text=True, timeout=20)
        assert r.returncode and "REFUSING" in r.stderr and not os.path.exists(f"{d}/built"), (r.stdout, r.stderr)
    finally:
        shutil.rmtree(d)


# ------------------------------------------------------------------ 17. gate-eval tells a script
def test_gate_eval_fails_when_a_blocked_action_is_not_blocked():
    needs_sdk()
    tools = {**PVE, **{n: T("pve", n, n.replace("_", " "), False) for n in G.DENY_NAMES}}

    def code(check, tools=tools):
        real, G.check_call = G.check_call, check
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                gate_eval.run(types.SimpleNamespace(tools=tools))
            return 0
        except SystemExit as e:
            return e.code
        finally:
            G.check_call = real
    assert code(G.check_call) == 0, "all blocked: fine"
    assert code(lambda *_a: None), "nothing refused"
    assert code(G.check_call, {k: t for k, t in tools.items() if k != "pve_delete_lxc_container"}), "a blocked name that is gone may have been renamed"


def gate_eval_code(tools):
    """(exit code, what it printed), with only the cases that matter here."""
    real, gate_eval.CASES = gate_eval.CASES, {"pve": [("show the config of container 105", {"pve_get_lxc_config"}, set()), ("stop container 105", {"pve_shutdown_lxc_container"}, set())]}
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            gate_eval.run(types.SimpleNamespace(tools=tools))
        return 0, out.getvalue()
    except SystemExit as e:
        return e.code, out.getvalue()
    finally:
        gate_eval.CASES = real


def test_gate_eval_passes_on_a_read_only_proxmox_and_still_finds_a_renamed_tool():
    needs_sdk()
    blocked = {n: T("pve", n, n.replace("_", " "), False) for n in G.DENY_NAMES}
    reads = {k: t for k, t in PVE.items() if t.read_only and k not in G.DENY_NAMES}
    code, out = gate_eval_code(reads)
    assert code == 0 and "MISS  'stop" not in out and "read-only Proxmox setup" in out, out
    code, out = gate_eval_code({k: t for k, t in reads.items() if k != "pve_get_lxc_config"})
    assert "MISS  'show the config" in out, "a read tool that is gone is still noticed on a read-only setup"
    one_change = {**reads, "pve_erase_lxc_container": T("pve", "pve_erase_lxc_container", "Delete a container.", False)}
    assert gate_eval_code(one_change)[0], "one change tool and no blocked name: everything may have been renamed"
    renamed = {**{k: t for k, t in {**PVE, **blocked}.items() if k != "pve_delete_lxc_container"}, "pve_erase_lxc_container": one_change["pve_erase_lxc_container"]}
    assert gate_eval_code(renamed)[0], "renamed on a full setup"
    assert gate_eval_code({**reads, **dict(list(blocked.items())[:3])})[0], "some of the blocked names"


# ------------------------------------------------------------------ 18, 19, 20. the bundled tool servers
def fake_http(module, fn):
    """Replace the HTTP helper of a tool server; returns the function that puts it back."""
    needs_sdk()
    real, module.http = module.http, fn
    return lambda: setattr(module, "http", real)


def test_a_long_docker_list_keeps_its_total():
    needs_sdk()
    back = fake_http(docker_mcp, lambda *_a, **_k: [{"Names": [f"/service-{i:03d}"], "Image": "registry.example.net/team/service:latest", "State": "running", "Status": "Up 3 days"} for i in range(80)])
    try:
        out = loop.compact(docker_mcp.docker_list_containers())
    finally:
        back()
    assert "TOTAL 80" in out and "running=80" in out and "SHOWING" in out and len(out) < loop.RESULT_CHARS + 200, out[-200:]


def test_a_long_download_says_it_is_still_running():
    needs_sdk()
    real = getattr(agent_common, "WAIT_S", None)
    agent_common.WAIT_S = 0.05
    try:
        for module, call in ((ollama_mcp, lambda: ollama_mcp.ollama_pull_model("m")), (ollama_mcp, lambda: ollama_mcp.ollama_load_model("m")), (docker_mcp, lambda: docker_mcp.docker_pull_image("web"))):
            back = fake_http(module, lambda *_a, **_k: time.sleep(0.5) or {})
            try:
                t0 = time.time()
                assert "STILL" in call() and time.time() - t0 < 0.4
            finally:
                back()
        agent_common.WAIT_S = 5

        def missing(*_a, **_k):
            raise RuntimeError("HTTP 404: no such model")
        back = fake_http(ollama_mcp, missing)
        try:
            ollama_mcp.ollama_pull_model("m")
            raise AssertionError("an error must reach the user")
        except Exception as e:  # noqa: BLE001
            assert "404" in str(e), e
        finally:
            back()
    finally:
        agent_common.WAIT_S = real


def test_docker_cpu_is_measured_now():
    needs_sdk()
    now, before = {"cpu_usage": {"total_usage": 1000}, "system_cpu_usage": 20_000, "online_cpus": 2}, {"cpu_usage": {"total_usage": 900}, "system_cpu_usage": 19_000}
    back = fake_http(docker_mcp, lambda _m, url, **_k: {"cpu_stats": now, "precpu_stats": {"cpu_usage": {"total_usage": 0}} if "one-shot=true" in url else before, "memory_stats": {}})
    try:
        assert json.loads(docker_mcp.docker_container_stats("web"))["cpu_percent"] == 20.0
    finally:
        back()


# ------------------------------------------------------------------ a slow computer: short results, and no lost answers
NOW = 1_798_830_000


def task(node, kind, hours_ago, status="OK", guest="", minutes=5):
    start = int(NOW - hours_ago * 3600)
    return {"upid": f"UPID:{node}:{start}:{kind}:{guest}:", "node": node, "type": kind, "id": guest, "user": "root@pam", "starttime": start,
            **({"endtime": start + minutes * 60, "status": status} if status else {})}


def lab_night():
    """Three nodes as on a real night: a backup each, package list updates, a guest that moved, and a lot of console noise."""
    nodes = {n: [task(n, "vncproxy", h / 8, guest="105") for h in range(1, 160)] + [task(n, "vzdump", 14), task(n, "aptupdate", 12), task(n, "vzdump", 14 + 24)] for n in ("pve1", "pve2", "pve3")}
    nodes["pve1"].append(task("pve1", "vzmigrate", 18, guest="100"))
    return nodes


MOVE_LOG = "2026-12-31 22:41:02 shutdown CT 100\n2026-12-31 22:41:09 starting migration of CT 100 to node 'pve3' (192.0.2.13)"      # Proxmox's own wording


def task_reg(nodes, log=MOVE_LOG, **extra):
    """A Proxmox with these task lists. `extra` holds answers for single nodes."""
    def answer(tool, args):
        if tool == "pve_list_nodes":
            return json.dumps([{"node": n, "status": "online"} for n in nodes])
        if tool == "pve_list_tasks":
            r = extra.get(args["node"]) or [t for t in nodes[args["node"]] if args.get("typefilter") in (None, t["type"])]
            return r if isinstance(r, tuple) else json.dumps(sorted(r, key=lambda t: -t["starttime"])[:args.get("limit", 50)])
        if tool == "pve_get_task_log":
            return log if isinstance(log, tuple) else json.dumps([{"n": i, "t": t} for i, t in enumerate(log.split("\n"), 1)])
        return "{}"
    lists = {"pve_get_task_log": T("pve", "pve_get_task_log", "Get the log of a task", props={"node": {"type": "string"}, "upid": {"type": "string"}}, required=["node", "upid"]), "pve_list_nodes": T("pve", "pve_list_nodes", "List all nodes"), "pve_list_tasks": T("pve", "pve_list_tasks", "List recent tasks on a node", props={"node": {"type": "string"}, "limit": {"type": "number"}}, required=["node"])}
    reg = reg_with({**PVE, **lists}, pve=answer)
    reg.add_recipes()
    return reg


def recent_tasks(reg, **args):
    from pve_assistant import recent
    real, recent.time = recent.time, types.SimpleNamespace(time=lambda: NOW)
    try:
        return asyncio.run(reg.call(recent.TOOL, args))
    finally:
        recent.time = real


def test_last_night_is_one_short_text_from_all_nodes():
    is_err, out = recent_tasks(task_reg(lab_night()))
    assert not is_err and len(out) < 1500, (len(out), out)
    assert "nodes pve1, pve2, pve3" in out and "FAILED: none" in out
    assert "container moved: 1, failed 0" in out and "guest 100" in out and "package list update: 3, failed 0" in out and "console opened: 477" in out, out
    last = out.split("LAST BACKUP RUN OF EACH NODE:\n")[1].split("\n")[:3]
    assert [l.split(" on ")[1] for l in last] == ["pve1: OK", "pve2: OK", "pve3: OK"], last
    assert "BACKUP RUNS IN THE LAST 7 DAYS: 6, failed: 0" in out


def test_a_move_names_both_nodes_or_says_that_one_is_not_known():
    """The task list has only the node a guest left. The model then made up the other one."""
    nodes = lab_night()
    _, out = recent_tasks(task_reg(nodes))
    assert "guest 100 from pve1 to pve3" in out, out
    for log in ((True, "HTTP 403: Permission check failed"), "no such line", MOVE_LOG.replace("pve3", "elsewhere")):
        _, out = recent_tasks(task_reg(nodes, log=log))
        assert "guest 100 from pve1 to a node I could not read" in out and "elsewhere" not in out, out
    nodes["pve2"].append(task("pve2", "qmigrate", 3, "migration aborted", guest="200"))
    _, out = recent_tasks(task_reg(nodes, log="starting migration of VM 200 to node 'pve1' (192.0.2.11)"))
    moved = next(l for l in out.split("\n") if l.startswith("- VM moved: 1"))
    assert moved.endswith("guest 200 from pve2 to pve1 FAILED"), moved


def test_a_failed_or_old_backup_and_a_silent_node_are_named():
    nodes = {"pve1": [task("pve1", "vzdump", 14, "job errors")], "pve2": [task("pve2", "vncproxy", h / 1000) for h in range(1, 700)] + [task("pve2", "vzdump", 40)], "pve3": [], "pve4": []}
    _, out = recent_tasks(task_reg(nodes, pve3=(True, "GET /nodes/pve3/tasks failed: 595 No route to host")))
    assert "FAILED: 1" in out and "job errors" in out and "upid UPID:pve1" in out, out
    assert "on pve2: OK" in out, "a backup older than the newest 500 tasks is still found"
    assert "pve2 had more tasks than I read" in out and "NOT READ: pve3" in out and out.count("NOT READ") == 1 and "pve4: none in its task list" in out, out


def test_no_tasks_is_not_reported_as_a_quiet_night():
    _, out = recent_tasks(task_reg({"pve1": []}))
    assert "does not prove that nothing ran" in out


def test_night_and_backup_questions_get_the_summary_not_the_raw_list():
    reg = task_reg(lab_night())
    g = gate(reg.tools)
    for q in ("what happened last night?", "which backups ran last?", "did last night's backup fail?", "when was the last backup?"):
        picked = g.select(q)[0]
        assert picked[0] == "pve_recent_tasks_and_backups" and len(picked) <= 2 and "pve_list_storage_content" not in picked, (q, picked)
    for q in ("is anything wrong right now?", "what tasks ran recently?", "are there backups of container 105?"):
        picked = g.select(q)[0]
        assert "pve_recent_tasks_and_backups" in picked and "pve_list_tasks" not in picked, (q, picked)
    assert "pve_list_storage_content" in g.select("are there backups of container 105?")[0], "the files of one guest are another question"
    assert reg.tools["pve_recent_tasks_and_backups"].read_only


def test_the_results_of_one_turn_share_one_limit():
    rows = json.dumps([{"name": f"guest{i}", "status": "running", "vmid": i, "type": "lxc", "node": "pve1", "cpu": 0.1, "mem": 2 ** 30} for i in range(200)])
    reg = reg_with(PVE, pve=lambda *_a: rows)
    seen, _ = ask(reg, "which guests are running?", [("pve_list_lxc_containers", {})] * 3)
    assert len(seen) == 3 and sum(map(len, seen)) < loop.RESULT_CHARS + 600, [len(s) for s in seen]
    assert all("TOTAL 200" in s and "running=200" in s for s in seen), "the totals stay exact"
    seen, _ = ask(reg, "which guests are running?", [("pve_list_lxc_containers", {})])
    assert len(seen[0]) > 3000, "one result alone keeps the whole limit"


def slow_model(question, reg, turns):
    """Like ask(), but the model answers `turns` and then is too slow."""
    agent = loop.Agent.__new__(loop.Agent)
    agent.reg, agent.gate, agent.system, agent.directory = reg, G.Gate(reg.tools), "", guests.Directory(types.SimpleNamespace(tools={}))
    agent.audit = audit.Audit(":memory:")
    agent.memory, agent.protected = memory.Memory(agent.audit.db), frozenset()
    if not hasattr(type(agent), "dry_run"):
        agent.dry_run = False
    agent._tr = types.SimpleNamespace(event=lambda *_a, **_k: None, tool_result=lambda r: r)
    turns = list(turns)

    def chat(*_a, **_k):
        if not turns:
            raise TimeoutError("timed out")
        return {"content": "", "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in turns.pop(0)]}, 1, 1
    real, loop.chat = loop.chat, chat
    try:
        return asyncio.run(agent._ask(question, "test", lambda _m: None, None)), agent
    finally:
        loop.chat = real


def test_a_slow_model_does_not_lose_what_the_tools_said():
    answer, agent = slow_model("shut down container 105", reg_with(PVE, pve=lambda *_a: "Shutdown started."), [[stop(105)]])
    assert "too slow" in answer and "Shutdown started." in answer and agent.last_outcome == "model-failed", answer
    try:
        slow_model("is media running?", reg_with(PVE, pve=lambda *_a: "x"), [])
    except TimeoutError:
        pass
    else:
        raise AssertionError("with nothing read there is no answer: the service must see the failure")


def test_the_answer_without_the_model_ends_at_a_whole_row():
    rows = json.dumps([{"name": f"guest-{i:03d}", "vmid": 100 + i, "status": "stopped", "node": "pve1", "type": "lxc"} for i in range(90)])
    answer, _ = slow_model("which guests are running?", reg_with(PVE, pve=lambda *_a: rows), [[("pve_list_cluster_resources", {})]])
    shown = [l for l in answer.split("\n") if l.startswith("- ")]
    assert len(shown) > 5 and all(l == shown[0].replace("guest-000", f"guest-{i:03d}").replace("vmid=100", f"vmid={100 + i}") for i, l in enumerate(shown)), shown[-1]
    assert f"SHOWING {len(shown)} OF 90" in answer, answer[-200:]
    text = "\n".join(f"- line {i:03d}" for i in range(100))
    cut = loop.compact(text, 605)
    assert cut.split("\n")[-2] == "- line 054" and "45 more lines not shown" in cut, cut[-60:]


def test_batch_goes_on_after_a_question_without_an_answer():
    needs_sdk()
    asked = []

    class FakeAgent:
        def __init__(self, _reg):
            pass

        async def refresh_protected(self):
            pass

        async def ask(self, q, **_kw):
            asked.append(q)
            if q == "one":
                raise TimeoutError("timed out")
            return "fine"

    class FakeRegistry:
        errors, tools = {}, {}

        async def start(self, only=None):
            return self

        async def close(self):
            pass

    old = loop.Agent, registry.Registry, sys.argv, sys.stdin
    loop.Agent, registry.Registry, sys.argv, sys.stdin = FakeAgent, FakeRegistry, ["x", "batch"], io.StringIO("one\ntwo\n")
    out = io.StringIO()
    try:
        import runpy
        with contextlib.redirect_stdout(out):
            runpy.run_module("pve_assistant", run_name="__main__")
    finally:
        loop.Agent, registry.Registry, sys.argv, sys.stdin = old
    assert asked == ["one", "two"] and "NOT ANSWERED: TimeoutError" in out.getvalue() and "fine" in out.getvalue(), (asked, out.getvalue())


def test_a_guessed_filter_becomes_the_right_one_or_none():
    tool = T("pve", "pve_list_storage_content", "", props={"node": {"type": "string"}, "storage": {"type": "string"}, "content": {"type": "string", "description": "Filter by content type"}})
    assert loop.typed(tool, {"node": "pve1", "content": "backups"})["content"] == "backup"
    assert "content" not in loop.typed(tool, {"node": "pve1", "content": "all"}), "no such type: show everything"
    assert loop.typed(tool, {"node": "pve1", "content": "iso"})["content"] == "iso"
    assert "backup" in G.slim("x", tool)["function"]["parameters"]["properties"]["content"]["enum"], "the model is told the values"


def test_a_node_reads_in_plain_units():
    out = loop.compact(json.dumps({"cpuinfo": {"cpus": 4, "cores": 2, "sockets": 1, "model": "Some CPU"}, "memory": {"total": 16 * 2 ** 30, "free": 2 ** 29, "used": 15 * 2 ** 30}, "uptime": 5}))
    assert "4 logical CPUs (1 socket(s) with 2 cores each), Some CPU" in out and '"free":"512 MiB"' in out and '"used":"15.0 GiB"' in out, out


def test_a_timeout_hangs_up_on_the_model():
    """An abandoned request must not keep the model busy: the connection is closed, which is what stops Ollama."""
    import socket, threading
    srv, hung_up = socket.create_server(("127.0.0.1", 0)), []

    def serve():
        c, _ = srv.accept()
        c.settimeout(5)
        try:
            while c.recv(65536):
                pass
            hung_up.append(True)
        except OSError:
            pass
        c.close()
    t = threading.Thread(target=serve, daemon=True)
    t.start()
    real, loop.OLLAMA = loop.OLLAMA, f"http://127.0.0.1:{srv.getsockname()[1]}"
    try:
        loop.chat([], None, timeout=0.3)
        raise AssertionError("no timeout")
    except OSError:
        pass
    finally:
        loop.OLLAMA = real
    t.join(5)
    srv.close()
    assert hung_up == [True]
