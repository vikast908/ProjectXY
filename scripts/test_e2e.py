"""Headless end-to-end test of the agent loop over the WS protocol (no mic/GUI).

Starts the core in-process, connects as a fake overlay, sends a typed question,
and prints the streamed reply — exercising brain + WS + state transitions against
the live model. Run:  python scripts/test_e2e.py "your question"
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import websockets  # noqa: E402

from core import config  # noqa: E402
from core.main import App  # noqa: E402


async def fake_overlay(question: str):
    uri = f"ws://{config.WS_HOST}:{config.WS_PORT}"
    async with websockets.connect(uri) as ws:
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
        except asyncio.TimeoutError:
            print("\n[timeout]")
        rtask.cancel()


async def main():
    q = sys.argv[1] if len(sys.argv) > 1 else \
        "In one sentence, who are you and what can you help with?"
    app = App()
    server = asyncio.create_task(app.run())
    await asyncio.sleep(1.0)          # let the WS server bind
    await fake_overlay(q)
    await asyncio.sleep(0.2)
    server.cancel()
    try:
        await server
    except asyncio.CancelledError:
        pass


if __name__ == "__main__":
    asyncio.run(main())
