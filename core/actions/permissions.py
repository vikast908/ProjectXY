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
        case "clipboard_set":
            return "Replace clipboard text"
        case "ask_user":
            return f"Ask: {a.get('question')}"
        case _:
            return f"{tool_name}({a})"


async def authorize(app, tool_name, args, desc, *, risky=False):
    """Return a refusal message, or None when the effect is permitted."""
    if app.kill_event.is_set():
        raise KillSignal()
    if not app.enable_actions:
        return "[DENIED: control is disabled]"
    if (risky or is_destructive(tool_name, args)) and app.permission_mode != "allow":
        if not await app.request_confirm(desc, danger=True):
            return f"[DENIED by user] {desc}"
    elif app.shadow_mode and not await app.preview(desc):
        return f"[CANCELED by user] {desc}"
    if app.kill_event.is_set():
        raise KillSignal()
    if not app.enable_actions:
        return "[DENIED: control was disabled]"
    return None


async def guarded(app, tool_name: str, args: dict, runner: Callable[[], str]) -> str:
    desc = describe(tool_name, args)
    next_id = getattr(app, "next_action_id", None)
    action_id = next_id() if callable(next_id) else None
    async def emit_step(status: str, text: str):
        try:
            await app.emit_action(tool_name, status, text, action_id=action_id)
        except TypeError:
            await app.emit_action(tool_name, status, text)

    refusal = await authorize(app, tool_name, args, desc)
    if refusal:
        status = "denied" if refusal.startswith("[DENIED") else "canceled"
        app.memory.log_action(tool_name, "{}", status)
        await emit_step(status, desc)
        return refusal
    await emit_step("running", desc)
    if app.kill_event.is_set() or not app.enable_actions:
        await emit_step("canceled", f"Canceled: {desc}")
        raise KillSignal()
    try:
        result = await asyncio.to_thread(runner)
        app.memory.log_action(tool_name, json.dumps(args), "done", str(result))
        await emit_step("done", desc)
        return str(result)
    except asyncio.CancelledError:
        app.memory.log_action(tool_name, "{}", "unknown")
        await emit_step("unknown", "Stopped further steps. Check the last action.")
        raise
    except Exception as e:  # never let a tool crash the turn
        app.memory.log_action(tool_name, json.dumps(args), "error", str(e))
        await emit_step("error", desc)
        return f"[ERROR running {tool_name}: {e}]"
