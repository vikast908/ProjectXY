"""Wake-word listener via openWakeWord (open source, local, no API key).

Ships a pretrained "hey_jarvis" model. Fully on-device (ONNX). Lazy — runs in a
background thread and invokes `on_wake` on detection.

NOTE: this module is not yet wired into main.py (continuous mode is a code gap
left open on purpose). To enable: start a WakeWordListener whose on_wake kicks
off a VAD-delimited listen turn.
"""
from __future__ import annotations

import threading

from core import config


def available() -> bool:
    try:
        import openwakeword  # noqa: F401
        return True
    except Exception:
        return False


class WakeWordListener:
    def __init__(self, on_wake, model_name: str | None = None, threshold: float | None = None):
        self.on_wake = on_wake
        self.model_name = model_name or config.WAKE_MODEL
        self.threshold = config.WAKE_THRESHOLD if threshold is None else threshold
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        if not available():
            return False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        try:
            import numpy as np
            import sounddevice as sd
            from openwakeword.model import Model
            try:                                   # ensure pretrained models exist
                from openwakeword.utils import download_models
                download_models()
            except Exception:
                pass

            oww = Model(wakeword_models=[self.model_name])
            frame = 1280                            # 80ms @ 16kHz (openWakeWord's expected size)
            with sd.InputStream(channels=1, samplerate=16000, dtype="int16",
                                blocksize=frame) as stream:
                while not self._stop.is_set():
                    audio, _ = stream.read(frame)
                    scores = oww.predict(np.squeeze(audio))
                    if scores.get(self.model_name, 0.0) >= self.threshold:
                        self.on_wake()
                        self._stop.wait(1.0)        # debounce
        except Exception as e:
            print(f"[wakeword] listener stopped: {e}")
