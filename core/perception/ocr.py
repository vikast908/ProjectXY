"""OCR fallback for apps with a thin/empty accessibility tree. Lazy dep:
rapidocr-onnxruntime. The engine is cached and rebuilt when the compute device changes.

Device is user-selectable (Settings → OCR device; config.OCR_DEVICE in {auto,gpu,cpu}).
GPU only actually engages when the installed onnxruntime exposes a GPU execution provider
(onnxruntime-gpu = CUDA, or onnxruntime-directml = any GPU on Windows). With a CPU-only
onnxruntime, "gpu"/"auto" resolve to CPU — gpu_available() reports the truth so the UI can
tell the user how to enable it."""
from __future__ import annotations

_engine = None
_engine_device = None       # 'gpu' | 'cpu' — which device the cached engine was built for
_GPU_PROVIDERS = ("CUDAExecutionProvider", "DmlExecutionProvider", "ROCMExecutionProvider")


def available_providers() -> list[str]:
    try:
        import onnxruntime as ort
        return list(ort.get_available_providers())
    except Exception:
        return []


def gpu_available() -> bool:
    """True if the installed onnxruntime can run OCR on a GPU."""
    return any(p in available_providers() for p in _GPU_PROVIDERS)


def resolve_device(pref: str | None) -> str:
    """Map the user preference {auto,gpu,cpu} to the effective 'gpu'/'cpu' given availability."""
    pref = (pref or "auto").lower()
    if pref == "cpu":
        return "cpu"
    return "gpu" if gpu_available() else "cpu"      # auto/gpu → gpu only if a provider exists


def _build_engine(device: str):
    from rapidocr_onnxruntime import RapidOCR
    if device == "gpu":
        try:
            # rapidocr-onnxruntime enables GPU per stage (det/cls/rec); onnxruntime falls back
            # to CPU for any stage whose GPU provider can't load, so this is always safe.
            return RapidOCR(det_use_cuda=True, cls_use_cuda=True, rec_use_cuda=True)
        except Exception:
            pass                                     # unknown kwargs / build issue → CPU engine
    return RapidOCR()


def _get_engine():
    global _engine, _engine_device
    from core import config
    want = resolve_device(getattr(config, "OCR_DEVICE", "auto"))
    if _engine is None or _engine_device != want:
        _engine = _build_engine(want)
        _engine_device = want
    return _engine


def current_device() -> str:
    """The device the OCR engine is (or will be) using — 'gpu' or 'cpu'."""
    from core import config
    return _engine_device or resolve_device(getattr(config, "OCR_DEVICE", "auto"))


def set_device(pref: str) -> str:
    """Change the OCR device preference and drop the cached engine so it rebuilds on next use.
    Returns the effective device ('gpu'/'cpu')."""
    from core import config
    global _engine, _engine_device
    config.OCR_DEVICE = (pref or "auto").lower()
    _engine = None
    _engine_device = None
    return resolve_device(config.OCR_DEVICE)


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
