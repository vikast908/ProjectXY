"""Send a typed message to an ALREADY-RUNNING core — for testing the live overlay
without a mic. The core broadcasts to every connected client, so the running
overlay will visibly react. Usage: python scripts/inject.py "your message"
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import websockets  # noqa: E402

from core.gateway import ENDPOINT, login  # noqa: E402


async def main():
    q = sys.argv[1] if len(sys.argv) > 1 else \
        "Introduce yourself in two short sentences and suggest one thing I could ask you to do."
    endpoint = json.loads(ENDPOINT.read_text())
    uri = f"ws://127.0.0.1:{endpoint['port']}"
    async with websockets.connect(uri) as ws:
        await login(ws, endpoint)
        await ws.send(json.dumps({"type": "text", "text": q}))
        try:
            while True:
                m = json.loads(await asyncio.wait_for(ws.recv(), timeout=60))
                t = m.get("type")
                if t == "transcript":
                    print(f"[{m['role']}] {m['text']}")
                elif t == "assistant_delta":
                    sys.stdout.write(m["text"]); sys.stdout.flush()
                elif t == "answer":
                    print("\n[done]")
                    break
        except asyncio.TimeoutError:
            print("\n[timeout]")


if __name__ == "__main__":
    asyncio.run(main())
