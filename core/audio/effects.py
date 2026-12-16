"""Local voice effects for TTS output — pure numpy, no extra deps (design §7).

Operates on float32 mono audio at Kokoro's 24 kHz. `apply(name, audio)` runs a named
effect/preset; unknown/`none` returns the audio unchanged. Primitives (pitch, echo,
reverb, ring-mod, band-pass, tremolo, distortion) compose into presets (horror, drama,
radio, whisper). Speed is handled separately by Kokoro's native `speed` param (cleaner).
"""
from __future__ import annotations

import numpy as np

SR = 24000
_RNG = np.random.RandomState(1234)   # fixed seed → deterministic reverb/noise tails


def _norm(a: np.ndarray, peak: float = 0.97) -> np.ndarray:
    a = np.asarray(a, dtype=np.float32)
    m = float(np.max(np.abs(a))) if a.size else 0.0
    if m > peak:
        a = a * (peak / m)
    return a.astype(np.float32)


def _fftconv(a: np.ndarray, k: np.ndarray) -> np.ndarray:
    n = len(a) + len(k) - 1
    nf = 1 << (n - 1).bit_length()
    y = np.fft.irfft(np.fft.rfft(a, nf) * np.fft.rfft(k, nf), nf)[:len(a)]
    return y.astype(np.float32)


# --- primitives --------------------------------------------------------------
def _time_stretch(x: np.ndarray, stretch: float, frame: int = 1024) -> np.ndarray:
    """OLA time-stretch: stretch>1 => longer/slower, <1 => shorter/faster (pitch kept)."""
    if abs(stretch - 1.0) < 1e-3 or len(x) < frame:
        return x.astype(np.float32)
    win = np.hanning(frame).astype(np.float32)
    ha = frame // 4
    hs = max(1, int(round(ha * stretch)))
    n_frames = 1 + (len(x) - frame) // ha
    out = np.zeros(n_frames * hs + frame, dtype=np.float32)
    ws = np.zeros_like(out)
    for i in range(n_frames):
        g = x[i * ha:i * ha + frame] * win
        s = i * hs
        out[s:s + frame] += g
        ws[s:s + frame] += win
    ws[ws < 1e-6] = 1e-6
    return (out / ws).astype(np.float32)


def _pitch(x: np.ndarray, semitones: float) -> np.ndarray:
    """Shift pitch by `semitones` WITHOUT changing duration (time-stretch + resample)."""
    if abs(semitones) < 1e-3:
        return x.astype(np.float32)
    factor = 2.0 ** (semitones / 12.0)               # >1 = higher
    st = _time_stretch(x, factor)                    # change length by `factor`, keep pitch
    idx = np.linspace(0, len(st) - 1, max(1, int(round(len(st) / factor))))
    y = np.interp(idx, np.arange(len(st)), st).astype(np.float32)
    if len(y) < len(x):                              # keep length stable for the caller
        y = np.pad(y, (0, len(x) - len(y)))
    return y[:len(x)]


def _echo(x: np.ndarray, delay: float = 0.22, decay: float = 0.45, repeats: int = 3, sr: int = SR) -> np.ndarray:
    y = x.astype(np.float32).copy()
    d = int(sr * delay)
    for k in range(1, repeats + 1):
        s = d * k
        if s >= len(x):
            break
        y[s:] += (decay ** k) * x[:len(x) - s]
    return _norm(y)


def _reverb(x: np.ndarray, dur: float = 0.35, wet: float = 0.32, decay: float = 6.0, sr: int = SR) -> np.ndarray:
    n = int(sr * dur)
    ir = (_RNG.randn(n) * np.exp(-np.linspace(0, decay, n))).astype(np.float32)
    ir[0] = 1.0
    wetsig = _fftconv(x.astype(np.float32), ir)
    return _norm((1 - wet) * x + wet * wetsig)


def _robot(x: np.ndarray, carrier: float = 55.0, sr: int = SR) -> np.ndarray:
    t = np.arange(len(x)) / sr
    return _norm(x.astype(np.float32) * (0.5 + 0.5 * np.sign(np.sin(2 * np.pi * carrier * t))).astype(np.float32))


def _tremolo(x: np.ndarray, rate: float = 5.5, depth: float = 0.5, sr: int = SR) -> np.ndarray:
    t = np.arange(len(x)) / sr
    lfo = (1 - depth) + depth * (0.5 + 0.5 * np.sin(2 * np.pi * rate * t))
    return (x.astype(np.float32) * lfo).astype(np.float32)


def _bandpass(x: np.ndarray, lo: float, hi: float, sr: int = SR) -> np.ndarray:
    """Brick-wall band-pass via rFFT (fine for a voice 'phone/radio' effect)."""
    n = len(x)
    spec = np.fft.rfft(x.astype(np.float32))
    freqs = np.fft.rfftfreq(n, 1 / sr)
    spec[(freqs < lo) | (freqs > hi)] = 0
    return np.fft.irfft(spec, n).astype(np.float32)


def _distort(x: np.ndarray, drive: float = 2.5) -> np.ndarray:
    return np.tanh(drive * x.astype(np.float32)).astype(np.float32)


def _noise(x: np.ndarray, amount: float = 0.015) -> np.ndarray:
    return (x.astype(np.float32) + amount * _RNG.randn(len(x)).astype(np.float32)).astype(np.float32)


# --- presets -----------------------------------------------------------------
def _telephone(x, sr: int = SR):
    return _norm(_distort(_bandpass(x, 300, 3400, sr=sr), 1.6))


def _radio(x, sr: int = SR):
    return _norm(_noise(_distort(_bandpass(x, 200, 5000, sr=sr), 2.0), 0.02))


def _horror(x, sr: int = SR):
    return _norm(_tremolo(_reverb(_pitch(x, -3.5), dur=0.6, wet=0.4, decay=4.0, sr=sr), rate=6.0, depth=0.35, sr=sr))


def _drama(x, sr: int = SR):
    return _norm(_reverb(_pitch(x, -1.0), dur=0.5, wet=0.35, decay=5.0, sr=sr))


def _whisper(x, sr: int = SR):
    hp = x.astype(np.float32) - _bandpass(x, 0, 800, sr=sr)        # keep highs (breathy)
    return _norm(0.6 * _noise(hp, 0.03))


_EFFECTS = {
    "none": lambda a, sr=SR: a,
    "deep": lambda a, sr=SR: _norm(_pitch(a, -4.5)),
    "chipmunk": lambda a, sr=SR: _norm(_pitch(a, 5.0)),
    "echo": lambda a, sr=SR: _echo(a, sr=sr),
    "reverb": lambda a, sr=SR: _reverb(a, sr=sr),
    "robot": lambda a, sr=SR: _robot(a, sr=sr),
    "telephone": _telephone,
    "radio": _radio,
    "horror": _horror,
    "drama": _drama,
    "whisper": _whisper,
}

# (id, label) for the UI picker — order matters.
CATALOG = [
    ("none", "None"), ("deep", "Deep"), ("chipmunk", "Chipmunk"), ("echo", "Echo"),
    ("reverb", "Reverb"), ("robot", "Robot"), ("telephone", "Telephone"),
    ("radio", "Radio"), ("drama", "Drama"), ("horror", "Horror"), ("whisper", "Whisper"),
]


def names() -> list[str]:
    return [k for k, _ in CATALOG]


def apply(name: str, audio: np.ndarray, sr: int = SR) -> np.ndarray:
    fn = _EFFECTS.get((name or "none").lower())
    if fn is None:
        return audio.astype(np.float32)
    try:
        out = fn(audio, sr=sr)
        return np.ascontiguousarray(out, dtype=np.float32)
    except Exception:
        return audio.astype(np.float32)      # never let an effect break playback
