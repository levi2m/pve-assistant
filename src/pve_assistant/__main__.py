import asyncio
import json
import sys

from .config import SERVERS
from .gate import Gate
from .guests import Directory
from .loop import Agent
from .registry import Registry


async def main():
    cmd, rest = sys.argv[1], sys.argv[2:]
    if cmd == "serve":
        from .service import serve
        return await serve()
    reg = await Registry().start()
    try:
        if reg.errors:
            print("server errors:", json.dumps(reg.errors))
        if cmd == "tools":      # gate only, no model: python -m pve_assistant tools "question"
            gate = Gate(reg.tools, configured=SERVERS)
            gate.guests = await Directory(reg).refresh()
            picked, hinted, action = gate.select(" ".join(rest))
            print(hinted, "action" if action else "read-only", picked)
        elif cmd == "ask":
            agent = Agent(reg)
            await agent.refresh_protected()
            print("\nANSWER:", await agent.ask(" ".join(rest)))
        elif cmd == "batch":    # questions on stdin, one per line, one process
            import time
            agent = Agent(reg)
            await agent.refresh_protected()
            for q in [l.strip() for l in sys.stdin if l.strip()]:
                t = time.time()
                print(f"\n=== {q}")
                try:
                    a = await agent.ask(q, trace=lambda m: print("   ", m))
                except Exception as e:  # noqa: BLE001  one lost question must not take the rest with it
                    a = f"NOT ANSWERED: {type(e).__name__}: {e}"
                print(f"--> ({time.time() - t:.0f}s) {a}")
        elif cmd == "answer-eval":
            from .answer_eval import run as arun
            await arun(reg, rest or ["qwen3.5:4b"])
        elif cmd == "gate-eval":
            from .gate_eval import run
            run(reg)
    finally:
        await reg.close()

asyncio.run(main())
