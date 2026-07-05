"""Client to the isolated Chatterbox TTS worker (design §7). Chatterbox is the most natural local
voice and supports voice cloning, but its deps conflict with ours — so it runs in its own venv
(config.CHATTERBOX_VENV, created by scripts/setup_chatterbox.ps1) and we talk to it over stdio.
Falls back cleanly (available()=False → tts.py uses Kokoro) when not installed."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading

from core import config
from core.audio.worker import Worker

_worker: Worker | None = None
_lock = threading.Lock()
_wav_cache: dict = {}          # (abspath, mtime) -> transcoded temp wav, so we convert a ref once


def _cleanup_stale_wavs() -> None:
    """Remove transcoded clone_*.wav left in %TEMP% by previous sessions (the cache is per-process,
    so at import time any existing ones are stale). Best-effort."""
    try:
        import glob
        for f in glob.glob(os.path.join(tempfile.gettempdir(), "clone_*.wav")):
            try:
                os.remove(f)
            except Exception:
                pass
    except Exception:
        pass


def _ffmpeg_exe() -> str | None:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()   # bundled binary, no system install needed
    except Exception:
        return shutil.which("ffmpeg")


def _ensure_wav(ref: str) -> str:
    """Chatterbox reads a .wav reference. Transcode any other format (.m4a/.mp3/.flac/.ogg/…) to a
    temp wav via bundled ffmpeg, cached by (path, mtime). Returns the original path if it's already
    wav, missing, or conversion isn't possible."""
    if not ref or not os.path.isfile(ref) or ref.lower().endswith(".wav"):
        return ref or ""
    try:
        key = (os.path.abspath(ref), int(os.path.getmtime(ref)))
    except Exception:
        key = (ref, 0)
    cached = _wav_cache.get(key)
    if cached and os.path.isfile(cached):
        return cached
    exe = _ffmpeg_exe()
    if not exe:
        config.dlog("[tts] no ffmpeg to convert clone ref; passing original path")
        return ref
    dst = os.path.join(tempfile.gettempdir(), f"clone_{abs(hash(key)) & 0xffffffff}.wav")
    try:
        r = subprocess.run([exe, "-y", "-i", ref, "-ac", "1", "-ar", "24000", dst],
                           capture_output=True, timeout=90)
        if r.returncode == 0 and os.path.isfile(dst):
            _wav_cache[key] = dst
            config.dlog(f"[tts] clone ref transcoded {os.path.basename(ref)} -> wav")
            return dst
        config.dlog(f"[tts] ffmpeg convert failed rc={r.returncode}")
    except Exception as e:
        config.dlog(f"[tts] clone ref convert error: {e}")
    return ref


def _get() -> Worker:
    global _worker
    with _lock:                      # avoid a double-spawn race (two workers → wasted VRAM)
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
    ref = _ensure_wav(clone_ref or "")            # accept .m4a/.mp3/… → wav for Chatterbox
    out = os.path.join(tempfile.gettempdir(), f"cbx_{os.getpid()}_{threading.get_ident()}.f32")
    resp = w.request({"text": text, "ref": ref, "out": out}, timeout=45)   # bound a hang → kokoro fallback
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


_cleanup_stale_wavs()   # clear last session's transcoded clone wavs on first import
