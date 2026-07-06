"""Vision helper (design.md §5): a vision-capable model describes a screenshot
as TEXT so the text-only brain (deepseek-v4-flash) can reason over it. Called on
demand from capture_screen — the brain never receives image bytes.

Model: config.VISION_MODEL (default google/gemini-3.1-flash-lite-image).
Synchronous (OpenRouter/OpenAI SDK) — call via asyncio.to_thread.
"""
from __future__ import annotations

from core import config

_client = None


def enabled() -> bool:
    return bool(config.VISION_MODEL)


def _get_client():
    global _client
    if _client is None:
        from core.brain.client import make_client
        _client = make_client()
    return _client


def describe(image_b64: str | None, focus: str | None = None) -> str:
    """Return a factual text description of the screenshot, or "" if disabled."""
    if not image_b64 or not enabled():
        return ""
    prompt = (
        "You are the eyes for another AI assistant that cannot see this screen. "
        "In AT MOST 5 short sentences, state: the active app/window, any error "
        "message or dialog (quoted verbatim), and the key text/buttons/fields. "
        "No layout prose, no decorative detail. Plain text only."
    )
    if focus:
        prompt += f"\n\nThe assistant is trying to: {focus}\nEmphasize anything relevant to that."
    try:
        from core import telemetry
        c = _get_client()
        kwargs = dict(
            model=config.VISION_MODEL,
            messages=[{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url",
                 "image_url": {"url": f"data:image/png;base64,{image_b64}"}},
            ]}],
            max_tokens=config.VISION_HELPER_MAX_TOKENS,
        )
        if telemetry.enabled():
            kwargs["name"] = "vision-describe"   # nests under the active turn span
        r = c.chat.completions.create(**kwargs)
        return (r.choices[0].message.content or "").strip()
    except Exception as e:
        return f"[vision helper unavailable: {e}]"


def locate(description: str):
    """Best-effort: return (screen_x, screen_y) of a described target via the
    vision model, or None. Coordinates are approximate — always gate behind the
    shadow-mode preview so a wrong guess can be cancelled."""
    if not enabled():
        return None
    from core.perception import screen
    shot = screen.screenshot_for_locate()
    if not shot:
        return None
    b64, left, top, scale, w, h = shot
    prompt = (
        f"This is a {w}x{h} pixel screenshot. Find: {description}. "
        f'Reply with ONLY compact JSON of the pixel center to click, e.g. {{"x":123,"y":456}}. '
        f'If it is not visible, reply {{"x":-1,"y":-1}}.'
    )
    try:
        import json
        import re
        from core import telemetry
        c = _get_client()
        kwargs = dict(
            model=config.VISION_MODEL,
            messages=[{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
            ]}],
            max_tokens=40,
        )
        if telemetry.enabled():
            kwargs["name"] = "vision-locate"
        r = c.chat.completions.create(**kwargs)
        txt = (r.choices[0].message.content or "").strip()
        mobj = re.search(r"\{[^}]*\}", txt)
        if not mobj:
            return None
        d = json.loads(mobj.group())
        x, y = int(d.get("x", -1)), int(d.get("y", -1))
        if x < 0 or y < 0:
            return None
        return (int(left + x * scale), int(top + y * scale))
    except Exception:
        return None
