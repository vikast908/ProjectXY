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
_HAS_WORD = re.compile(r"\w", re.UNICODE)   # any script (Devanagari etc.), not just A-Za-z0-9 —
#                                            else a non-Latin reply (e.g. Hindi) is silently dropped


def clean_for_speech(text: str) -> str:
    """Strip markdown/formatting so TTS reads words, not symbols."""
    s = text or ""
    for pat, rep in _MD_RULES:
        s = pat.sub(rep, s)
    return re.sub(r"\s+", " ", s).strip()   # newlines too — TTS wants one flat sentence

_backend: str | None = None
_thread: threading.Thread | None = None
_player: threading.Thread | None = None
_q: "queue.Queue" = queue.Queue()          # text: (text, gen) tuples, or None to stop the worker
_audio_q: "queue.Queue" = queue.Queue(maxsize=4)   # kokoro: synthesized (audio, gen) awaiting playback
_stop = threading.Event()                  # mid-utterance interrupt flag
_speaking = threading.Event()              # audio is PLAYING (drives the orb)
_synthesizing = threading.Event()          # a sentence is being synthesized (keeps busy() true)
_gen = 0                                   # bumped on stop(); sentences queued before a stop are stale
_spk_lock = threading.Lock()               # makes gen-check + speaking-start atomic vs stop()
_kpipelines: dict = {}                      # lang_code -> KPipeline (one per accent/language)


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


def _chatterbox_installed() -> bool:
    try:
        from core.audio import chatterbox_client
        return chatterbox_client.available()
    except Exception:
        return False


def _effective_engine() -> str:
    """Which TTS engine speaks: 'chatterbox' if selected AND its worker venv is installed, else the
    local backend (kokoro/sapi/pyttsx3)."""
    if (config.TTS_ENGINE or "kokoro").lower() == "chatterbox" and _chatterbox_installed():
        return "chatterbox"
    return _resolve() or "none"


def current_engine() -> str:
    return _effective_engine()


def chatterbox_installed() -> bool:
    return _chatterbox_installed()


def set_engine(name: str) -> str:
    config.TTS_ENGINE = (name or "kokoro").lower()
    return _effective_engine()


def available() -> bool:
    return _resolve() is not None or _chatterbox_installed()


def backend_name() -> str:
    return _effective_engine()


def is_speaking() -> bool:
    return _speaking.is_set()


def busy() -> bool:
    """True while any reply audio is pending — playing, synthesizing, or still queued
    (text OR audio). Used to gate the open mic for the WHOLE reply, with no flicker
    between sentences while the next one synthesizes."""
    return (_speaking.is_set() or _synthesizing.is_set()
            or not _q.empty() or not _audio_q.empty())


def _ensure_thread() -> None:
    global _thread, _player
    if _thread is None or not _thread.is_alive():
        _thread = threading.Thread(target=_run, daemon=True)
        _thread.start()
    if (_player is None or not _player.is_alive()) and _effective_engine() in ("kokoro", "chatterbox"):
        _player = threading.Thread(target=_play_loop_safe, daemon=True)
        _player.start()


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


def chime(kind: str) -> None:
    """Play a short earcon (see core.audio.earcons). Non-blocking. Routed through the
    same playback queue as speech, so it never fights the reply audio and a stop()
    purges pending chimes too. No-op when earcons are off or audio is unavailable."""
    if not config.EARCONS:
        return
    try:
        from core.audio import earcons
        item = earcons.get(kind)
        if item is None:
            return
        audio, sr = item
        if _effective_engine() in ("kokoro", "chatterbox"):
            _ensure_thread()                      # the player thread consumes _audio_q
            try:                                  # NEVER block the caller (often the event loop):
                _audio_q.put_nowait((audio, _gen, sr))   # a full queue just drops the chime
            except queue.Full:
                config.dlog(f"[tts] chime {kind!r} dropped (audio queue full)")
        else:                                     # SAPI/pyttsx3 play via COM, not sounddevice —
            import sounddevice as sd              # a direct one-shot can't collide with them
            sd.play(audio, sr)
    except Exception as e:
        config.dlog(f"[tts] chime failed: {e}")


def stop() -> None:
    """Purge the current utterance and everything queued — instantly. Bumping _gen
    under the lock makes already-queued sentences stale: the synth worker aborts
    between chunks (gen check), the player aborts within ~50ms (gen/_stop check)."""
    global _gen
    config.dlog("[tts] stop()")
    with _spk_lock:
        _gen += 1            # anything enqueued before now is stale → workers discard it
        _stop.set()          # abort the currently-playing utterance, if any
        for qq in (_q, _audio_q):
            try:
                while True:
                    qq.get_nowait(); qq.task_done()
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
        if gen != _gen:                      # queued before a stop → discard
            _q.task_done()
            continue
        try:
            eng = _effective_engine()
            if eng in ("kokoro", "chatterbox"):
                # PIPELINED (design §7): synthesize here, hand audio to the player, and
                # immediately synthesize the NEXT sentence while this one plays — the
                # inter-sentence gap becomes ~0 instead of a full synthesis.
                audio, sr = None, 24000
                _synthesizing.set()          # keeps busy() true through the hand-off gap
                try:
                    if eng == "chatterbox":
                        audio, sr = _synth_chatterbox(text, gen)
                    else:
                        audio, sr = _synth_kokoro(text, gen), 24000
                finally:
                    if audio is None or gen != _gen:
                        _synthesizing.clear()
                if audio is not None and gen == _gen:
                    config.dlog(f"[tts] synthesized {text[:60]!r} ({eng}, {sr}Hz)")
                    _audio_q.put((audio, gen, sr))   # _synthesizing cleared by the player pickup
            else:
                # SAPI / pyttsx3: synthesis+playback are fused in the engine — old path.
                with _spk_lock:
                    if gen != _gen:
                        _q.task_done(); continue
                    _stop.clear()
                    _speaking.set()
                config.dlog(f"[tts] speaking {text[:60]!r} via {backend}")
                if backend == "sapi" and voice is not None:
                    voice.Speak(text, 1)             # SVSFlagsAsync
                    while not voice.WaitUntilDone(80):
                        if _stop.is_set():
                            voice.Speak("", 2)        # SVSFPurgeBeforeSpeak
                            break
                elif backend == "pyttsx3":
                    _speak_pyttsx3(text)
                _speaking.clear()
                config.dlog("[tts] finished utterance")
        except Exception as e:
            _synthesizing.clear()
            _speaking.clear()
            config.dlog(f"[tts] speak error ({backend}): {e}")
            print(f"[tts] speak failed ({backend}): {e}")
        _q.task_done()


def _play_loop_safe() -> None:
    """Run the player; if it ever dies (e.g. audio device error), clear the busy flags so
    tts.busy() can't get stuck True and permanently gate the mic. It restarts on the next speak()."""
    try:
        _play_loop()
    finally:
        _synthesizing.clear()
        _speaking.clear()


def _play_loop() -> None:
    """Playback consumer (kokoro): plays synthesized sentences in order while the synth
    worker prepares the next one. Aborts within ~50ms on stop() (gen bump / _stop)."""
    import time
    import sounddevice as sd
    while True:
        item = _audio_q.get()
        if item is None:
            _audio_q.task_done(); break
        audio, gen, sr = item
        with _spk_lock:
            if gen != _gen:                  # synthesized before a stop → discard
                _synthesizing.clear()
                _audio_q.task_done()
                continue
            _stop.clear()
            _speaking.set()
            _synthesizing.clear()            # hand-off complete; busy() now held by _speaking
        config.dlog("[tts] playing sentence")
        try:
            sd.play(audio, sr)
            remaining = len(audio) / float(sr) + 0.1
            while remaining > 0:
                if _stop.is_set() or gen != _gen:
                    sd.stop(); break
                time.sleep(0.05); remaining -= 0.05
        except Exception as e:
            config.dlog(f"[tts] playback error: {e}")
        _speaking.clear()
        config.dlog("[tts] finished utterance")
        _audio_q.task_done()


def _get_pipeline(lang: str):
    """Cached KPipeline per accent/language (voice's first char). Falls back to US English."""
    from kokoro import KPipeline
    lang = (lang or "a")[0]
    pipe = _kpipelines.get(lang)
    if pipe is None:
        try:
            pipe = KPipeline(lang_code=lang)
        except Exception as e:
            config.dlog(f"[tts] KPipeline({lang!r}) failed ({e}); falling back to 'a'")
            pipe = _kpipelines.get("a") or KPipeline(lang_code="a")
            lang = "a"
        _kpipelines[lang] = pipe
    return pipe


def warm() -> None:
    """Preload the active engine's model so the first speak isn't slow. Best-effort."""
    if _effective_engine() == "chatterbox":
        try:
            from core.audio import chatterbox_client
            chatterbox_client.warm()
        except Exception:
            pass
        return
    if _resolve() != "kokoro":
        return
    try:
        voice = config.TTS_VOICE or "af_heart"
        for _ in _get_pipeline(voice[0])("warming up", voice=voice):
            break
    except Exception:
        pass


def _synth_chatterbox(text: str, gen: int):
    """Synthesize one sentence with the isolated Chatterbox worker → (float32 audio, sr). Falls
    back to Kokoro (24kHz) if the worker fails, so a reply is never silently dropped."""
    from core.audio import chatterbox_client
    audio, sr = chatterbox_client.synth(text, config.TTS_CLONE_REF or "")
    if audio is None:
        config.dlog("[tts] chatterbox synth failed → kokoro fallback")
        a = _synth_kokoro(text, gen)
        return (a, 24000)
    if gen != _gen:
        return (None, 0)
    if (config.TTS_EFFECT or "none") != "none":
        from core.audio import effects
        try:
            audio = effects.apply(config.TTS_EFFECT, audio)
        except Exception:
            pass
    return (audio, sr)


def _synth_kokoro(text: str, gen: int):
    """Synthesize one sentence → float32 audio (effect applied), or None if a stop()
    landed mid-synthesis (gen bumped). Playback happens in _play_loop — decoupled so
    the next sentence synthesizes while this one plays (design §7 overlap)."""
    import numpy as np
    voice = config.TTS_VOICE or "af_heart"
    speed = config.TTS_SPEED or 1.0
    pipe = _get_pipeline(voice[0])
    chunks = []
    try:
        for _g, _p, a in pipe(text, voice=voice, speed=speed):
            if gen != _gen:                  # stopped mid-synthesis → abandon
                return None
            chunks.append(np.asarray(a, dtype="float32"))
    except Exception as e:                   # bad voice/lang → fall back to the default US voice
        config.dlog(f"[tts] synth failed for {voice!r} ({e}); using af_heart")
        chunks = []
        for _g, _p, a in _get_pipeline("a")(text, voice="af_heart", speed=speed):
            if gen != _gen:
                return None
            chunks.append(np.asarray(a, dtype="float32"))
    if not chunks or gen != _gen:
        return None
    audio = np.concatenate(chunks)
    if (config.TTS_EFFECT or "none") != "none":
        from core.audio import effects
        audio = effects.apply(config.TTS_EFFECT, audio)
    return audio


def _speak_pyttsx3(text: str) -> None:
    import pyttsx3
    engine = pyttsx3.init()
    engine.say(text); engine.runAndWait()
    try:
        engine.stop()
    except Exception:
        pass
