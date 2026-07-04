"""Interruptible text-to-speech on a dedicated speaker thread (design.md §7).

Backends (first available wins):
  1. Kokoro  — natural, local (needs Python 3.11/3.12; won't build on 3.13)
  2. SAPI    — Windows voices via comtypes; ASYNC speak + purge = instant Stop
  3. pyttsx3 — last-resort SAPI wrapper (not mid-utterance interruptible)

The core enqueues sentences with speak(); stop() purges current speech AND the
queue instantly. is_speaking() drives the orb's "speaking" animation.
"""
from __future__ import annotations

import queue
import re
import threading

from core import config

# --- speech sanitizer --------------------------------------------------------
# The model produces markdown despite the prompt; the panel renders it, but the
# voice must never read "asterisk asterisk" aloud. Applied to every speak() call.
_MD_RULES = [
    (re.compile(r"```+[a-zA-Z]*"), " "),                    # code-fence lines
    (re.compile(r"`([^`]*)`"), r"\1"),                      # `inline code`
    (re.compile(r"\*{1,3}([^*]+)\*{1,3}"), r"\1"),          # **bold** / *italic*
    (re.compile(r"(?<![A-Za-z0-9])_{1,3}([^_]+)_{1,3}(?![A-Za-z0-9])"), r"\1"),  # _emphasis_
    (re.compile(r"\[([^\]]+)\]\([^)]*\)"), r"\1"),          # [text](url) -> text
    (re.compile(r"^\s{0,3}#{1,6}\s+", re.M), ""),           # # headings
    (re.compile(r"^\s*[-*•▪◦]\s+", re.M), ""),              # bullet markers
    (re.compile(r"[*`~>•▪◦]"), " "),                        # markdown stragglers (keep # and | — e.g. "C#", "a|b")
]
_HAS_WORD = re.compile(r"[A-Za-z0-9]")


def clean_for_speech(text: str) -> str:
    """Strip markdown/formatting so TTS reads words, not symbols."""
    s = text or ""
    for pat, rep in _MD_RULES:
        s = pat.sub(rep, s)
    return re.sub(r"\s+", " ", s).strip()   # newlines too — TTS wants one flat sentence

_backend: str | None = None
_thread: threading.Thread | None = None
_q: "queue.Queue" = queue.Queue()          # items are (text, gen) tuples, or None to stop the worker
_stop = threading.Event()                  # mid-utterance interrupt flag
_speaking = threading.Event()
_gen = 0                                   # bumped on stop(); sentences queued before a stop are stale
_spk_lock = threading.Lock()               # makes gen-check + speaking-start atomic vs stop()
_kpipeline = None


def _resolve() -> str | None:
    global _backend
    if _backend is not None:
        return _backend or None
    for probe, name in (
        (lambda: (__import__("kokoro"), __import__("sounddevice")), "kokoro"),
        (lambda: __import__("comtypes.client"), "sapi"),
        (lambda: __import__("pyttsx3"), "pyttsx3"),
    ):
        try:
            probe(); _backend = name; return name
        except Exception:
            continue
    _backend = ""
    return None


def available() -> bool:
    return _resolve() is not None


def backend_name() -> str:
    return _resolve() or "none"


def is_speaking() -> bool:
    return _speaking.is_set()


def busy() -> bool:
    """True while any reply audio is pending — currently speaking OR sentences still
    queued. Used to gate the open mic for the WHOLE reply (not per-sentence)."""
    return _speaking.is_set() or not _q.empty()


def _ensure_thread() -> None:
    global _thread
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_run, daemon=True)
        _thread.start()


def speak(text: str) -> None:
    """Enqueue a sentence for speech (non-blocking). Text is cleaned for speech;
    sentences that are pure formatting (no words) are dropped entirely."""
    if not text or not available():
        return
    text = clean_for_speech(text)
    if not _HAS_WORD.search(text):
        return
    config.dlog(f"[tts] enqueue {text[:60]!r}")
    _ensure_thread()
    _q.put((text, _gen))


def stop() -> None:
    """Purge the current utterance and everything queued — instantly. Bumping _gen
    under the lock makes already-queued sentences stale and any in-flight speak abort,
    with no race window vs the worker (see _run)."""
    global _gen
    config.dlog("[tts] stop()")
    with _spk_lock:
        _gen += 1            # sentences enqueued before now are stale → worker discards them
        _stop.set()          # abort the currently-playing utterance, if any
        try:
            while True:
                _q.get_nowait(); _q.task_done()
        except queue.Empty:
            pass


def _run() -> None:
    backend = _resolve()
    config.dlog(f"[tts] worker start, backend={backend}")
    voice = None
    try:
        if backend == "sapi":
            import comtypes
            comtypes.CoInitialize()          # this worker thread needs its own COM apartment
            import comtypes.client
            voice = comtypes.client.CreateObject("SAPI.SpVoice")
    except Exception as e:
        config.dlog(f"[tts] SAPI init failed: {e}")
        print(f"[tts] SAPI init failed: {e}")
        voice = None

    while True:
        item = _q.get()
        if item is None:
            _q.task_done(); break
        text, gen = item
        # Atomically: if this sentence predates a stop, discard it; otherwise clear the
        # interrupt flag and mark speaking. stop() bumps _gen + sets _stop under the same
        # lock, so there's no window where a purged sentence still gets spoken.
        with _spk_lock:
            if gen != _gen:                  # queued before a stop → discard, don't speak
                _q.task_done()
                continue
            _stop.clear()
            _speaking.set()
        config.dlog(f"[tts] speaking {text[:60]!r} via {backend}")
        try:
            if backend == "sapi" and voice is not None:
                voice.Speak(text, 1)                 # SVSFlagsAsync
                while not voice.WaitUntilDone(80):
                    if _stop.is_set():
                        voice.Speak("", 2)            # SVSFPurgeBeforeSpeak
                        break
            elif backend == "kokoro":
                _speak_kokoro(text)
            elif backend == "pyttsx3":
                _speak_pyttsx3(text)
        except Exception as e:
            config.dlog(f"[tts] speak error ({backend}): {e}")
            print(f"[tts] speak failed ({backend}): {e}")
        _speaking.clear()                    # a pending _stop is cleared when the next valid sentence starts
        config.dlog("[tts] finished utterance")
        _q.task_done()


def warm() -> None:
    """Preload the backend's model so the first speak isn't slow. Best-effort."""
    if _resolve() != "kokoro":
        return
    global _kpipeline
    try:
        from kokoro import KPipeline
        if _kpipeline is None:
            _kpipeline = KPipeline(lang_code="a")
        for _ in _kpipeline("warming up", voice="af_heart"):
            break
    except Exception:
        pass


def _speak_kokoro(text: str) -> None:
    global _kpipeline
    import time
    import numpy as np
    import sounddevice as sd
    if _kpipeline is None:
        from kokoro import KPipeline
        _kpipeline = KPipeline(lang_code="a")
    chunks = [np.asarray(a, dtype="float32") for _g, _p, a in _kpipeline(text, voice="af_heart")]
    if not chunks or _stop.is_set():        # stopped during synthesis: don't start playback
        return
    audio = np.concatenate(chunks)
    sd.play(audio, 24000)
    remaining = len(audio) / 24000.0 + 0.1      # deterministic wait (no get_stream races);
    # 0.1s pad covers device latency without an audible gap between queued sentences
    while remaining > 0:
        if _stop.is_set():
            sd.stop(); break
        time.sleep(0.05); remaining -= 0.05


def _speak_pyttsx3(text: str) -> None:
    import pyttsx3
    engine = pyttsx3.init()
    engine.say(text); engine.runAndWait()
    try:
        engine.stop()
    except Exception:
        pass
