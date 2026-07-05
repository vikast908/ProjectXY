"""ProjectXY Windows actuators exposed as an MCP (stdio) server — the seam that lets
the Hermes brain call OUR Windows actions alongside its own (design: overlay-on-Hermes;
nothing of ours removed). MCP stdio = newline-delimited JSON-RPC 2.0.

Hermes (the MCP host) spawns this and gets tools: capture_screen (UIA + OCR),
press_media_key (play/pause/volume — the reliable "play the video on screen" path),
press_keys, type_text, click_element. Runs as its own process, so desktop actions use
our hardened Windows path directly.

Enable via config.HERMES_MCP_SERVERS (handed to Hermes at ACP session/new):
  {"name": "projectxy", "command": r"...\\.venv312\\Scripts\\python.exe",
   "args": ["-m", "core.mcp_actuators"]}

Run standalone to smoke-test:  python -m core.mcp_actuators   (then pipe JSON-RPC lines)
"""
from __future__ import annotations

import json
import sys

PROTOCOL = "2024-11-05"
_last_elements: dict = {}


def _dpi_aware() -> None:
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


_TOOLS = [
    {"name": "capture_screen",
     "description": "Look at the user's Windows screen: foreground UI elements (with ids to click) + on-screen OCR text. Read-only. Call before click_element.",
     "inputSchema": {"type": "object", "properties": {"query": {"type": "string", "description": "what you're looking for (optional)"}}}},
    {"name": "press_media_key",
     "description": "Play/pause/stop/seek or change volume of whatever media is on screen (YouTube, video, music) — controls the focused player directly in one step. Use for 'play the video'.",
     "inputSchema": {"type": "object",
                     "properties": {"key": {"type": "string",
                                            "enum": ["playpause", "stop", "nexttrack", "prevtrack",
                                                     "volumeup", "volumedown", "volumemute"]}},
                     "required": ["key"]}},
    {"name": "press_keys",
     "description": "Press a key or chord in the focused window, e.g. 'ctrl+s', 'enter', 'alt+tab'.",
     "inputSchema": {"type": "object", "properties": {"keys": {"type": "string"}}, "required": ["keys"]}},
    {"name": "type_text",
     "description": "Type text into the currently focused field on the Windows desktop.",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "click_element",
     "description": "Click a UI element by the id from the latest capture_screen.",
     "inputSchema": {"type": "object", "properties": {"element_id": {"type": "integer"}}, "required": ["element_id"]}},
]


def _capture_screen(args: dict) -> str:
    from core.perception import capture
    cap = capture.capture(str(args.get("query") or ""), False, True)
    global _last_elements
    _last_elements = {e["id"]: e for e in cap.get("elements", [])}
    try:
        capture.finish_ocr(cap)
    except Exception:
        pass
    text = capture.elements_summary(cap.get("elements", []))
    if cap.get("ocr"):
        text += "\n\nOn-screen text (OCR):\n" + cap["ocr"]
    if cap.get("browser"):
        text = ("NOTE: focused window is a browser — this is only the browser frame. For a video "
                "already playing, use press_media_key 'playpause'.\n\n") + text
    return text or "(no accessible elements found)"


def _press_media_key(args: dict) -> str:
    from core.actions import desktop
    key = str(args.get("key") or "playpause")
    desktop.press_keys(key)
    return f"pressed media key: {key}"


def _press_keys(args: dict) -> str:
    from core.actions import desktop
    keys = str(args.get("keys") or "")
    desktop.press_keys(keys)
    return f"pressed {keys}"


def _type_text(args: dict) -> str:
    from core.actions import desktop
    desktop.type_text(str(args.get("text") or ""))
    return "typed"


def _click_element(args: dict) -> str:
    from core.actions import desktop
    el = _last_elements.get(int(args.get("element_id", -1)))
    if not el:
        return "[no such element id — run capture_screen first]"
    l, t, r, b = el["bbox"]
    desktop.click_at((l + r) // 2, (t + b) // 2)
    return f"clicked element #{args.get('element_id')} ({el.get('name', '')[:40]})"


_HANDLERS = {
    "capture_screen": _capture_screen,
    "press_media_key": _press_media_key,
    "press_keys": _press_keys,
    "type_text": _type_text,
    "click_element": _click_element,
}


def _send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def _result(mid, result) -> None:
    _send({"jsonrpc": "2.0", "id": mid, "result": result})


def main() -> None:
    _dpi_aware()
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdin.reconfigure(encoding="utf-8")
    except Exception:
        pass
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        method, mid = msg.get("method"), msg.get("id")
        if method == "initialize":
            _result(mid, {"protocolVersion": PROTOCOL,
                          "capabilities": {"tools": {}},
                          "serverInfo": {"name": "projectxy-actuators", "version": "0.1"}})
        elif method == "notifications/initialized":
            pass  # notification, no response
        elif method == "ping":
            _result(mid, {})
        elif method == "tools/list":
            _result(mid, {"tools": _TOOLS})
        elif method == "tools/call":
            params = msg.get("params") or {}
            name = params.get("name")
            handler = _HANDLERS.get(name)
            if handler is None:
                _result(mid, {"content": [{"type": "text", "text": f"[unknown tool: {name}]"}],
                              "isError": True})
                continue
            try:
                out = handler(params.get("arguments") or {})
                _result(mid, {"content": [{"type": "text", "text": str(out)}]})
            except Exception as e:
                _result(mid, {"content": [{"type": "text", "text": f"[error: {type(e).__name__}: {e}]"}],
                              "isError": True})
        elif mid is not None:
            _send({"jsonrpc": "2.0", "id": mid,
                   "error": {"code": -32601, "message": f"method not found: {method}"}})


if __name__ == "__main__":
    main()
