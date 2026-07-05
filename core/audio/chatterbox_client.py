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


def _segment(a, sr, max_s=18.0):
    """Trim leading/trailing silence and cap length — bounds the dereverb/denoise compute and gives
    Chatterbox a tight ~voice-only reference."""
    import numpy as np
    if a.size == 0:
        return a
    win = max(1, int(sr * 0.02))
    env = np.convolve(np.abs(a), np.ones(win) / win, mode="same")
    thr = max(float(env.max()) * 0.04, 1e-4)
    idx = np.where(env > thr)[0]
    if idx.size:
        a = a[idx[0]:idx[-1] + 1]
    cap = int(max_s * sr)
    return a[:cap] if a.size > cap else a


def _clean_audio(a, sr):
    """Dereverb (WPE) + denoise + high-pass + normalize so a cloned voice isn't echoey/noisy."""
    import numpy as np
    a = np.asarray(a, dtype=np.float32).reshape(-1)
    if a.size == 0:
        return a
    a = _segment(a, sr)
    try:
        from scipy.signal import butter, sosfilt
        a = sosfilt(butter(4, 85.0 / (sr * 0.5), btype="high", output="sos"), a).astype(np.float32)
    except Exception:
        pass
    try:                                        # WPE dereverberation — removes the echo/room tail
        from nara_wpe.wpe import wpe
        from nara_wpe.utils import stft, istft
        Y = stft(a[None, :], size=512, shift=128)               # (1, T, F)
        Y = np.ascontiguousarray(np.transpose(Y, (2, 0, 1)))    # (F, 1, T)
        Z = wpe(Y, taps=10, delay=3, iterations=3)
        z = istft(np.transpose(Z, (1, 2, 0)), size=512, shift=128)   # (1, samples)
        a = np.asarray(z, dtype=np.float32).reshape(-1)
    except Exception as e:
        config.dlog(f"[tts] wpe dereverb skipped: {e}")
    try:                                        # residual stationary/background noise
        import noisereduce as nr
        a = nr.reduce_noise(y=a, sr=sr, stationary=False, prop_decrease=0.85).astype(np.float32)
    except Exception as e:
        config.dlog(f"[tts] denoise skipped: {e}")
    peak = float(np.max(np.abs(a))) if a.size else 0.0
    if peak > 1e-6:
        a = (a * (0.95 / peak)).astype(np.float32)
    return a


def _ensure_wav(ref: str) -> str:
    """Prepare a clone reference: decode ANY format (.wav/.m4a/.mp3/…) to 24k mono, CLEAN it
    (dereverb + denoise + trim/normalize, unless TTS_CLONE_CLEAN=0), and write a temp wav for
    Chatterbox. Cached by (path, mtime). Returns the original path if preparation isn't possible."""
    if not ref or not os.path.isfile(ref):
        return ref or ""
    try:
        key = (os.path.abspath(ref), int(os.path.getmtime(ref)))
    except Exception:
        key = (ref, 0)
    cached = _wav_cache.get(key)
    if cached and os.path.isfile(cached):
        return cached
    import numpy as np  # noqa: F401
    import soundfile as sf
    tag = abs(hash(key)) & 0xffffffff
    dst = os.path.join(tempfile.gettempdir(), f"clone_{tag}_c2.wav")
    raw = os.path.join(tempfile.gettempdir(), f"clone_{tag}_raw.wav")
    src, exe = ref, _ffmpeg_exe()
    if exe:                                     # decode+resample ANY format → 24k mono wav
        try:
            r = subprocess.run([exe, "-y", "-i", ref, "-ac", "1", "-ar", "24000", raw],
                               capture_output=True, timeout=90)
            if r.returncode == 0 and os.path.isfile(raw):
                src = raw
        except Exception:
            pass
    try:
        audio, sr = sf.read(src, dtype="float32")
    except Exception as e:
        config.dlog(f"[tts] clone ref read failed ({e}); using original path")
        return ref
    if getattr(audio, "ndim", 1) > 1:
        audio = audio.mean(axis=1)
    if config.TTS_CLONE_CLEAN:
        try:
            audio = _clean_audio(audio, sr)
            config.dlog(f"[tts] clone ref cleaned (dereverb+denoise): {os.path.basename(ref)}")
        except Exception as e:
            config.dlog(f"[tts] clone cleanup failed ({e}); using raw audio")
    try:
        sf.write(dst, audio, sr)
    except Exception as e:
        config.dlog(f"[tts] clone write failed: {e}")
        return ref
    try:
        if os.path.isfile(raw):
            os.remove(raw)
    except Exception:
        pass
    _wav_cache[key] = dst
    return dst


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
