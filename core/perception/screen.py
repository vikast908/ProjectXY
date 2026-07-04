"""Screenshot capture → base64 PNG (downscaled for upload). Lazy deps: mss, Pillow."""
from __future__ import annotations

import base64
import io

from core import config


def screenshot_for_locate(max_width: int = config.LOCATE_MAX_WIDTH):
    """For vision-grounded clicking. Returns (b64, left, top, scale, w, h) where
    a click point in the (downscaled) image maps to the screen as:
        screen_x = left + img_x * scale ; screen_y = top + img_y * scale
    Returns None if unavailable."""
    try:
        import mss
        from PIL import Image
    except Exception:
        return None
    try:
        with mss.mss() as sct:
            mon = sct.monitors[1]
            raw = sct.grab(mon)
            img = Image.frombytes("RGB", raw.size, raw.rgb)
        scale = 1.0
        if img.width > max_width:
            scale = img.width / max_width
            img = img.resize((max_width, int(img.height / scale)))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode()
        return (b64, mon["left"], mon["top"], scale, img.width, img.height)
    except Exception:
        return None
