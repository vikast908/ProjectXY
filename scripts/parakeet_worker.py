"""Parakeet STT worker — runs INSIDE the isolated .venv (config.PARAKEET_VENV), driven by
core/audio/parakeet_client.py over stdio. Loads NVIDIA Parakeet TDT once, then transcribes each
`wav` path and replies with one JSON line. Library/NeMo noise is redirected to stderr so stdout
stays a clean JSON channel."""
import json
import os
import sys

_REAL_OUT = sys.stdout
sys.stdout = sys.stderr          # keep NeMo/torch prints off the JSON channel


def _emit(o: dict) -> None:
    _REAL_OUT.write(json.dumps(o) + "\n")
    _REAL_OUT.flush()


def _text_of(res):
    """NeMo transcribe returns str | Hypothesis | list depending on version."""
    r = res[0] if isinstance(res, (list, tuple)) and res else res
    if hasattr(r, "text"):
        return r.text
    if isinstance(r, (list, tuple)) and r:
        return _text_of(r[0])
    return str(r)


def main() -> None:
    # onnx-asr runs Parakeet TDT via ONNX/onnxruntime — no NeMo, no torch (NeMo crashes on Windows).
    try:
        import onnx_asr
        name = os.environ.get("PROJECTXY_PARAKEET_ONNX", "nemo-parakeet-tdt-0.6b-v2")
        model = onnx_asr.load_model(name)
    except Exception as e:
        _emit({"ready": False, "error": f"{type(e).__name__}: {e}"})
        return
    _emit({"ready": True})

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            res = model.recognize(req["wav"])
            _emit({"ok": True, "text": (_text_of(res) or "").strip()})
        except Exception as e:
            _emit({"ok": False, "error": f"{type(e).__name__}: {e}"})


if __name__ == "__main__":
    main()
