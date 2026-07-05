"""Earcons — tiny synthesized feedback sounds (design §7 polish).

A voice assistant must confirm state changes SONICALLY (the user often isn't
looking at the orb): mic opened, request accepted, error, ready. All tones are
generated with numpy at import-cost zero (lazy, cached) — no audio assets, no
deps beyond what the core already has. Played through tts.chime() so they share
the speaker pipeline and are purged by tts.stop() like any queued audio.

Kinds: listen (mic open / wake), off (mic closed), ack (utterance accepted),
error (turn failed), ready (boot warm complete).
"""
from __future__ import annotations

SR = 24000
_cache: dict = {}


def _tone(freqs, dur, amp=0.18, decay=6.0):
    """A soft sine mix with exponential decay — short, unobtrusive, no clicks."""
    import numpy as np
    t = np.linspace(0, dur, int(SR * dur), endpoint=False)
    a = np.zeros_like(t)
    for f in freqs:
        a += np.sin(2 * np.pi * f * t)
    a *= amp / max(1, len(freqs))
    a *= np.exp(-decay * t)
    # 3ms fade-in guards the onset click
    n = max(1, int(SR * 0.003))
    a[:n] *= np.linspace(0, 1, n)
    return a.astype("float32")


def _concat(*parts):
    import numpy as np
    return np.concatenate(parts)


def get(kind: str):
    """(audio float32 @24k, SR) for an earcon kind — or None for unknown kinds."""
    if kind in _cache:
        return _cache[kind]
    try:
        if kind == "listen":            # two rising blips: "I'm listening"
            a = _concat(_tone([880], 0.09), _tone([1318], 0.12))
        elif kind == "off":             # falling blip: mic closed
            a = _concat(_tone([1318], 0.08), _tone([880], 0.11))
        elif kind == "ack":             # single soft tick: got it, working
            a = _tone([1046], 0.07, amp=0.14)
        elif kind == "error":           # descending minor pair: something failed
            a = _concat(_tone([620], 0.12), _tone([466], 0.18))
        elif kind == "ready":           # gentle major arpeggio: all systems warm
            a = _concat(_tone([784], 0.09), _tone([988], 0.09), _tone([1318], 0.16))
        else:
            return None
    except Exception:
        return None
    _cache[kind] = (a, SR)
    return _cache[kind]
