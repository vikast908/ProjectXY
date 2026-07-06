"""Safety layer (design.md §9): kill switch, destructive-action confirmation,
and shadow-mode preview. Every action passes through `guarded`.

`app` must provide:
  - kill_event: asyncio.Event
  - shadow_mode: bool
  - async request_confirm(question: str, danger: bool) -> bool
  - async preview(desc: str) -> bool          # returns False if canceled
  - memory.log_action(tool, args, status, result)
"""
from __future__ import annotations

import asyncio
import json
from typing import Callable

from core import config, trace


class KillSignal(Exception):
    """Raised to abort the current turn when the kill switch fires."""


def is_destructive(tool_name: str, args: dict) -> bool:
    if tool_name in config.DESTRUCTIVE_TOOLS:
        return True
    blob = json.dumps(args, ensure_ascii=False).lower()
    return any(marker in blob for marker in config.DESTRUCTIVE_MARKERS)


def describe(tool_name: str, args: dict) -> str:
    """Human-readable one-liner for the action feed / confirm dialog."""
    a = args or {}
    match tool_name:
        case "capture_screen":
            return "Look at the screen"
        case "click_element":
            return f"Click element #{a.get('element_id', '?')}"
        case "click_target":
            return f"Click: {a.get('description')}"
        case "click_at":
            return f"Click at ({a.get('x')}, {a.get('y')})"
        case "type_text":
            t = str(a.get("text", ""))
            return f"Type: {t[:60]}{'…' if len(t) > 60 else ''}"
        case "press_keys":
            return f"Press {a.get('keys')}"
        case "scroll":
            return f"Scroll {a.get('direction')} {a.get('amount', '')}".strip()
        case "open_app":
            return f"Open app: {a.get('name')}"
        case "run_shell":
            return f"Run shell: {a.get('command')}"
        case "ask_user":
            return f"Ask: {a.get('question')}"
        case _:
            return f"{tool_name}({a})"


async def guarded(
    app,
    tool_name: str,
    args: dict,
    runner: Callable[[], str],
) -> str:
    """Run an action under safety rules. `runner` is the actual side-effecting
    (synchronous) call; it is offloaded to a worker thread."""
    if app.kill_event.is_set():
        raise KillSignal()

    desc = describe(tool_name, args)

    if is_destructive(tool_name, args):
        # "allow" mode (Settings → Permissions, default): destructive actions run without a
        # confirm prompt — the kill switch and spoken "stop" remain the brakes. "ask" mode
        # keeps the design §9 per-action confirmation.
        if getattr(app, "permission_mode", config.PERMISSION_MODE) == "ask":
            allowed = await app.request_confirm(desc, danger=True)
            if not allowed:
                app.memory.log_action(tool_name, json.dumps(args), "denied")
                return f"[DENIED by user] {desc}"
        else:
            trace.event("permission_auto_allow", tool=tool_name, desc=desc[:80])
    elif app.shadow_mode:
        proceed = await app.preview(desc)
        if not proceed:
            app.memory.log_action(tool_name, json.dumps(args), "canceled")
            return f"[CANCELED by user] {desc}"

    if app.kill_event.is_set():
        raise KillSignal()

    try:
        result = await asyncio.to_thread(runner)
        app.memory.log_action(tool_name, json.dumps(args), "done", str(result))
        return str(result)
    except Exception as e:  # never let a tool crash the turn
        app.memory.log_action(tool_name, json.dumps(args), "error", str(e))
        return f"[ERROR running {tool_name}: {e}]"
