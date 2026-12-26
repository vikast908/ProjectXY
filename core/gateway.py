"""Local, per-run credentials. Endpoint metadata is private to the user's profile."""
import asyncio
import json
import os
import secrets
from collections import OrderedDict

from core import config

ENDPOINT = config.DATA_DIR / "core-endpoint.json"
VERSION = 1


class Gateway:
    def __init__(self):
        self.token = secrets.token_urlsafe(32)
        self.instance = secrets.token_hex(12)
        self.responses = OrderedDict()
        self.lock = asyncio.Lock()

    def publish(self, server):
        port = server.sockets[0].getsockname()[1]
        config.save_json(ENDPOINT, {"port": port, "pid": os.getpid(), "token": self.token,
                                    "instance": self.instance, "version": VERSION})

    async def authenticate(self, ws):
        try:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 4))
            if (isinstance(msg, dict) and msg.get("type") == "hello"
                    and msg.get("version") == VERSION
                    and isinstance(msg.get("token"), str)
                    and secrets.compare_digest(msg["token"], self.token)):
                await ws.send(json.dumps({"type": "welcome", "instance": self.instance}))
                return not msg.get("health", False)
        except (ValueError, TypeError, TimeoutError):
            pass
        await ws.close(code=1008, reason="Authentication required")
        return False

    async def dispatch(self, app, ws, cmd):
        if not isinstance(cmd, dict) or not isinstance(cmd.get("type"), str):
            return
        rid = cmd.get("requestId")
        if rid is not None and (not isinstance(rid, str) or not 0 < len(rid) <= 80):
            return
        async with self.lock:
            if rid and rid in self.responses:
                await app._send(ws, self.responses[rid])
                return
            result = {"type": "ack", "requestId": rid, "ok": True}
            durable = rid and cmd["type"] in {"text", "delete_session", "delete_fact", "delete_lesson"}
            reserved = False
            try:
                if durable:
                    reserved = app.memory.reserve_request(rid)
                    if not reserved:
                        raise ValueError("Already submitted. Check the result before retrying.")
                if cmd["type"] == "ping":
                    await app._send(ws, {"type": "pong", "instance": self.instance})
                    return
                await app._handle_msg(cmd, ws)
            except ValueError as exc:
                result.update(ok=False, error=str(exc)[:160])
                if cmd["type"].startswith("set_"):
                    try:
                        await app.emit_config()
                        if cmd["type"] == "set_orb":
                            await app.emit({"type": "orb", "value": app.orb_design})
                        elif cmd["type"] == "set_orb_color":
                            await app.emit({"type": "orb_color", "value": app.orb_color})
                        elif cmd["type"] == "set_memory":
                            await app.emit({"type": "memory_state", "on": app.memory_on})
                    except Exception:
                        pass
            except Exception:
                result.update(ok=False, error="Could not apply this change. Please retry.")
            if reserved:
                try:
                    app.memory.finish_request(rid, result["ok"])
                except Exception:
                    result.update(ok=False, error="Outcome uncertain. Check before retrying.")
            if rid:
                self.responses[rid] = result
                if len(self.responses) > 512:
                    self.responses.popitem(last=False)
            if rid or not result["ok"]:
                await app._send(ws, result)


async def login(ws, endpoint, *, health=False):
    await ws.send(json.dumps({"type": "hello", "version": VERSION, "token": endpoint["token"], "health": health}))
    welcome = json.loads(await asyncio.wait_for(ws.recv(), 5))
    if welcome.get("type") != "welcome" or welcome.get("instance") != endpoint["instance"]:
        raise ConnectionError("Unexpected core")
