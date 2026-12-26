"""Tool schemas (OpenAI function-calling) + dispatch (design.md §6).

`dispatch` routes a model tool call to perception/actions, applying the
permission layer, and returns {"text": <result>, "image_b64": <optional>}.
The loop decides how to fold that into history.
"""
from __future__ import annotations

import asyncio
import difflib
import json

from core import trace
from core.actions import browser, desktop, permissions
from core.brain import vision
from core.perception import capture, uia

# --- schemas ---------------------------------------------------------------

_PERCEPTION_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "capture_screen",
            "description": "Look at the user's current screen. Returns on-screen UI elements "
                           "(with ids to click), readable text, and a visual description of the "
                           "screen. Call this before answering anything about what is on screen.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ask_user",
            "description": "Ask the user a yes/no question and wait for their answer. Use "
                           "before any risky or ambiguous action.",
            "parameters": {
                "type": "object",
                "properties": {"question": {"type": "string"}},
                "required": ["question"],
            },
        },
    },
]

_ACTION_TOOLS = [
    {"type": "function", "function": {
        "name": "click_element",
        "description": "Click a UI element by the id from the latest capture_screen.",
        "parameters": {"type": "object",
                       "properties": {"element_id": {"type": "integer"}},
                       "required": ["element_id"]}}},
    {"type": "function", "function": {
        "name": "click_target",
        "description": "Click something you can SEE but that has no element id — e.g. a "
                       "button, link, thumbnail, or control inside a browser or video "
                       "player. Describe it specifically (text/position); the vision model "
                       "locates and clicks it. Use this when capture_screen's element list "
                       "doesn't contain what you need to click.",
        "parameters": {"type": "object",
                       "properties": {"description": {"type": "string"}},
                       "required": ["description"]}}},
    {"type": "function", "function": {
        "name": "click_at",
        "description": "Click at raw screen coordinates (only if you truly know them).",
        "parameters": {"type": "object",
                       "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
                       "required": ["x", "y"]}}},
    {"type": "function", "function": {
        "name": "type_text",
        "description": "Type text into the currently focused field.",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}},
                       "required": ["text"]}}},
    {"type": "function", "function": {
        "name": "press_keys",
        "description": "Press a key or chord, e.g. 'ctrl+s' or 'enter'.",
        "parameters": {"type": "object", "properties": {"keys": {"type": "string"}},
                       "required": ["keys"]}}},
    {"type": "function", "function": {
        "name": "scroll",
        "description": "Scroll the active window up or down.",
        "parameters": {"type": "object",
                       "properties": {"direction": {"type": "string", "enum": ["up", "down"]},
                                      "amount": {"type": "integer"}},
                       "required": ["direction"]}}},
    {"type": "function", "function": {
        "name": "open_app",
        "description": "Launch an application by name (Start-menu name, path, or protocol).",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}},
                       "required": ["name"]}}},
    {"type": "function", "function": {
        "name": "run_shell",
        "description": "Run a shell command (Windows cmd). Requires user confirmation.",
        "parameters": {"type": "object", "properties": {"command": {"type": "string"}},
                       "required": ["command"]}}},
]

# Browser control via CDP — the reliable path for web tasks (see skills/browser.md).
_BROWSER_TOOLS = [
    {"type": "function", "function": {
        "name": "browser_tabs",
        "description": "List the open browser tabs (each with a # and its title/URL).",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "browser_open",
        "description": "Open a URL in the browser's active tab (e.g. 'github.com'). Set new_tab to open a new tab.",
        "parameters": {"type": "object",
                       "properties": {"url": {"type": "string"},
                                      "new_tab": {"type": "boolean"}},
                       "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "browser_switch_tab",
        "description": "Focus a tab by its index from browser_tabs.",
        "parameters": {"type": "object", "properties": {"index": {"type": "integer"}},
                       "required": ["index"]}}},
    {"type": "function", "function": {
        "name": "browser_read",
        "description": "Read the active tab: interactive elements (each numbered, for clicking/typing) plus the page text. Call this before browser_click / browser_type.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "browser_click",
        "description": "Click the element with this number (from the latest browser_read).",
        "parameters": {"type": "object", "properties": {"index": {"type": "integer"}},
                       "required": ["index"]}}},
    {"type": "function", "function": {
        "name": "browser_type",
        "description": "Type text into the field with this number (from the latest browser_read).",
        "parameters": {"type": "object",
                       "properties": {"index": {"type": "integer"}, "text": {"type": "string"}},
                       "required": ["index", "text"]}}},
    {"type": "function", "function": {
        "name": "browser_key",
        "description": "Press a key or chord on the page, e.g. 'Enter' or 'Control+Enter'.",
        "parameters": {"type": "object", "properties": {"keys": {"type": "string"}},
                       "required": ["keys"]}}},
    {"type": "function", "function": {
        "name": "browser_wait",
        "description": "Wait N seconds (number) or until some text appears on the page (string).",
        "parameters": {"type": "object", "properties": {"for": {"type": "string"}},
                       "required": ["for"]}}},
]

_MEMORY_TOOLS = [
    {"type": "function", "function": {
        "name": "remember",
        "description": "Save a durable fact about the user or their environment to long-term memory "
                       "(a preference, a name, a setup detail) so you recall it in future sessions. "
                       "Use when the user tells you something worth keeping.",
        "parameters": {"type": "object",
                       "properties": {"text": {"type": "string"},
                                      "kind": {"type": "string", "enum": ["user", "env", "world"]}},
                       "required": ["text"]}}},
    {"type": "function", "function": {
        "name": "recall",
        "description": "Search your long-term memory — remembered facts and past conversations — for "
                       "anything relevant to a query.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}},
                       "required": ["query"]}}},
]

_CLIPBOARD_TOOLS = [
    {"type": "function", "function": {
        "name": "clipboard_get",
        "description": "Read the current clipboard text (what the user last copied).",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "clipboard_set",
        "description": "Put text on the clipboard so the user can paste it.",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}},
                       "required": ["text"]}}},
]

_BROWSER_NAMES = {t["function"]["name"] for t in _BROWSER_TOOLS}
_BROWSER_READONLY = {"browser_tabs", "browser_read", "browser_wait"}

# Context lock: pyautogui-based tools type/click into the FOCUSED OS window, so during a
# browser task they can leak into the wrong app. These are blocked when a browser task is
# active this turn, or when a browser is the foreground window (input tools) — steer to browser_*.
_DESKTOP_INPUT = {"click_element", "click_target", "click_at", "type_text", "scroll", "press_keys"}
_DESKTOP_ALL = _DESKTOP_INPUT | {"open_app", "run_shell"}
_MEDIA_KEYS = {"volumeup", "volumedown", "volumemute", "playpause", "nexttrack", "prevtrack", "stop"}


def _is_media_keys(keys) -> bool:
    parts = desktop.split_chord(keys)
    return bool(parts) and all(p in _MEDIA_KEYS for p in parts)


def get_schemas(include_actions: bool) -> list[dict]:
    base = _PERCEPTION_TOOLS + _MEMORY_TOOLS      # perception + memory are always available
    if include_actions:
        return base + _ACTION_TOOLS + _BROWSER_TOOLS + _CLIPBOARD_TOOLS
    return base


# --- dispatch --------------------------------------------------------------

def _center(bbox) -> tuple[int, int]:
    l, t, r, b = bbox
    return (l + r) // 2, (t + b) // 2


def _resolve_element(app, element_id) -> tuple[int, int] | None:
    try:
        el = app.last_elements.get(int(element_id))
    except (TypeError, ValueError):
        el = None
    if not el:
        return None
    return _center(el["bbox"])


def _match_text(query: str, candidates: list[tuple[str, tuple[int, int]]]):
    """candidates: [(text, (x,y)), ...]. Returns the best-matching coords, or None
    if nothing clears the confidence bar. Substring match wins; else fuzzy ratio +
    token overlap. This is what lets us click a described target precisely instead
    of asking a vision model to guess pixels."""
    q = (query or "").lower().strip()
    if not q:
        return None
    best, best_score = None, 0.0
    for text, coords in candidates:
        c = (text or "").lower().strip()
        if not c:
            continue
        if c in q or q in c:
            score = 0.9
        else:
            score = difflib.SequenceMatcher(None, q, c).ratio()
            qt, ct = set(q.split()), set(c.split())
            if qt and ct:
                score = max(score, len(qt & ct) / len(qt | ct))
        if score > best_score:
            best, best_score = coords, score
    return best if best_score >= 0.55 else None


def _ondemand_ocr(app) -> list[dict]:
    """Grab + OCR the screen now (used when the last capture took the fast path and
    so has no OCR boxes to click against)."""
    cap = capture.capture(app.last_user_text() or "", want_click=True)
    app.last_elements = {e["id"]: e for e in cap["elements"]}
    app.last_ocr_boxes = cap.get("ocr_boxes", [])
    return app.last_ocr_boxes


# --- browser dispatch (async CDP ops; gated + traced like desktop actions) ---

def _browser_desc(name: str, args: dict) -> str:
    a = args or {}
    return {
        "browser_tabs": "List browser tabs",
        "browser_open": f"Open {a.get('url', '')}",
        "browser_switch_tab": f"Switch to tab #{a.get('index')}",
        "browser_read": "Read the web page",
        "browser_click": f"Click web element #{a.get('index')}",
        "browser_type": f"Type into #{a.get('index')}: {str(a.get('text', ''))[:40]}",
        "browser_key": f"Press {a.get('keys')} in the browser",
        "browser_wait": f"Wait for {a.get('for')}",
    }.get(name, f"{name}({a})")


async def _browser_call(name: str, args: dict) -> str:
    if name == "browser_tabs":       return await browser.list_tabs()
    if name == "browser_open":       return await browser.open_url(args.get("url", ""), bool(args.get("new_tab")))
    if name == "browser_switch_tab": return await browser.switch_tab(args.get("index"))
    if name == "browser_read":       return await browser.read_page()
    if name == "browser_click":      return await browser.click(args.get("index"))
    if name == "browser_type":       return await browser.type_text(args.get("index"), args.get("text", ""))
    if name == "browser_key":        return await browser.press(args.get("keys", ""))
    if name == "browser_wait":       return await browser.wait(args.get("for", "1"))
    return f"[unknown browser tool: {name}]"


async def _dispatch_browser(app, name: str, args: dict) -> dict:
    if not browser.available():
        return {"text": "[browser control unavailable — Playwright or Chrome not found]"}
    desc = _browser_desc(name, args)
    turn_id = getattr(app, "turn_id", None)
    action_id = f"{turn_id}-{app.action_seq}" if turn_id else None
    async def emit_step(status: str, text: str):
        try:
            await app.emit_action(name, status, text, action_id=action_id)
        except TypeError:
            await app.emit_action(name, status, text)

    if name not in _BROWSER_READONLY:                 # mutating: kill-check + shadow preview
        app._browser_active_turn = True               # a real browser action → lock out desktop input
        # (read-only browser_tabs/browser_read/browser_wait do NOT lock, so a task can still
        #  read the browser and then legitimately act on the desktop)
        refusal = await permissions.authorize(app, name, args, desc)
        if refusal:
            status = "denied" if refusal.startswith("[DENIED") else "canceled"
            app.memory.log_action(name, "{}", status)
            await emit_step(status, desc)
            return {"text": refusal}
    await emit_step("running", desc)
    try:
        if app.kill_event.is_set() or not app.enable_actions:
            await emit_step("canceled", f"Canceled: {desc}")
            raise permissions.KillSignal()
        result = await asyncio.wait_for(_browser_call(name, args), timeout=35)
    except asyncio.CancelledError:
        app.memory.log_action(name, "{}", "unknown")
        await emit_step("unknown", "Stopped further steps. Check the last action.")
        raise
    except asyncio.TimeoutError:
        app.memory.log_action(name, json.dumps(args), "error", "timeout")
        await emit_step("error", desc)
        return {"text": f"[timed out: {desc}]"}
    status = "error" if str(result).startswith("[") else "done"
    app.memory.log_action(name, json.dumps(args), status, str(result)[:2000])
    await emit_step(status if status == "done" else "error", desc)
    return {"text": str(result)}


def _make_runner(app, name: str, args: dict):
    if name == "click_element":
        coords = _resolve_element(app, args.get("element_id"))
        if coords is None:
            return lambda: f"[no element #{args.get('element_id')} — run capture_screen first]"
        return lambda: desktop.click_at(*coords)
    if name == "click_target":
        desc = args.get("description", "")

        def _run_click_target():
            # 1) UIA element names from the latest capture — most reliable.
            ui_cands = [(e.get("name", ""), _center(e["bbox"]))
                        for e in app.last_elements.values() if e.get("name")]
            coords = _match_text(desc, ui_cands)
            src = "uia"
            # 2) OCR text boxes (grab on demand if the last capture was the fast path).
            if not coords:
                boxes = app.last_ocr_boxes or _ondemand_ocr(app)
                coords = _match_text(desc, [(b["text"], (b["cx"], b["cy"])) for b in boxes])
                src = "ocr"
            # 3) Vision model as a last resort — approximate; the shadow preview gates it.
            if not coords:
                from core.brain import vision
                coords = vision.locate(desc)
                src = "vision"
            if not coords:
                return f"[could not locate '{desc}' on screen — try capture_screen again or click_element]"
            desktop.click_at(*coords)
            return f"clicked '{desc}' at {coords} (via {src})"
        return _run_click_target
    if name == "click_at":
        return lambda: desktop.click_at(args.get("x"), args.get("y"))
    if name == "type_text":
        return lambda: desktop.type_text(args.get("text", ""))
    if name == "press_keys":
        return lambda: desktop.press_keys(args.get("keys", ""))
    if name == "scroll":
        return lambda: desktop.scroll(args.get("direction", "down"), args.get("amount", 3))
    if name == "open_app":
        return lambda: desktop.open_app(args.get("name", ""))
    if name == "run_shell":
        return lambda: desktop.run_shell(args.get("command", ""))
    return None


async def dispatch(app, name: str, args: dict) -> dict:
    """Execute one tool call with full tracing. Returns {"text", "image_b64"?}."""
    import time as _t
    t0 = _t.time()
    app.action_seq += 1
    trace.event("tool_call", tool=name, args=args)
    try:
        out = await _dispatch(app, name, args)
    except Exception as e:
        from core.actions.permissions import KillSignal
        if isinstance(e, KillSignal):
            raise
        trace.error(f"dispatch:{name}", e)
        out = {"text": f"[ERROR {name}: {type(e).__name__}: {e}]"}
    trace.event("tool_result", tool=name, secs=round(_t.time() - t0, 2),
                result=(out.get("text") or "")[:8000], has_image=bool(out.get("image_b64")))
    return out


async def _dispatch(app, name: str, args: dict) -> dict:
    if not app.memory_on and name in {"remember", "recall"}:
        return {"text": "[DENIED: memory is off]"}
    if not app.enable_actions and name in _BROWSER_NAMES | _DESKTOP_ALL | {"clipboard_get", "clipboard_set"}:
        return {"text": "[DENIED: control is disabled]"}
    if name in _BROWSER_NAMES:
        return await _dispatch_browser(app, name, args)

    if name == "remember":
        kind = args.get("kind", "user")
        kind = kind if kind in ("user", "env", "world") else "user"
        fid = app.memory.add_fact(kind, args.get("text", ""), source_session=app.session_id)
        return {"text": "Saved to memory." if fid > 0 else "(nothing new to save)"}
    if name == "recall":
        from core.memory import mind
        return {"text": await asyncio.to_thread(mind.recall_query, app.memory, args.get("query", ""))}

    if name == "clipboard_get":
        from core.actions import clipboard
        txt = await asyncio.to_thread(clipboard.get_text)
        return {"text": txt if txt else "(clipboard is empty)"}
    if name == "clipboard_set":
        from core.actions import clipboard
        result = await permissions.guarded(app, name, args, lambda:
            "copied to clipboard" if clipboard.set_text(args.get("text", "")) else "[clipboard set failed]")
        return {"text": result}

    if name == "capture_screen":
        await app.emit_action(name, "running", "Looking at the screen")
        cap = await asyncio.to_thread(capture.capture, app.last_user_text() or "", False, True)
        app.last_elements = {e["id"]: e for e in cap["elements"]}
        desc = ""
        if cap["image_b64"]:
            # OCR (local CPU) and the vision describe (network) are independent —
            # run them concurrently instead of back-to-back (was ~6.6s serial).
            jobs = [asyncio.to_thread(capture.finish_ocr, cap)]
            if vision.enabled():
                await app.emit_action(name, "running", "Describing the screen (remote vision)")
                jobs.append(asyncio.to_thread(vision.describe, cap["image_b64"],
                                              app.last_user_text()))
            results = await asyncio.gather(*jobs, return_exceptions=True)
            if len(results) > 1 and isinstance(results[1], str):
                desc = results[1]
        app.last_ocr_boxes = cap.get("ocr_boxes", [])
        text = capture.elements_summary(cap["elements"])
        if cap["ocr"]:
            text += "\n\nOn-screen text (OCR):\n" + cap["ocr"]
        if desc:
            text += "\n\nVisual description:\n" + desc
        if cap.get("browser"):
            text = ("NOTE: the focused window is a web browser — this element list is only the "
                    "browser's frame (tabs/buttons), NOT the page content. To read/act on the page "
                    "use browser_read / browser_click / browser_type. BUT: (a) to simply play/pause/"
                    "seek or change volume of a video ALREADY on screen, press the media key instead — "
                    "press_keys 'playpause' (also 'volumeup'/'volumedown'/'nexttrack') controls the "
                    "focused player directly in ONE step and works even here; (b) your browser_* tools "
                    "may be attached to a SEPARATE automation browser, so if browser_read shows "
                    "about:blank or a different page than what's on screen, do NOT guess a URL — use "
                    "media keys for playback, or ask the user.\n\n") + text
        await app.emit_action(name, "done", "Looked at the screen")
        return {"text": text,
                "image_b64": cap["image_b64"] if app.vision_enabled else None}

    if name == "ask_user":
        ok = await app.request_confirm(args.get("question", "Proceed?"), danger=False)
        return {"text": "user answered: " + ("yes" if ok else "no")}

    # Context lock — don't let desktop input leak out of / interfere with a browser task.
    if name in _DESKTOP_ALL and not (name == "press_keys" and _is_media_keys(args.get("keys", ""))):
        if getattr(app, "_browser_active_turn", False):
            trace.event("blocked", tool=name, reason="browser_task_active")
            return {"text": f"[blocked: this is a browser task — use browser_read / browser_click / "
                            f"browser_type, not {name} (stay in the browser context)]"}
        if name in _DESKTOP_INPUT and uia.foreground_is_browser():
            trace.event("blocked", tool=name, reason="browser_foreground")
            return {"text": f"[blocked: a browser window is focused — use browser_click / browser_type "
                            f"to act on the page, not {name} (it types into the focused OS window and "
                            f"can hit the wrong app)]"}

    runner = _make_runner(app, name, args)
    if runner is None:
        return {"text": f"[unknown tool: {name}]"}
    result = await permissions.guarded(app, name, args, runner)
    return {"text": result}
