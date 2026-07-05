"""Audio ducking — lower OTHER apps' volume while the assistant speaks (design §7).

Windows per-session volumes via pycaw (WASAPI). duck() remembers each session's
volume and scales it by config.DUCK_FACTOR; restore() puts every touched session
back. Sessions are re-enumerated on every duck so newly-started players are
caught. Fully best-effort: any COM hiccup leaves volumes alone, and restore() is
also called at shutdown so nothing stays quiet if the core dies mid-reply.

Not installed / flag off → every call is a no-op (voice keeps working).
"""
from __future__ import annotations

import os
import threading

from core import config

_lock = threading.Lock()
_ducked: dict = {}          # session id -> (volume_iface, original_level)


def available() -> bool:
    if not config.DUCK_OTHERS:
        return False
    try:
        import pycaw.pycaw  # noqa: F401
        return True
    except Exception:
        return False


def duck() -> None:
    """Scale down every OTHER app's audio session. Safe to call repeatedly."""
    if not available():
        return
    try:
        import comtypes
        comtypes.CoInitialize()        # this runs on a worker thread — needs its own apartment
    except Exception:
        pass
    try:
        from pycaw.pycaw import AudioUtilities
        me = os.getpid()
        with _lock:
            for s in AudioUtilities.GetAllSessions():
                try:
                    proc = s.Process
                    if proc is None or proc.pid == me:
                        continue
                    sid = s.InstanceIdentifier or f"pid:{proc.pid}"
                    if sid in _ducked:
                        continue
                    vol = s.SimpleAudioVolume
                    orig = vol.GetMasterVolume()
                    if orig <= 0.01:
                        continue
                    vol.SetMasterVolume(max(0.0, min(1.0, orig * config.DUCK_FACTOR)), None)
                    _ducked[sid] = (vol, orig)
                except Exception:
                    continue
    except Exception as e:
        config.dlog(f"[duck] duck failed: {e}")


def restore() -> None:
    """Put every ducked session back to its original volume."""
    if not _ducked:
        return
    with _lock:
        for _sid, (vol, orig) in list(_ducked.items()):
            try:
                vol.SetMasterVolume(orig, None)
            except Exception:
                pass
        _ducked.clear()
