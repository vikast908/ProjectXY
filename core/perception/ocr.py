"""OCR fallback for apps with a thin/empty accessibility tree. Lazy dep:
rapidocr-onnxruntime. The engine is created once and cached."""
from __future__ import annotations

_engine = None


def _get_engine():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _engine = RapidOCR()
    return _engine


def ocr_boxes(image_b64: str | None) -> list[dict]:
    """Return [{text, box:[x1,y1,x2,y2]}] in the IMAGE's pixel space (caller maps to
    screen coords). Powers precise click-by-text. Empty list if OCR is unavailable."""
    if not image_b64:
        return []
    try:
        import base64
        import io

        import numpy as np
        from PIL import Image

        img = Image.open(io.BytesIO(base64.b64decode(image_b64))).convert("RGB")
        result, _ = _get_engine()(np.array(img))
        if not result:
            return []
        out = []
        for line in result:
            pts, text = line[0], line[1]
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            out.append({"text": text, "box": [min(xs), min(ys), max(xs), max(ys)]})
        return out
    except Exception:
        return []
