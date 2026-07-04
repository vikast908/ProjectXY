"""Microphone capture for push-to-talk (Phase 1). Lazy deps: sounddevice, numpy.

Records raw float32 mono @ SAMPLE_RATE between start()/stop(). VAD/endpointing
is only needed for wake-word/continuous mode (Phase 3); push-to-talk delimits
the utterance for us.
"""
from __future__ import annotations

import threading

from core import config


def available() -> bool:
    try:
        import numpy  # noqa: F401
        import sounddevice  # noqa: F401
        return True
    except Exception:
        return False


# Noise-floor calibration is measured once and reused across every Start/Stop, so
# repeat "Start listening" clicks begin capturing immediately (no ~0.45s recalibrate).
_cached_floor: float | None = None


def prewarm() -> None:
    """Open+close a short input stream once at startup to initialize PortAudio's
    host API. The first-ever stream open is the slow one (hundreds of ms on
    Windows); paying it here means the first real Start listening is snappy."""
    try:
        import sounddevice as sd
        with sd.InputStream(channels=1, samplerate=config.SAMPLE_RATE, dtype="float32",
                            blocksize=int(config.SAMPLE_RATE * 0.03)):
            pass
        config.dlog("[mic] prewarm ok")
    except Exception as e:
        config.dlog(f"[mic] prewarm skipped: {e}")


class Recorder:
    def __init__(self, samplerate: int = config.SAMPLE_RATE):
        self.samplerate = samplerate
        self._stream = None
        self._frames: list = []

    def start(self) -> bool:
        try:
            import numpy as np  # noqa: F401
            import sounddevice as sd
        except Exception:
            return False
        self._frames = []

        def _cb(indata, frames, time_info, status):  # noqa: ANN001
            self._frames.append(indata.copy())

        self._stream = sd.InputStream(
            channels=1, samplerate=self.samplerate, dtype="float32", callback=_cb
        )
        self._stream.start()
        return True

    def stop(self):
        """Stop recording; return a 1-D float32 numpy array (or None)."""
        if self._stream is None:
            return None
        try:
            self._stream.stop()
            self._stream.close()
        finally:
            self._stream = None
        if not self._frames:
            return None
        import numpy as np
        return np.concatenate(self._frames, axis=0).reshape(-1)


class ContinuousListener:
    """Open-mic listening (design §7, Phase-3 style): keep the mic open and use
    energy-based VAD to auto-detect each utterance, firing `on_utterance(samples)`
    when the user pauses. `is_paused()` gates capture while the agent is speaking
    or busy (so it doesn't hear its own voice). Runs in a background thread.
    """

    def __init__(self, on_utterance, is_paused, samplerate: int = config.SAMPLE_RATE,
                 silence_ms: int = config.VAD_SILENCE_MS, min_speech_ms: int = 300,
                 max_utter_ms: int = 15000, preroll_ms: int = config.VAD_PREROLL_MS):
        self.on_utterance = on_utterance
        self.is_paused = is_paused
        self.sr = samplerate
        self.silence_ms = silence_ms
        self.min_speech_ms = min_speech_ms
        self.max_utter_ms = max_utter_ms
        self.preroll_ms = preroll_ms
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()   # set once the stream opens (or fails)
        self._ok = False                  # did the audio stream actually open?

    def start(self) -> bool:
        """Start the listener thread and return True only once the audio stream has
        actually opened — so callers don't show 'listening' while the mic is dead.
        Blocks briefly; call via asyncio.to_thread from the event loop."""
        if not available():
            return False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)
        return self._ok

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        global _cached_floor
        from collections import deque
        import numpy as np
        import sounddevice as sd
        block = int(self.sr * 0.03)          # 30ms frames
        preroll = deque(maxlen=max(1, int(self.preroll_ms / 30)))   # audio before onset

        def log(msg):
            config.dlog(f"[mic] {msg}")

        # ONE stream for the whole session — no separate calibration stream, no
        # per-Start teardown/reopen. Opening the mic twice per Start (old code) was
        # the bulk of the Start lag on Windows.
        try:
            stream = sd.InputStream(channels=1, samplerate=self.sr, dtype="float32", blocksize=block)
            stream.start()
        except Exception as e:
            log(f"listener could not open: {e}")
            print(f"[mic] continuous listener could not open: {e}")
            self._ready.set()            # signal start(): open FAILED
            return
        self._ok = True
        self._ready.set()                # signal start(): stream is live

        buf, speaking, silence, speech = [], False, 0, 0
        sec_peak, sec_n, session_peak = 0.0, 0, 0.0
        try:
            # Calibrate the noise floor ONCE (then cache it). Subsequent Starts reuse
            # it and begin capturing on the first frame — Start feels instant.
            if _cached_floor is None:
                vals = []
                for _ in range(15):          # ~0.45s, only the very first Start
                    if self._stop.is_set():
                        break
                    d, _o = stream.read(block)
                    seg = d.reshape(-1)
                    if seg.size:
                        v = float(np.sqrt(np.mean(seg ** 2)))
                        if np.isfinite(v):
                            vals.append(v)
                if vals:
                    vals.sort(); _cached_floor = vals[len(vals) // 2]
            floor = _cached_floor if _cached_floor is not None else 0.01
            threshold = max(0.012, floor * 2.5)   # above ambient, below normal speech
            log(f"noise floor={floor:.4f} threshold={threshold:.4f} (cached={_cached_floor is not None})")

            while not self._stop.is_set():
                d, _o = stream.read(block)
                frame = d.reshape(-1)
                if frame.size == 0:
                    continue
                rms = float(np.sqrt(np.mean(frame ** 2)))
                if not np.isfinite(rms):     # device glitch → don't poison state
                    continue
                session_peak = max(session_peak, rms)
                sec_peak = max(sec_peak, rms); sec_n += 1
                if sec_n >= 33:              # ~1s
                    log(f"rms peak(1s)={sec_peak:.4f} thr={threshold:.4f} speaking={speaking} paused={self.is_paused()}")
                    sec_peak, sec_n = 0.0, 0
                if self.is_paused():
                    buf, speaking, silence, speech = [], False, 0, 0
                    preroll.clear()          # don't carry the agent's own voice into the next utterance
                    continue
                if rms >= threshold:
                    if not speaking:         # onset: seed with pre-roll so the word start isn't clipped
                        speaking = True; buf = list(preroll); speech = 0
                    silence = 0; speech += 30; buf.append(frame)
                elif speaking:
                    silence += 30; buf.append(frame)
                    if silence >= self.silence_ms:
                        # End of segment. Emit if it was long enough to be speech;
                        # otherwise ABANDON it (a click/cough blip) — never latch
                        # speaking=True and buffer silence forever.
                        if speech >= self.min_speech_ms:
                            log(f"UTTERANCE emitted speech_ms={speech} (+{len(preroll)*30}ms preroll)")
                            self._emit(np.concatenate(buf))
                        else:
                            log(f"discarded short blip speech_ms={speech}")
                        buf, speaking, silence, speech = [], False, 0, 0
                        preroll.clear()
                else:
                    preroll.append(frame)    # rolling context while idle
                if speech >= self.max_utter_ms and buf:
                    log(f"UTTERANCE emitted (max) speech_ms={speech}")
                    self._emit(np.concatenate(buf)); buf, speaking, silence, speech = [], False, 0, 0
                    preroll.clear()
        except Exception as e:
            log(f"listener error: {e}")
            print(f"[mic] continuous listener stopped: {e}")
        finally:
            try:
                stream.stop(); stream.close()
            except Exception:
                pass
            log(f"listener stopped (session peak rms={session_peak:.4f})")

    def _emit(self, samples) -> None:
        try:
            self.on_utterance(samples)
        except Exception as e:
            print(f"[mic] utterance callback error: {e}")
