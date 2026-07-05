"""Local speech-to-text via faster-whisper (endpoint-then-transcribe, design §7).
Lazy — the model loads on first use and is cached. Returns "" if unavailable."""
from __future__ import annotations

from core import config

_model = None
_extra_terms = ""     # learned proper-noun / mishear corrections, appended to the decode prompt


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


def _get_model():
    global _model
    if _model is None:
        from faster_whisper import WhisperModel
        # Pin CPU + int8 for determinism (device="auto" can pick a flaky GPU path).
        size = config.STT_MODEL_SIZE
        try:
            _model = WhisperModel(size, device="cpu", compute_type="int8")
        except Exception as e:
            # e.g. offline and the model isn't cached yet — fall back to base.en so
            # voice keeps working instead of going silent.
            config.dlog(f"[stt] '{size}' load failed ({e}); falling back to base.en")
            _model = WhisperModel("base.en", device="cpu", compute_type="int8")
    return _model


def transcribe(samples) -> str:
    """`samples`: 1-D float32 numpy @ SAMPLE_RATE. Returns transcript text."""
    if samples is None or len(samples) == 0:
        return ""
    try:
        model = _get_model()
        # Beam search + a domain initial_prompt for accuracy on names/technical words
        # (base.en greedy heard "agent"->"Asian"). No cross-segment conditioning still
        # prevents the runaway decode loop on tones/noise. vad_filter off (the listener
        # already trims to speech). temperature=0 keeps it deterministic.
        segments, _info = model.transcribe(
            samples, language="en", vad_filter=False,
            beam_size=config.STT_BEAM_SIZE, best_of=config.STT_BEAM_SIZE,
            condition_on_previous_text=False, temperature=0.0,
            initial_prompt=_effective_prompt(),
            no_speech_threshold=0.6, log_prob_threshold=-1.0, compression_ratio_threshold=2.4,
        )
        text = " ".join(seg.text for seg in segments).strip()
        # Reject hallucination loops: near-silent/ambient audio makes whisper repeat
        # a phrase ("I don't know what's up" x14). Low unique-word ratio => garbage.
        words = text.split()
        if len(words) >= 8 and len(set(w.lower() for w in words)) / len(words) < 0.4:
            return ""
        return text
    except Exception as e:
        print(f"[stt] transcription failed: {e}")
        return ""
