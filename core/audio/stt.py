"""Local speech-to-text via faster-whisper (endpoint-then-transcribe, design §7).

Lazy — the model loads on first use and is cached. Returns "" if unavailable.

Device is user-selectable (Settings → Speech recognition; config.STT_DEVICE in {auto,gpu,cpu}).
GPU runs a big, accent-accurate model (large-v3) fast on the RTX via CTranslate2 — it needs the
CUDA runtime DLLs from pip (nvidia-cublas-cu12 + nvidia-cudnn-cu12), which we add to the DLL
search path here. Any GPU failure falls back to a small CPU model so voice never dies.

Accent robustness (Indian English): a larger model + beam search + whisper's temperature
fallback + a vocabulary/accent initial_prompt + learned mishear terms.
"""
from __future__ import annotations

from core import config

_model = None
_model_device = None       # 'gpu' | 'cpu' — device the cached model is on
_extra_terms = ""          # learned proper-noun / mishear corrections, appended to the decode prompt
_dlls_added = False

# Whisper's standard temperature-fallback schedule: retry a segment at a higher temperature when
# it fails the log-prob / compression-ratio gates — recovers accented words that flunk at temp 0.
_TEMPERATURES = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)

# If an utterance TRAILS OFF on one of these, the speaker probably isn't finished (semantic
# endpointing) — the caller waits a beat and merges the continuation instead of cutting them off.
_CONTINUATION_WORDS = {
    "and", "or", "but", "so", "because", "the", "a", "an", "to", "of", "for", "with", "in",
    "on", "at", "my", "your", "our", "their", "is", "are", "was", "were", "be", "been", "i",
    "we", "he", "she", "they", "it", "that", "this", "these", "those", "if", "when", "then",
    "which", "who", "what", "how", "also", "like", "um", "uh", "er", "into", "from", "about",
    "as", "than", "let", "let's", "can", "could", "would", "should", "will", "do", "does",
}


def _add_cuda_dlls() -> None:
    """Put the pip-installed NVIDIA CUDA runtime (nvidia/*/bin) on the DLL search path so
    CTranslate2 can load cublas/cudnn on Windows. Idempotent; no-op if the libs aren't present."""
    global _dlls_added
    if _dlls_added:
        return
    _dlls_added = True
    try:
        import glob
        import os
        import site
        bins: list[str] = []
        roots = list(site.getsitepackages())
        try:
            roots.append(site.getusersitepackages())
        except Exception:
            pass
        for sp in roots:
            bins += glob.glob(os.path.join(sp, "nvidia", "*", "bin"))
        if bins:
            os.environ["PATH"] = os.pathsep.join(bins) + os.pathsep + os.environ.get("PATH", "")
            for b in bins:
                try:
                    os.add_dll_directory(b)
                except Exception:
                    pass
    except Exception:
        pass


_add_cuda_dlls()   # set the DLL path once, before CTranslate2 loads a CUDA model


def append_terms(terms: str) -> None:
    """Bias future decodes toward these words (learned from mishear corrections, item 15).
    Merged unique, capped; safe to call repeatedly."""
    global _extra_terms
    have = {w.lower() for w in _extra_terms.replace(",", " ").split()}
    add = [w.strip() for w in str(terms).replace("\n", ",").split(",")
           if w.strip() and w.strip().lower() not in have]
    if not add:
        return
    merged = ([_extra_terms] if _extra_terms else []) + add
    _extra_terms = ", ".join(", ".join(merged).split(", ")[-40:])   # cap ~40 terms


def _effective_prompt() -> str:
    return (config.STT_INITIAL_PROMPT + " Also: " + _extra_terms) if _extra_terms \
        else config.STT_INITIAL_PROMPT


def available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


def gpu_available() -> bool:
    """True if CTranslate2 sees a CUDA device (the runtime DLLs still have to load at use time,
    which we guard with a CPU fallback)."""
    try:
        _add_cuda_dlls()
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def resolve_device(pref: str | None) -> str:
    pref = (pref or "auto").lower()
    if pref == "cpu":
        return "cpu"
    return "gpu" if gpu_available() else "cpu"       # auto/gpu → gpu only if a CUDA device exists


def _model_name(device: str) -> str:
    if config.STT_MODEL_SIZE:                         # explicit override wins for both devices
        return config.STT_MODEL_SIZE
    return config.STT_MODEL_GPU if device == "gpu" else config.STT_MODEL_CPU


def _load(device: str):
    from faster_whisper import WhisperModel
    if device == "gpu":
        _add_cuda_dlls()
        return WhisperModel(_model_name("gpu"), device="cuda", compute_type="float16")
    return WhisperModel(_model_name("cpu"), device="cpu", compute_type="int8")


def _get_model():
    global _model, _model_device
    want = resolve_device(config.STT_DEVICE)
    if _model is not None and _model_device == want:
        return _model
    # try the wanted device, then CPU, then a guaranteed-tiny model, so voice never goes silent
    tries = [want] if want == "cpu" else [want, "cpu"]
    for dev in tries:
        try:
            _model = _load(dev)
            _model_device = dev
            config.dlog(f"[stt] model={_model_name(dev)} device={dev}")
            return _model
        except Exception as e:
            config.dlog(f"[stt] load {dev} ({_model_name(dev)}) failed: {e}")
    from faster_whisper import WhisperModel
    _model = WhisperModel("base.en", device="cpu", compute_type="int8")
    _model_device = "cpu"
    config.dlog("[stt] fell back to base.en on CPU")
    return _model


def current_device() -> str:
    """Device the STT model is (or would be) using — 'gpu' or 'cpu'."""
    return _model_device or resolve_device(config.STT_DEVICE)


def set_device(pref: str) -> str:
    """Change the STT device preference and drop the cached model so it reloads. Returns the
    effective device ('gpu'/'cpu')."""
    global _model, _model_device
    config.STT_DEVICE = (pref or "auto").lower()
    _model = None
    _model_device = None
    return resolve_device(config.STT_DEVICE)


def looks_incomplete(text: str) -> bool:
    """True if the transcript appears to trail off mid-thought (ends on a continuation word),
    so the caller should wait briefly for the speaker to resume (semantic endpointing)."""
    words = "".join(c for c in (text or "").lower() if c.isalnum() or c in " '").split()
    if not words:
        return False
    return words[-1] in _CONTINUATION_WORDS


def resolve_engine() -> str:
    """Which STT engine handles a turn: 'parakeet' if selected AND its worker venv is installed,
    else 'whisper' (always available via faster-whisper)."""
    if (config.STT_ENGINE or "whisper").lower() == "parakeet":
        try:
            from core.audio import parakeet_client
            if parakeet_client.available():
                return "parakeet"
        except Exception:
            pass
    return "whisper"


def current_engine() -> str:
    return resolve_engine()


def parakeet_installed() -> bool:
    try:
        from core.audio import parakeet_client
        return parakeet_client.available()
    except Exception:
        return False


def set_engine(name: str) -> str:
    config.STT_ENGINE = (name or "whisper").lower()
    return resolve_engine()


def transcribe(samples) -> str:
    """`samples`: 1-D float32 numpy @ SAMPLE_RATE. Returns transcript text. Dispatches to the
    selected engine; Parakeet failures fall back to Whisper for that call."""
    if samples is None or len(samples) == 0:
        return ""
    if resolve_engine() == "parakeet":
        try:
            from core.audio import parakeet_client
            t = parakeet_client.transcribe(samples)
            if t is not None:                # worker handled it (may be "")
                return t
        except Exception as e:
            config.dlog(f"[stt] parakeet failed ({e}); falling back to whisper")
    return _whisper_transcribe(samples)


def _whisper_transcribe(samples) -> str:
    try:
        model = _get_model()
        # Beam search + temperature fallback + a domain/accent initial_prompt for accuracy on
        # accented speech and proper nouns. No cross-segment conditioning still prevents the
        # runaway decode loop on tones/noise. vad_filter off (the listener already trims to speech).
        segments, _info = model.transcribe(
            samples, language="en", vad_filter=False,
            beam_size=config.STT_BEAM_SIZE, best_of=config.STT_BEAM_SIZE,
            condition_on_previous_text=False, temperature=_TEMPERATURES,
            initial_prompt=_effective_prompt(),
            no_speech_threshold=0.6, log_prob_threshold=-1.0, compression_ratio_threshold=2.4,
        )
        text = " ".join(seg.text for seg in segments).strip()
        # Reject hallucination loops: near-silent/ambient audio makes whisper repeat a phrase
        # ("I don't know what's up" x14). Low unique-word ratio => garbage.
        words = text.split()
        if len(words) >= 8 and len(set(w.lower() for w in words)) / len(words) < 0.4:
            return ""
        return text
    except Exception as e:
        print(f"[stt] transcription failed: {e}")
        return ""
