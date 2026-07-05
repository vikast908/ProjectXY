"""Client to the isolated Parakeet STT worker (design §7). NVIDIA Parakeet TDT 0.6B is more
accurate on Indian-accented English than Whisper and much faster, but it needs NeMo + torch-CUDA,
which conflict with the core's deps — so it runs in its own venv (config.PARAKEET_VENV, created by
scripts/setup_parakeet.ps1) and we talk to it over stdio. Falls back cleanly (available()=False →
stt.py uses Whisper) when not installed."""
from __future__ import annotations

import os
import tempfile
import threading
import wave

from core import config
from core.audio.worker import Worker

_worker: Worker | None = None
_lock = threading.Lock()


def _get() -> Worker:
    global _worker
    with _lock:
        if _worker is None:
            from pathlib import Path
            script = str(Path(config.ROOT) / "scripts" / "parakeet_worker.py")
            py = os.path.join(config.PARAKEET_VENV, "Scripts", "python.exe")
            _worker = Worker(py, script, env_extra={"PROJECTXY_PARAKEET_ONNX": config.PARAKEET_MODEL})
        return _worker


def available() -> bool:
    return _get().available()


def warm() -> bool:
    return _get().ensure() if available() else False


def _write_wav(path: str, samples, sr: int) -> None:
    import numpy as np
    a = np.clip(np.asarray(samples, dtype="float32"), -1.0, 1.0)
    pcm = (a * 32767.0).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def transcribe(samples):
    """Transcribe 1-D float32 @ SAMPLE_RATE. Returns the text (may be ""), or None if the worker
    is unavailable/failed so the caller can fall back to Whisper."""
    w = _get()
    if not w.available():
        return None
    wav = os.path.join(tempfile.gettempdir(), f"pk_{os.getpid()}_{threading.get_ident()}.wav")
    try:
        _write_wav(wav, samples, config.SAMPLE_RATE)
    except Exception:
        return None
    resp = w.request({"wav": wav}, timeout=60)
    try:
        os.remove(wav)
    except Exception:
        pass
    if not resp or not resp.get("ok"):
        if resp and resp.get("error"):
            config.dlog(f"[stt] parakeet worker error: {resp['error'][:120]}")
        return None
    return (resp.get("text") or "").strip()
