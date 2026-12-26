"""Offline core + WebSocket test. Add --live to send a question to OpenRouter."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import websockets  # noqa: E402

async def fake_overlay(question, path):
    from core.gateway import login
    endpoint = json.loads(path.read_text())
    async with websockets.connect(f"ws://127.0.0.1:{endpoint['port']}") as ws:
        await login(ws, endpoint)
        done = asyncio.Event()

        async def reader():
            async for raw in ws:
                m = json.loads(raw)
                t = m.get("type")
                if t == "capabilities":
                    print("[caps]", {k: v for k, v in m.items() if k != "type"})
                elif t == "state":
                    print("[state]", m["state"])
                elif t == "transcript":
                    print(f"[{m['role']}] {m['text']}")
                elif t == "assistant_delta":
                    sys.stdout.write(m["text"]); sys.stdout.flush()
                elif t == "action":
                    print(f"\n[action] {m.get('status')}: {m.get('desc')}")
                elif t == "answer":
                    print("\n[answer complete]")
                    done.set()

        rtask = asyncio.create_task(reader())
        await asyncio.sleep(0.3)
        print(f"\n>>> {question}\n")
        await ws.send(json.dumps({"type": "text", "text": question}))
        try:
            await asyncio.wait_for(done.wait(), timeout=90)
        finally:
            rtask.cancel()
            await asyncio.gather(rtask, return_exceptions=True)


async def main():
    from scratch_core import scratch_core
    args = [arg for arg in sys.argv[1:] if arg != "--live"]
    async with scratch_core(live="--live" in sys.argv) as path:
        await fake_overlay(args[0] if args else "Who are you?", path)


if __name__ == "__main__":
    asyncio.run(main())
