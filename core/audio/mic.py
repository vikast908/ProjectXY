"""Microphone capture (design §7).

`Recorder` = simple start/stop buffer (push-to-talk / headless tests).
`ContinuousListener` = open-mic: detect each utterance and fire `on_utterance(samples)`.

Voice-activity detection prefers a **neural VAD** (Silero, bundled with faster-whisper, run via
onnxruntime — no extra dep) and falls back to an energy threshold. Endpointing uses a generous
end-silence so a natural mid-thought pause doesn't cut the speaker off (semantic endpointing —
merging a trailing-off utterance with its continuation — lives in main.py, which has the transcript).

Barge-in (config.BARGE_IN): while the assistant is speaking, keep listening in an ECHO-AWARE mode —
require sustained speech above the measured echo floor to interrupt, so the mic doesn't trip on the
assistant's own voice. `on_barge()` fires the instant a barge is detected (stop the reply); the
utterance then completes and fires `on_utterance` as a fresh turn. Best with headphones.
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


# Noise-floor calibration is measured once and reused across every Start/Stop.
_cached_floor: float | None = None


def prewarm() -> None:
    """Open+close a short input stream once at startup to initialize PortAudio's host API
    (the first-ever stream open is the slow one on Windows)."""
    try:
        import sounddevice as sd
        with sd.InputStream(channels=1, samplerate=config.SAMPLE_RATE, dtype="float32",
                            blocksize=int(config.SAMPLE_RATE * 0.03)):
            pass
        config.dlog("[mic] prewarm ok")
    except Exception as e:
        config.dlog(f"[mic] prewarm skipped: {e}")


class _SileroVAD:
    """Thin wrapper over faster-whisper's bundled Silero VAD (onnxruntime). Per-frame speech
    probability on 512-sample @16kHz chunks. Stateless per call (fine — the caller smooths with
    speech/silence counters + a hangover)."""

    def __init__(self):
        from faster_whisper.vad import get_vad_model
        self._model = get_vad_model()

    def prob(self, frame) -> float:
        import numpy as np
        a = np.asarray(frame, dtype="float32").reshape(-1)
        if a.shape[0] < 512:
            a = np.pad(a, (0, 512 - a.shape[0]))
        elif a.shape[0] > 512:
            a = a[:512]
        out = self._model(a, num_samples=512)
        return float(np.asarray(out).reshape(-1)[-1])


def _make_vad():
    if not config.VAD_USE_SILERO:
        return None
    try:
        v = _SileroVAD()
        v.prob([0.0] * 512)          # probe once so a broken model fails now, not mid-utterance
        config.dlog("[mic] Silero VAD active")
        return v
    except Exception as e:
        config.dlog(f"[mic] Silero VAD unavailable ({e}); using energy VAD")
        return None


def _make_wake(log):
    """Acoustic wake model (openWakeWord, ONNX, local). Fed from the SAME frames the
    listener reads — never a second input stream. None = feature off / dep missing."""
    if not config.WAKE_ACOUSTIC:
        return None
    try:
        from openwakeword.model import Model
        try:                                   # ensure the pretrained model file exists
            from openwakeword.utils import download_models
            download_models([config.WAKE_MODEL])
        except Exception:
            pass
        m = Model(wakeword_models=[config.WAKE_MODEL], inference_framework="onnx")
        m.predict(__import__("numpy").zeros(1280, dtype="int16"))   # fail now, not mid-stream
        log(f"acoustic wake active ({config.WAKE_MODEL}, thr={config.WAKE_THRESHOLD})")
        return m
    except Exception as e:
        log(f"acoustic wake unavailable ({e})")
        return None


class ContinuousListener:
    def __init__(self, on_utterance, is_paused, is_speaking=None, on_barge=None, on_status=None,
                 on_level=None, on_wake=None,
                 samplerate: int = config.SAMPLE_RATE, silence_ms: int = config.VAD_SILENCE_MS,
                 min_speech_ms: int = config.VAD_MIN_SPEECH_MS, max_utter_ms: int = 15000,
                 preroll_ms: int = config.VAD_PREROLL_MS):
        self.on_utterance = on_utterance
        self.is_paused = is_paused                       # HARD pause (user asked to stop listening)
        self.is_speaking = is_speaking or (lambda: False)  # assistant producing output (barge window)
        self.on_barge = on_barge or (lambda: None)       # fired the instant a barge-in is detected
        self.on_status = on_status or (lambda _s: None)  # 'lost' / 'recovered' — mic device hot-swap
        self.on_level = on_level                         # coarse input level ~10Hz (voice-reactive orb)
        self.on_wake = on_wake                           # acoustic "hey jarvis" (openWakeWord tap)
        self.sr = samplerate
        self.silence_ms = silence_ms
        self.min_speech_ms = min_speech_ms
        self.max_utter_ms = max_utter_ms
        self.preroll_ms = preroll_ms
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._ok = False

    def start(self) -> bool:
        if not available():
            return False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)
        return self._ok

    def stop(self) -> None:
        self._stop.set()

    def _reopen(self, sd, block, log):
        """Device hot-swap recovery: the input stream died (headset unplug / Bluetooth
        switch). Keep retrying a reopen until it works or stop() is called. Every other
        attempt re-initializes PortAudio to re-scan the device list — but only while the
        assistant isn't producing audio (terminating PortAudio would cut its playback)."""
        import time
        attempt = 0
        while not self._stop.is_set():
            time.sleep(config.MIC_RECOVER_INTERVAL_S)
            attempt += 1
            if attempt % 2 == 0:
                try:
                    from core.audio import tts as _tts
                    if not _tts.busy():
                        sd._terminate(); sd._initialize()      # re-enumerate audio devices
                except Exception:
                    pass
            try:
                stream = sd.InputStream(channels=1, samplerate=self.sr,
                                        dtype="float32", blocksize=block)
                stream.start()
                log(f"mic recovered after {attempt} attempt(s)")
                return stream
            except Exception as e:
                if attempt == 1 or attempt % 10 == 0:
                    log(f"mic reopen failed (attempt {attempt}): {e}")
        return None

    def _run(self) -> None:
        global _cached_floor
        from collections import deque
        import numpy as np
        import sounddevice as sd

        block = 512                                       # 32ms @16kHz — matches Silero's chunk
        fm = int(round(1000 * block / self.sr))           # frame duration ms (~32)
        preroll = deque(maxlen=max(1, int(self.preroll_ms / fm)))

        def log(msg):
            config.dlog(f"[mic] {msg}")

        vad = _make_vad()
        wake = _make_wake(log) if self.on_wake else None
        wake_buf = np.zeros(0, dtype="float32")   # accumulates frames to openWakeWord's 1280-sample chunks
        wake_last = 0.0                           # monotonic time of the last wake fire (debounce)
        lvl_n, lvl_sent, lvl_t = 0, -1.0, 0.0     # level-stream throttle state

        try:
            stream = sd.InputStream(channels=1, samplerate=self.sr, dtype="float32", blocksize=block)
            stream.start()
        except Exception as e:
            log(f"listener could not open: {e}")
            print(f"[mic] continuous listener could not open: {e}")
            self._ready.set()
            return
        self._ok = True
        self._ready.set()

        buf, capturing, silence, speech = [], False, 0, 0
        echo_ema: float | None = None      # rolling estimate of the assistant's echo level
        barge_ms = 0                        # sustained over-the-assistant speech accumulated
        in_barge = False                    # currently capturing an utterance that barged in
        sec_peak, sec_n, session_peak = 0.0, 0, 0.0
        try:
            if _cached_floor is None:
                vals = []
                for _ in range(15):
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
            threshold = max(0.012, floor * 2.5)
            log(f"floor={floor:.4f} thr={threshold:.4f} vad={'silero' if vad else 'energy'} "
                f"silence_ms={self.silence_ms} barge={config.BARGE_IN}")

            while not self._stop.is_set():
                try:
                    d, _o = stream.read(block)
                except Exception as e:
                    # Input device vanished mid-session (unplug / BT switch). Without recovery
                    # the thread died silently while the orb still said "listening".
                    if not config.MIC_RECOVER:
                        raise
                    log(f"input stream died ({e}); attempting recovery")
                    try:
                        self.on_status("lost")
                    except Exception:
                        pass
                    try:
                        stream.stop(); stream.close()
                    except Exception:
                        pass
                    buf, capturing, silence, speech = [], False, 0, 0
                    preroll.clear(); echo_ema = None; barge_ms = 0; in_barge = False
                    new_stream = self._reopen(sd, block, log)
                    if new_stream is None:                 # stop() arrived while recovering
                        break
                    stream = new_stream
                    try:
                        self.on_status("recovered")
                    except Exception:
                        pass
                    continue
                frame = d.reshape(-1)
                if frame.size == 0:
                    continue
                rms = float(np.sqrt(np.mean(frame ** 2)))
                if not np.isfinite(rms):
                    continue
                session_peak = max(session_peak, rms)
                sec_peak = max(sec_peak, rms); sec_n += 1
                if sec_n >= 31:
                    log(f"rms peak(1s)={sec_peak:.4f} thr={threshold:.4f} cap={capturing} "
                        f"speaking={self.is_speaking()} paused={self.is_paused()}")
                    sec_peak, sec_n = 0.0, 0

                # speech decision: energy OR neural. Silero (run stateless per 512-frame) can
                # UNDER-detect and clip a short word below min_speech, so energy is the floor that
                # guarantees clear speech is captured; Silero only ADDS detections for quiet speech.
                loud = rms >= threshold
                is_speech = loud
                if vad is not None and not loud:
                    try:
                        is_speech = vad.prob(frame) >= config.VAD_SPEECH_PROB
                    except Exception:
                        is_speech = False

                # HARD pause → drop everything, don't hear the room
                if self.is_paused():
                    buf, capturing, silence, speech = [], False, 0, 0
                    preroll.clear(); echo_ema = None; barge_ms = 0; in_barge = False
                    wake_buf = wake_buf[:0]
                    continue

                # Level tap (voice-reactive orb): coarse, throttled to ~10Hz, only on change.
                if self.on_level is not None and config.MIC_LEVEL_STREAM:
                    lvl_n += 1
                    if lvl_n % 3 == 0:                          # every 3rd 32ms frame ≈ 10Hz
                        import time as _t
                        lvl = min(1.0, max(0.0, (rms - threshold * 0.5) / 0.12) ** 0.5)
                        now = _t.monotonic()
                        if abs(lvl - lvl_sent) > 0.04 or (now - lvl_t) > 0.5:
                            lvl_sent, lvl_t = lvl, now
                            try:
                                self.on_level(round(lvl, 3))
                            except Exception:
                                pass

                # Acoustic wake tap: runs even while the assistant speaks (that's its whole
                # point — the transcript gate is echo-gated then). Debounced 2s.
                if wake is not None:
                    wake_buf = np.concatenate([wake_buf, frame])
                    while wake_buf.shape[0] >= 1280:            # openWakeWord's 80ms chunk
                        chunk, wake_buf = wake_buf[:1280], wake_buf[1280:]
                        try:
                            scores = wake.predict(
                                (chunk * 32767.0).clip(-32768, 32767).astype("int16"))
                            score = max(scores.values()) if scores else 0.0
                        except Exception:
                            score = 0.0
                        if score >= config.WAKE_THRESHOLD:
                            import time as _t
                            if _t.monotonic() - wake_last > 2.0:
                                wake_last = _t.monotonic()
                                log(f"acoustic wake fired (score={score:.2f})")
                                try:
                                    self.on_wake()
                                except Exception as e:
                                    print(f"[mic] on_wake error: {e}")

                assistant = self.is_speaking() and not in_barge
                if assistant:
                    if not (config.BARGE_IN and self.on_barge):
                        # gated: don't capture while the assistant talks (no barge-in)
                        buf, capturing, silence, speech = [], False, 0, 0
                        preroll.clear(); echo_ema = None; barge_ms = 0
                        continue
                    # ECHO-AWARE barge detection: user must be clearly louder than the echo.
                    # Reference-informed (BARGE_ECHO_REF): we KNOW what the speaker is playing —
                    # when the playhead is momentarily silent (between words/sentences), whatever
                    # the mic hears is the USER, so the normal threshold applies; only during
                    # loud playback do we demand the conservative echo-scaled threshold.
                    echo_ema = rms if echo_ema is None else 0.9 * echo_ema + 0.1 * rms
                    ref = 1.0
                    if config.BARGE_ECHO_REF:
                        try:
                            from core.audio import tts as _tts
                            ref = _tts.playback_level()
                        except Exception:
                            ref = 1.0
                    thr = (threshold if ref < 0.01
                           else max(threshold, (echo_ema or 0.0) * config.BARGE_ECHO_FACTOR))
                    barge_ms = barge_ms + fm if (is_speech and rms > thr) else max(0, barge_ms - fm)
                    preroll.append(frame)
                    if barge_ms >= config.BARGE_MIN_MS:
                        log(f"BARGE-IN detected (barge_ms={barge_ms}, echo={echo_ema:.4f}, thr={thr:.4f})")
                        try:
                            self.on_barge()          # stop the assistant NOW
                        except Exception as e:
                            print(f"[mic] on_barge error: {e}")
                        in_barge = True
                        capturing = True; buf = list(preroll); speech = barge_ms; silence = 0
                    continue

                # NORMAL capture (assistant silent, or we've already barged in)
                if is_speech:
                    if not capturing:
                        capturing = True; buf = list(preroll); speech = 0
                    silence = 0; speech += fm; buf.append(frame)
                elif capturing:
                    silence += fm; buf.append(frame)
                    if silence >= self.silence_ms:
                        if speech >= self.min_speech_ms:
                            log(f"UTTERANCE emitted speech_ms={speech} barge={in_barge}")
                            self._emit(np.concatenate(buf))
                        else:
                            log(f"discarded short blip speech_ms={speech}")
                        buf, capturing, silence, speech = [], False, 0, 0
                        preroll.clear(); echo_ema = None; barge_ms = 0; in_barge = False
                else:
                    preroll.append(frame)

                if speech >= self.max_utter_ms and buf:
                    log(f"UTTERANCE emitted (max) speech_ms={speech}")
                    self._emit(np.concatenate(buf))
                    buf, capturing, silence, speech = [], False, 0, 0
                    preroll.clear(); echo_ema = None; barge_ms = 0; in_barge = False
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
