"""Authenticate a short-lived health probe without fetching user data."""
import asyncio
import json
from pathlib import Path
import sys

import websockets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.gateway import ENDPOINT, login


async def probe():
    endpoint = json.loads(ENDPOINT.read_text())
    async with websockets.connect(f"ws://127.0.0.1:{endpoint['port']}",
                                  open_timeout=2, close_timeout=1) as ws:
        await login(ws, endpoint, health=True)


if __name__ == "__main__":
    try:
        asyncio.run(asyncio.wait_for(probe(), 4))
    except Exception:
        sys.exit(1)
