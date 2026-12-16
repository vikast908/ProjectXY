"""Speech-to-text via OpenRouter (fish-audio/transcribe-2-pro:free) or local faster-whisper (design §7).

When config.STT_BACKEND is 'openrouter' (or 'auto' with OPENROUTER_API_KEY + STT_MODEL),
transcribes endpointed utterances via OpenRouter's /api/v1/audio/transcriptions endpoint.
Local faster-whisper remains available as a fallback when configured.
"""
from __future__ import annotations

import base64
import io
import re
import time
import wave

from core import config

_http = None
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


def _local_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


def is_cloud() -> bool:
    """True when OpenRouter cloud STT is active."""
    return (config.STT_BACKEND in ("openrouter", "auto")
            and bool(config.OPENROUTER_API_KEY and config.STT_MODEL))


def available() -> bool:
    return is_cloud() or _local_available()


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
    """Device the STT model is (or would be) using — 'cloud', 'gpu', or 'cpu'."""
    if is_cloud():
        return "cloud"
    return _model_device or resolve_device(config.STT_DEVICE)


def set_device(pref: str) -> str:
    """Change the STT backend/device preference and drop the cached local model so it reloads.
    'cloud' selects OpenRouter STT; 'auto'/'gpu'/'cpu' select local faster-whisper."""
    global _model, _model_device
    val = (pref or "auto").lower()
    if val == "cloud":
        config.STT_BACKEND = "openrouter"
        return current_device()
    config.STT_BACKEND = "local"
    config.STT_DEVICE = val
    _model = None
    _model_device = None
    return current_device()


def looks_incomplete(text: str) -> bool:
    """True if the transcript appears to trail off mid-thought (ends on a continuation word),
    so the caller should wait briefly for the speaker to resume (semantic endpointing)."""
    words = "".join(c for c in (text or "").lower() if c.isalnum() or c in " '").split()
    if not words:
        return False
    return words[-1] in _CONTINUATION_WORDS


def _echoes_prompt(text: str) -> bool:
    """Whisper's other near-silence failure (beyond repeat loops): it 'transcribes' the
    initial_prompt back out ("The following is clear speech from an Indian speaker …" became
    a real LLM turn and junk memory lessons). Any 5-word shingle of the transcript appearing
    in the decode prompt = echo, not speech — no real utterance quotes the prompt."""
    def norm(s: str) -> list[str]:
        return "".join(c for c in s.lower() if c.isalnum() or c.isspace()).split()
    t = norm(text)
    if len(t) < 5:
        return False
    p = " ".join(norm(_effective_prompt()))
    return any(" ".join(t[i:i + 5]) in p for i in range(len(t) - 4))


def _get_http():
    global _http
    if _http is None:
        import httpx
        _http = httpx.Client(timeout=20.0)
    return _http


def _samples_to_wav_b64(samples) -> str:
    """Convert 1-D float32 mono samples @ SAMPLE_RATE into base64-encoded 16-bit PCM WAV."""
    import numpy as np
    arr = np.asarray(samples, dtype="float32")
    pcm = (np.clip(arr, -1.0, 1.0) * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(config.SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _reject_hallucination(text: str) -> str:
    """Drop obvious repeat loops (low unique-word ratio) or prompt-echo artifacts."""
    words = text.split()
    if len(words) >= 8 and len(set(w.lower() for w in words)) / len(words) < 0.4:
        config.dlog(f"[stt] rejected repeat-loop hallucination: {text[:60]!r}")
        return ""
    if _echoes_prompt(text):
        config.dlog(f"[stt] rejected prompt-echo hallucination: {text[:60]!r}")
        return ""
    return text


_SPEAKER_TAG_RE = re.compile(r"<\|[^|>]+\|>")
_EVENT_CUE_RE = re.compile(r"\[[^\]\n]{1,60}\]")


def _clean_transcript(text: str) -> str:
    """Strip inline speaker markers (<|speaker:0|>) and vocal-event cues ([music],
    [voice from the computer]) emitted by Fish Audio transcription models."""
    s = _SPEAKER_TAG_RE.sub(" ", text or "")
    s = _EVENT_CUE_RE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def _transcribe_openrouter(samples) -> str | None:
    """Transcribe via OpenRouter /audio/transcriptions. Returns text (possibly ''), or None on API error."""
    t0 = time.monotonic()
    wav_b64 = _samples_to_wav_b64(samples)
    headers = {
        "Authorization": f"Bearer {config.OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        **config.OPENROUTER_HEADERS,
    }
    payload = {
        "model": config.STT_MODEL,
        "input_audio": {
            "data": wav_b64,
            "format": "wav",
        },
        "response_format": "json",
    }
    try:
        resp = None
        for attempt in range(2):
            resp = _get_http().post(
                f"{config.OPENROUTER_BASE_URL}/audio/transcriptions",
                headers=headers,
                json=payload,
            )
            if resp.status_code not in (429, 500, 502, 503, 504) or attempt == 1:
                break
            time.sleep(0.4)
        if resp.status_code >= 400:
            config.dlog(f"[stt] openrouter HTTP {resp.status_code}: {resp.text[:240]}")
            print(f"[stt] openrouter transcription failed ({resp.status_code}): {resp.text[:200]}")
            return None
        data = resp.json()
        raw_text = str(data.get("text") or "").strip()
        text = _clean_transcript(raw_text)
        config.dlog(f"[stt] openrouter model={config.STT_MODEL} secs={time.monotonic()-t0:.2f} raw={raw_text[:80]!r}")
        return _reject_hallucination(text)
    except Exception as e:
        config.dlog(f"[stt] openrouter transcription failed: {e}")
        print(f"[stt] openrouter transcription failed: {e}")
        return None


def _transcribe_local(samples) -> str:
    """Local faster-whisper transcription fallback."""
    model = _get_model()
    segments, _info = model.transcribe(
        samples, language="en", vad_filter=False,
        beam_size=config.STT_BEAM_SIZE, best_of=config.STT_BEAM_SIZE,
        condition_on_previous_text=False, temperature=_TEMPERATURES,
        initial_prompt=_effective_prompt(),
        no_speech_threshold=0.6, log_prob_threshold=-1.0, compression_ratio_threshold=2.4,
    )
    text = " ".join(seg.text for seg in segments).strip()
    return _reject_hallucination(text)


def transcribe(samples) -> str:
    """`samples`: 1-D float32 numpy @ SAMPLE_RATE. Returns transcript text."""
    if samples is None or len(samples) == 0:
        return ""
    try:
        if is_cloud():
            out = _transcribe_openrouter(samples)
            if out is not None:
                return out
            if config.STT_BACKEND == "auto" and _local_available():
                return _transcribe_local(samples)
            return ""
        return _transcribe_local(samples)
    except Exception as e:
        print(f"[stt] transcription failed: {e}")
        return ""
