"""Hermes brain over ACP (prototype — design: ProjectXY overlay as a thin voice
client of Hermes Agent).

Drives a persistent `hermes acp` subprocess (Agent Client Protocol — newline-delimited
JSON-RPC over stdio) and exposes the SAME surface the local Brain does, so the core's
turn plumbing is unchanged:

    brain = HermesBrain(app)
    answer = await brain.run_turn(user_text)   # streams deltas -> app.on_assistant_delta

Hermes owns the model loop, tools, memory, and skills; ProjectXY contributes voice
(STT/Kokoro) + the ambient overlay, and (later) its Windows actuators as an MCP server
passed via `session/new` mcpServers. Reversible: `app.hermes_mode` toggles this vs the
local Brain; nothing here touches the local path.

Safety: server-initiated permission/file requests are DENIED by default (no unattended
desktop/email actions from a misheard command). Set HERMES_AUTO_APPROVE=1 to auto-allow
while you watch — production should route these to the visual+spoken confirm (design §9).
"""
from __future__ import annotations

import json
import subprocess
import threading
import time

from core import config, trace


class HermesBrain:
    def __init__(self, app):
        self.app = app
        self._proc: subprocess.Popen | None = None
        self._sid: str | None = None
        self._id = 0
        self._pending: dict[int, dict] = {}
        self._events: dict[int, threading.Event] = {}
        self._wlock = threading.Lock()
        self._start_lock = threading.Lock()
        self._cur_text: list[str] = []       # current turn's streamed assistant text
        self._queued_ack = False             # Hermes replied "Queued …" (a prior turn is running)
        self._stderr_tail: list[str] = []
        self._alive = False

    # --- availability --------------------------------------------------------
    def available(self) -> bool:
        # Require a live session id, not just a spawned process — otherwise a turn can
        # fire session/prompt with sessionId=None while start() is still initializing.
        return (self._proc is not None and self._proc.poll() is None and bool(self._sid))

    # --- lifecycle (blocking; call via asyncio.to_thread) --------------------
    def start(self) -> bool:
        """Spawn + initialize + open a session. Idempotent; safe to call at boot to warm."""
        with self._start_lock:
            if self.available():
                return True
            try:
                self._proc = subprocess.Popen(
                    [config.HERMES_ACP_CMD, "acp"],
                    cwd=config.HERMES_ACP_CWD,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", bufsize=1,
                )
            except Exception as e:
                trace.error("hermes_start", e)
                self._alive = False
                return False
            self._alive = True
            threading.Thread(target=self._reader, daemon=True).start()
            threading.Thread(target=self._drain_stderr, daemon=True).start()
            try:
                self._rpc("initialize", {
                    "protocolVersion": 1,
                    "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}},
                    "clientInfo": {"name": "projectxy", "version": "0.1"},
                }, timeout=60)
                sess = self._rpc("session/new",
                                 {"cwd": config.HERMES_ACP_CWD, "mcpServers": config.HERMES_MCP_SERVERS if self.app.enable_actions and self.app.permission_mode == "allow" and not self.app.shadow_mode else []},
                                 timeout=60)
                self._sid = sess.get("sessionId") or sess.get("session_id")
                if not self._sid:
                    trace.event("hermes_no_session", result=str(sess)[:200])
                    self.stop()
                    return False
                trace.event("hermes_session", sid=self._sid)
                config.dlog(f"[hermes] ACP session ready: {self._sid}")
                return True
            except Exception as e:
                trace.error("hermes_init", e)
                self.stop()
                return False

    def stop(self) -> None:
        self._alive = False
        if self._proc is not None:
            try:
                self._proc.terminate()
            except Exception:
                pass
        self._proc = None
        self._sid = None

    def _hard_reset(self) -> bool:
        """Respawn the ACP session. A `session/cancel` does NOT reliably unwind a turn that
        is deep in tool calls (observed: it stays 'running', so every later prompt queues
        forever). Killing + re-initializing the subprocess is the dependable way out. Blocking;
        call via asyncio.to_thread. Returns True if a fresh session came up."""
        trace.event("hermes_hard_reset")
        config.dlog("[hermes] hard-reset: respawning ACP session")
        try:
            self.stop()
        except Exception:
            pass
        return self.start()

    # --- transport -----------------------------------------------------------
    def _send(self, obj: dict) -> None:
        with self._wlock:
            if self._proc and self._proc.stdin:
                self._proc.stdin.write(json.dumps(obj) + "\n")
                self._proc.stdin.flush()

    def _rpc(self, method: str, params: dict, timeout: float = 180) -> dict:
        with self._wlock:
            self._id += 1
            mid = self._id
        ev = threading.Event()
        self._events[mid] = ev
        self._send({"jsonrpc": "2.0", "id": mid, "method": method, "params": params})
        if not ev.wait(timeout):
            self._events.pop(mid, None)
            raise TimeoutError(f"hermes {method} timed out after {timeout}s")
        msg = self._pending.pop(mid, {})
        self._events.pop(mid, None)
        if "error" in msg:
            raise RuntimeError(f"hermes {method} error: {msg['error']}")
        return msg.get("result") or {}

    def _drain_stderr(self) -> None:
        proc = self._proc
        if not proc or not proc.stderr:
            return
        for line in proc.stderr:
            self._stderr_tail.append(line.rstrip())
            if len(self._stderr_tail) > 60:
                self._stderr_tail.pop(0)

    def _reader(self) -> None:
        proc = self._proc
        if not proc or not proc.stdout:
            return
        for line in proc.stdout:
            if proc is not self._proc:
                return
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                continue
            mid, method = msg.get("id"), msg.get("method")
            if method == "session/update":
                self._on_update((msg.get("params") or {}).get("update") or {})
            elif method is not None and mid is not None:
                self._on_server_request(mid, method, msg.get("params") or {})
            elif mid is not None:
                self._pending[mid] = msg
                ev = self._events.get(mid)
                if ev:
                    ev.set()
        # stdout closed → process gone. Only clear shared state if we're still the current
        # proc — a _hard_reset() may have already swapped in a fresh proc + session, and the
        # dying old reader must not stomp the new session id to None.
        if self._proc is proc or self._proc is None:
            self._alive = False
            self._sid = None
        config.dlog("[hermes] ACP process ended")

    # --- streaming updates ---------------------------------------------------
    def _on_update(self, update: dict) -> None:
        kind = str(update.get("sessionUpdate") or "")
        if kind == "agent_message_chunk":
            content = update.get("content") or {}
            text = content.get("text") if isinstance(content, dict) else ""
            if not text:
                return
            self._cur_text.append(text)
            # "Queued for the next turn. (N queued)" is Hermes's busy-ack, not an answer —
            # never speak or show it (else a stuck turn spams the panel + voice).
            if "".join(self._cur_text).lstrip().lower().startswith("queued for the next turn"):
                self._queued_ack = True
                return
            if self._queued_ack:
                return
            turn_id = getattr(self, "_turn_id", None)
            if turn_id is not None:
                self.app.loop.call_soon_threadsafe(self.app.on_assistant_delta, text, turn_id)  # → TTS + overlay
        elif kind in ("tool_call", "tool_call_update"):
            title = update.get("title") or update.get("kind") or "working"
            status = update.get("status") or "running"
            call_id = update.get("toolCallId") or update.get("id")
            turn_id = getattr(self, "_turn_id", None)
            self.app.loop.call_soon_threadsafe(self._schedule_action, str(title)[:60], str(status), call_id, turn_id)

    def _schedule_action(self, title: str, status: str, call_id=None, turn_id=None) -> None:
        # Runs on the loop thread; surface Hermes tool activity in the overlay feed.
        if turn_id is not None and turn_id != getattr(self.app, "turn_id", None):
            return
        tool_ids = getattr(self, "_tool_ids", None)
        action_id = None
        if call_id is not None and isinstance(tool_ids, dict):
            action_id = tool_ids.get(call_id)
            if action_id is None:
                next_id = getattr(self.app, "next_action_id", None)
                action_id = next_id() if callable(next_id) else None
                if action_id is not None:
                    tool_ids[call_id] = action_id
        elif status in ("running", "pending"):
            self.app.action_seq += 1
        self.app._spawn(self.app.emit_action("hermes", status, title, action_id=action_id))

    # --- server-initiated requests (permission / fs) -------------------------
    def _on_server_request(self, mid, method: str, params: dict) -> None:
        if method == "session/request_permission":
            # Handle in a worker thread so the reader keeps streaming while the user decides.
            threading.Thread(target=self._handle_permission, args=(mid, params), daemon=True).start()
        else:
            # fs/read_text_file, fs/write_text_file, etc. — decline in the prototype.
            self._send({"jsonrpc": "2.0", "id": mid,
                        "error": {"code": -32601, "message": "not supported by projectxy client"}})

    def _handle_permission(self, mid, params: dict) -> None:
        """Route Hermes's tool-approval request to ProjectXY's confirm dialog (visual +
        spoken, design §9). Only one-time grants are supported."""
        import asyncio
        tc = params.get("toolCall") or {}
        desc = tc.get("title") or tc.get("kind") or "run an action"
        allow_id = next((o.get("optionId") for o in (params.get("options") or [])
                         if o.get("kind") == "allow_once"), None)
        allowed = False
        from core.actions.permissions import authorize
        if self.app.enable_actions and self.app._turn_busy():
            try:
                fut = asyncio.run_coroutine_threadsafe(
                    authorize(self.app, "hermes", {}, f"Allow Hermes to {desc}?", risky=True),
                    self.app.loop)
                allowed = fut.result(timeout=130) is None and self.app.enable_actions
            except Exception as e:
                trace.error("hermes_permission", e)
        trace.event("hermes_permission", desc=str(desc)[:80], allowed=allowed)
        outcome = ({"outcome": "selected", "optionId": allow_id}
                   if (allowed and allow_id) else {"outcome": "cancelled"})
        self._send({"jsonrpc": "2.0", "id": mid, "result": {"outcome": outcome}})

    # --- the turn (mirrors Brain.run_turn) -----------------------------------
    async def run_turn(self, user_text: str) -> str:
        """Wrap the Hermes turn in one Langfuse trace (no-op when tracing is off) so the same
        evaluators that score the local brain also score Hermes answers. Hermes runs its model
        loop in an external process, so no generations nest here — but the trace carries the
        user's message in + final answer out, which is exactly what the judges read. Named
        'brain-turn' + tagged 'hermes' so it matches the existing evaluator filters."""
        from core import telemetry
        with telemetry.turn_span("brain-turn", user_text=user_text,
                                 session_id=getattr(self.app, "session_id", None),
                                 tags=["hermes"]) as span:
            answer = await self._run_turn(user_text)
            telemetry.set_output(span, answer)
            return answer

    async def _run_turn(self, user_text: str) -> str:
        import asyncio
        if not self.available():
            ok = await asyncio.to_thread(self.start)
            if not ok:
                return "[Hermes is unavailable — check the hermes install or switch off Hermes mode]"
        self._turn_id = getattr(self.app, "turn_id", None)
        self._tool_ids = {}
        try:
            for attempt in range(2):
                self._cur_text = []
                self._queued_ack = False
                try:
                    await asyncio.to_thread(
                        self._rpc, "session/prompt",
                        {"sessionId": self._sid, "prompt": [{"type": "text", "text": user_text}]},
                        config.HERMES_TURN_TIMEOUT,
                    )
                except Exception as e:
                    trace.event("hermes_prompt_err", err=str(e)[:300], stderr=self._stderr_tail[-20:])
                    # Timeout / transport error leaves Hermes stuck 'running' → everything after
                    # queues forever, and session/cancel doesn't reliably unwind a deep turn. So
                    # HARD-RESET (respawn) — the next turn starts clean. Don't retry a heavy prompt
                    # that just timed out; surface the error and move on.
                    await asyncio.to_thread(self._hard_reset)
                    await self.app.finish_speaking()
                    return f"[Hermes error: {e}]"
                if not self._queued_ack:
                    break
                # Our prompt queued behind a still-running / stuck turn. cancel() first (cheap); if
                # the retry ALSO queues, the session is wedged, so respawn it before trying again —
                # the user's request then runs on a clean session instead of piling up "(N queued)".
                trace.event("hermes_queued_cancel", attempt=attempt)
                config.dlog("[hermes] prompt queued; cancelling + resetting, then retrying")
                self.cancel()
                await asyncio.to_thread(self._hard_reset)
            await self.app.finish_speaking()
            if self._queued_ack:
                return ""     # still queued after a reset+retry — stay silent, never surface the ack
            return "".join(self._cur_text).strip()
        finally:
            self._turn_id = None

    def cancel(self) -> None:
        """Barge-in: tell Hermes to stop the current turn."""
        self._turn_id = None
        if self._sid:
            try:
                self._send({"jsonrpc": "2.0", "method": "session/cancel",
                            "params": {"sessionId": self._sid}})
            except Exception:
                pass
