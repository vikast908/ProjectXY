"""Client to the isolated Chatterbox TTS worker (design §7). Chatterbox is the most natural local
voice and supports voice cloning, but its deps conflict with ours — so it runs in its own venv
(config.CHATTERBOX_VENV, created by scripts/setup_chatterbox.ps1) and we talk to it over stdio.
Falls back cleanly (available()=False → tts.py uses Kokoro) when not installed."""
from __future__ import annotations

import os
import tempfile
import threading

from core import config
from core.audio.worker import Worker

_worker: Worker | None = None
_lock = threading.Lock()


def _get() -> Worker:
    global _worker
    if _worker is None:
        from pathlib import Path
        script = str(Path(config.ROOT) / "scripts" / "chatterbox_worker.py")
        py = os.path.join(config.CHATTERBOX_VENV, "Scripts", "python.exe")
        _worker = Worker(py, script)
    return _worker


def available() -> bool:
    return _get().available()


def warm() -> bool:
    """Start + load the worker model (blocking; call off the event loop)."""
    return _get().ensure() if available() else False


def synth(text: str, clone_ref: str = ""):
    """Synthesize one sentence → (float32 numpy audio, sample_rate). (None, 0) on any failure so
    the caller can fall back to Kokoro."""
    import numpy as np
    w = _get()
    if not w.available():
        return None, 0
    out = os.path.join(tempfile.gettempdir(), f"cbx_{os.getpid()}_{threading.get_ident()}.f32")
    resp = w.request({"text": text, "ref": clone_ref or "", "out": out}, timeout=120)
    if not resp or not resp.get("ok"):
        if resp and resp.get("error"):
            config.dlog(f"[tts] chatterbox worker error: {resp['error'][:120]}")
        return None, 0
    try:
        audio = np.fromfile(resp["path"], dtype="float32")
    except Exception:
        return None, 0
    finally:
        try:
            os.remove(resp["path"])
        except Exception:
            pass
    return (audio if audio.size else None), int(resp.get("sr", 24000))
