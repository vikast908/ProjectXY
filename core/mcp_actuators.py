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
import os
import sys
import threading
import time

try:
    import numpy as np
except Exception:  # numpy is a core dep, but degrade to the uncached path if absent
    np = None

PROTOCOL = "2024-11-05"
_last_elements: dict = {}

# --- Speculative Perception Cache (experimental — design §0 2026-07-05 SPC entry) ---
# Desktop tasks call capture_screen many times, serially, while the model waits — and the
# screen is often UNCHANGED between steps (verify-after-act) or changes only after an action.
# Recomputing the full UIA walk + OCR each time is the dominant cost. Two ideas:
#   (1) perceptual-hash validation — a ~10ms downscaled screen signature; if it matches a
#       recent capture, the screen is unchanged → return that capture instantly (never stale:
#       the signature is re-checked live on every call). Element ids/bboxes stay valid because
#       an identical signature means an identical screen.
#   (2) settle-aware speculative prefetch — after an actuator fires, a background thread waits
#       for the screen to settle, then pre-computes the perception. The model's next
#       "capture to verify" then overlaps its own thinking and returns warm.
# Transparent to the agent; no behavior/reliability change. PROJECTXY_PERCH_CACHE=0 disables.
_SPC_ON = os.environ.get("PROJECTXY_PERCH_CACHE", "1") != "0"
_SPC_TTL = float(os.environ.get("PROJECTXY_PERCH_TTL", "4.0"))    # a cache entry's max age (s)
_SPC_EPS = float(os.environ.get("PROJECTXY_PERCH_EPS", "2.0"))    # mean per-pixel gray dist ⇒ "same screen"
_SPC_RES = (128, 72)                                              # signature resolution
_spc_lock = threading.Lock()          # UIA lib isn't concurrency-safe → serialize walks
_spc_cache: list[dict] = []           # [{sig, ts, text, elements}], newest last, capped
_spc_last_query = ""
_spc_stats = {"hits": 0, "misses": 0, "prefetch": 0}


def _screen_sig():
    """Fast whole-screen signature via a GDI StretchBlt thumbnail (~5-10ms): GDI downscales on
    the device and transfers only the tiny 128x72 result, instead of copying a full ~33MB 4K
    frame (~50ms). Falls back to mss on any failure. Returns a 0-255 grayscale vector, or None."""
    if np is None:
        return None
    try:
        import ctypes
        from ctypes import wintypes
        W, H = _SPC_RES
        u, g = ctypes.windll.user32, ctypes.windll.gdi32
        vx, vy = u.GetSystemMetrics(76), u.GetSystemMetrics(77)   # SM_X/YVIRTUALSCREEN
        vw, vh = u.GetSystemMetrics(78), u.GetSystemMetrics(79)   # SM_CX/CYVIRTUALSCREEN
        if vw <= 0 or vh <= 0:
            return _screen_sig_mss()
        hscreen = u.GetDC(0)
        hmem = g.CreateCompatibleDC(hscreen)
        hbmp = g.CreateCompatibleBitmap(hscreen, W, H)
        old = g.SelectObject(hmem, hbmp)
        try:
            g.SetStretchBltMode(hmem, 4)                          # HALFTONE
            if not g.StretchBlt(hmem, 0, 0, W, H, hscreen, vx, vy, vw, vh, 0x00CC0020):  # SRCCOPY
                return _screen_sig_mss()

            class BMIH(ctypes.Structure):
                _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                            ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                            ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                            ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                            ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                            ("biClrImportant", wintypes.DWORD)]
            bmi = BMIH(); bmi.biSize = ctypes.sizeof(BMIH)
            bmi.biWidth, bmi.biHeight = W, -H                     # top-down
            bmi.biPlanes, bmi.biBitCount, bmi.biCompression = 1, 32, 0
            buf = (ctypes.c_ubyte * (W * H * 4))()
            if not g.GetDIBits(hmem, hbmp, 0, H, buf, ctypes.byref(bmi), 0):  # DIB_RGB_COLORS
                return _screen_sig_mss()
            arr = np.frombuffer(buf, dtype=np.uint8).reshape(H, W, 4)[:, :, :3]
            return arr.mean(axis=2).ravel()                      # 0-255 grayscale
        finally:
            g.SelectObject(hmem, old); g.DeleteObject(hbmp)
            g.DeleteDC(hmem); u.ReleaseDC(0, hscreen)
    except Exception:
        return _screen_sig_mss()


def _screen_sig_mss():
    """Portable fallback signature (mss full grab + stride downsample, ~50ms)."""
    if np is None:
        return None
    try:
        import mss
        with mss.mss() as sct:                      # per-call instance = thread-safe
            raw = sct.grab(sct.monitors[0])         # [0] = full virtual screen (all monitors)
        arr = np.frombuffer(raw.rgb, dtype=np.uint8).reshape(raw.height, raw.width, 3)
        sy = max(1, raw.height // _SPC_RES[1])
        sx = max(1, raw.width // _SPC_RES[0])
        return arr[::sy, ::sx, :].mean(axis=2).ravel()
    except Exception:
        return None


def _sig_same(a, b) -> bool:
    if a is None or b is None or a.shape != b.shape:
        return False
    return float(np.abs(a - b).mean()) <= _SPC_EPS


def _cache_lookup(sig):
    now = time.monotonic()
    for e in reversed(_spc_cache):                  # newest first
        if now - e["ts"] <= _SPC_TTL and _sig_same(sig, e["sig"]):
            return e
    return None


def _cache_store(sig, text, elements):
    if sig is None:
        return
    _spc_cache.append({"sig": sig, "ts": time.monotonic(), "text": text,
                       "elements": dict(elements)})
    while len(_spc_cache) > 5:
        _spc_cache.pop(0)


def _build_capture(query: str, want_click: bool):
    """The expensive path: UIA + (pixels/OCR when needed) → (text, {id: element}).
    Caller must hold _spc_lock. Behaviour matches the original uncached capture."""
    from core.perception import capture
    cap = capture.capture(query, want_click, True)
    elements = {e["id"]: e for e in cap.get("elements", [])}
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
    return (text or "(no accessible elements found)"), elements


def _prefetch_worker():
    """After an action: wait for the screen to settle, then warm the cache with a RICH capture
    (want_click=True ⇒ pixels+OCR, a superset) so the agent's next capture_screen is instant."""
    try:
        prev, cur = None, None
        for _ in range(12):                         # up to ~0.75s of settle polling (sig is ~8ms)
            time.sleep(0.06)
            cur = _screen_sig()
            if prev is not None and _sig_same(prev, cur):
                break
            prev = cur
        sig = cur if cur is not None else _screen_sig()
        with _spc_lock:
            if _cache_lookup(sig) is not None:      # already warm (a real capture beat us)
                return
            text, elements = _build_capture(_spc_last_query, True)
        _cache_store(sig, text, elements)
        _spc_stats["prefetch"] += 1
    except Exception:
        pass


def _prefetch_async():
    if _SPC_ON:
        threading.Thread(target=_prefetch_worker, daemon=True).start()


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
    global _last_elements, _spc_last_query
    query = str(args.get("query") or "")
    _spc_last_query = query
    if not _SPC_ON:
        text, elements = _build_capture(query, False)   # original uncached behaviour
        _last_elements = elements
        return text
    # (1) perceptual-hash validation: unchanged screen ⇒ reuse the last perception instantly.
    sig = _screen_sig()
    hit = _cache_lookup(sig)
    if hit is not None:
        _last_elements = hit["elements"]
        _spc_stats["hits"] += 1
        return hit["text"]
    with _spc_lock:
        hit = _cache_lookup(sig)                          # double-check: a prefetch may have filled it
        if hit is not None:
            _last_elements = hit["elements"]
            _spc_stats["hits"] += 1
            return hit["text"]
        # miss → compute (want_click=False keeps the rich-UIA fast path; no cost regression)
        text, elements = _build_capture(query, False)
    _last_elements = elements
    _cache_store(sig, text, elements)
    _spc_stats["misses"] += 1
    return text


def _press_media_key(args: dict) -> str:
    from core.actions import desktop
    key = str(args.get("key") or "playpause")
    desktop.press_keys(key)
    return f"pressed media key: {key}"


def _press_keys(args: dict) -> str:
    from core.actions import desktop
    keys = str(args.get("keys") or "")
    desktop.press_keys(keys)
    _prefetch_async()          # the screen likely just changed — warm the next capture in the background
    return f"pressed {keys}"


def _type_text(args: dict) -> str:
    from core.actions import desktop
    desktop.type_text(str(args.get("text") or ""))
    _prefetch_async()
    return "typed"


def _click_element(args: dict) -> str:
    from core.actions import desktop
    el = _last_elements.get(int(args.get("element_id", -1)))
    if not el:
        return "[no such element id — run capture_screen first]"
    l, t, r, b = el["bbox"]
    desktop.click_at((l + r) // 2, (t + b) // 2)
    _prefetch_async()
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
