"""capture_screen — combine UIA tree + (when it helps) screenshot/OCR/vision into
one perception payload (design.md §5). Synchronous; call via asyncio.to_thread.

Fast path: when the accessibility tree is rich AND the question isn't about screen
*content*, we skip pixels — the element list already describes the screen and this
keeps chatty turns snappy. We pay for pixels (screenshot → OCR boxes → vision
description) when the tree is thin, when a click is imminent, or when the user is
asking about what the screen *says* (errors/text) — because that content usually
lives in the document body, which the UIA element list does not contain.
"""
from __future__ import annotations

from core import config
from core.perception import ocr, screen, uia

# The user's phrasing signals they want the screen's CONTENT, not just its controls.
_CONTENT_HINTS = (
    "error", "read", "say", "says", "said", "what does", "what's this", "what is this",
    "text", "screen", "showing", "shown", "message", "wrong", "output", "log",
    "value", "number", "code", "line", "highlight",
)


def _is_content_query(text: str) -> bool:
    t = (text or "").lower()
    return any(h in t for h in _CONTENT_HINTS)


def capture(user_text: str = "", want_click: bool = False, defer_ocr: bool = False) -> dict:
    """Returns {image_b64, elements, ocr, ocr_boxes, map}.
    ocr_boxes are in REAL screen coordinates: [{text, cx, cy, box:[l,t,r,b]}].
    On the fast path image_b64/ocr are empty. With defer_ocr=True the caller runs
    finish_ocr(cap) itself — the tool layer does this concurrently with the vision
    describe, since OCR (CPU) and the describe (network) don't depend on each other."""
    elements = uia.focused_elements()
    rich = len(elements) >= config.RICH_UIA_ELEMENTS
    need_pixels = (not rich) or want_click or _is_content_query(user_text)
    out = {"image_b64": None, "elements": elements, "ocr": "", "ocr_boxes": [], "map": None,
           "browser": uia.foreground_is_browser()}
    if not need_pixels:
        return out

    shot = screen.screenshot_for_locate()
    if not shot:
        return out
    b64, left, top, scale, _w, _h = shot
    out["image_b64"] = b64
    out["map"] = (left, top, scale)
    if not defer_ocr:
        finish_ocr(out)
    return out


def finish_ocr(cap: dict) -> dict:
    """Fill cap['ocr'] / cap['ocr_boxes'] from its screenshot, mapping each box to
    real screen coords (readable text AND precise click targets). Idempotent via a
    done-flag, so a screen that legitimately OCRs to zero boxes isn't re-run."""
    if not cap.get("image_b64") or not cap.get("map") or cap.get("_ocr_done"):
        return cap
    cap["_ocr_done"] = True
    left, top, scale = cap["map"]
    sboxes, parts = [], []
    for bx in ocr.ocr_boxes(cap["image_b64"]):
        x1, y1, x2, y2 = bx["box"]
        sx1, sy1 = left + x1 * scale, top + y1 * scale
        sx2, sy2 = left + x2 * scale, top + y2 * scale
        sboxes.append({"text": bx["text"],
                       "cx": int((sx1 + sx2) / 2), "cy": int((sy1 + sy2) / 2),
                       "box": [int(sx1), int(sy1), int(sx2), int(sy2)]})
        parts.append(bx["text"])
    cap["ocr_boxes"] = sboxes
    cap["ocr"] = " ".join(parts)[:4000]
    return cap


def elements_summary(elements: list[dict]) -> str:
    """Compact text the model can read alongside (or instead of) the screenshot."""
    if not elements:
        return "(no accessibility elements found on the focused window)"
    lines = []
    for e in elements:
        s = f"#{e['id']} [{e['role']}] {e['name']}"
        if e.get("value"):
            s += f' = "{e["value"]}"'
        lines.append(s)
    return "On-screen elements (focused window):\n" + "\n".join(lines)
