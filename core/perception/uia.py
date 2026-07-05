"""Windows UI Automation grounding (design.md §5).

Walks the *foreground* window's accessibility tree and returns a capped list of
visible, interactive elements with real-screen bounding boxes, so the model can
`click_element(id)` instead of guessing pixels. Lazy dep: uiautomation (Windows).
"""
from __future__ import annotations

from core import config

# Control types worth exposing to the model (interactive / labeled).
_INTERESTING = {
    "ButtonControl", "EditControl", "MenuItemControl", "ListItemControl",
    "HyperlinkControl", "CheckBoxControl", "RadioButtonControl", "TabItemControl",
    "ComboBoxControl", "TreeItemControl", "SplitButtonControl", "TextControl",
}


_BROWSER_EXES = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe",
                 "opera.exe", "vivaldi.exe", "chromium.exe", "arc.exe"}
_BROWSER_TITLES = ("google chrome", "microsoft edge", "mozilla firefox", "chromium")


def _foreground_process() -> str:
    """Basename (lower) of the foreground window's process — the reliable browser signal
    (window titles are spoofable/localized). '' if it can't be determined."""
    try:
        import ctypes
        from ctypes import wintypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = kernel32.OpenProcess(0x1000, False, pid.value)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(260)
            size = wintypes.DWORD(260)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return buf.value.rsplit("\\", 1)[-1].lower()
        finally:
            kernel32.CloseHandle(h)
    except Exception:
        pass
    return ""


def foreground_is_browser() -> bool:
    """True if the focused window is a web browser — its page content is NOT in the UIA
    tree, so callers must steer to the browser tools instead of screen-clicking. Checks the
    process name first (reliable), then the window title as a fallback."""
    if _foreground_process() in _BROWSER_EXES:
        return True
    try:
        import uiautomation as auto
        root = auto.GetForegroundControl()
        if not root:
            return False
        name = (root.Name or "").lower()
        return any(b in name for b in _BROWSER_TITLES)
    except Exception:
        return False


def focused_elements(max_elements: int = config.UIA_MAX_ELEMENTS) -> list[dict]:
    """Return [{id, role, name, bbox:[l,t,r,b]}], scoped to the foreground window.
    Empty list if UIA is unavailable or the tree is inaccessible."""
    try:
        import uiautomation as auto
    except Exception:
        return []

    try:
        root = auto.GetForegroundControl()
    except Exception:
        return []
    if not root:
        return []

    out: list[dict] = []
    stack = [(root, 0)]
    next_id = 0
    while stack and len(out) < max_elements:
        ctrl, depth = stack.pop()
        if depth > 18:
            continue
        try:
            children = ctrl.GetChildren()
        except Exception:
            children = []
        for child in children:
            stack.append((child, depth + 1))
        try:
            type_name = ctrl.ControlTypeName
            name = (ctrl.Name or "").strip()
            rect = ctrl.BoundingRectangle
        except Exception:
            continue
        # skip offscreen / zero-size
        w, h = rect.width(), rect.height()
        if w <= 0 or h <= 0:
            continue
        # Text fields carry their CONTENT in a value pattern, not the Name — pull it
        # so the model can read "the search box says X" and target unnamed inputs.
        value = ""
        if type_name in ("EditControl", "ComboBoxControl"):
            try:
                value = (ctrl.GetValuePattern().Value or "").strip()[:120]
            except Exception:
                value = ""
        if type_name in _INTERESTING and (name or value):
            out.append({
                "id": next_id,
                "role": type_name.replace("Control", ""),
                "name": name[:80],
                "value": value,
                "bbox": [rect.left, rect.top, rect.right, rect.bottom],
            })
            next_id += 1
    return out
