"""Chatterbox TTS worker — runs INSIDE the isolated .venv (config.CHATTERBOX_VENV), driven by
core/audio/chatterbox_client.py over stdio. Loads the model once, then per request synthesizes
`text` (optionally cloning the voice in `ref`), writes float32 audio to `out`, and replies with
one JSON line. All library noise is redirected to stderr so stdout stays a clean JSON channel."""
import json
import os
import sys

_REAL_OUT = sys.stdout
sys.stdout = sys.stderr          # keep library prints off the JSON channel


def _emit(o: dict) -> None:
    _REAL_OUT.write(json.dumps(o) + "\n")
    _REAL_OUT.flush()


def _watch_parent() -> None:
    """Exit if the core (parent) process dies — so a GPU-holding worker never orphans and exhausts
    VRAM, even when the core is force-killed while this worker is mid-synthesis."""
    ppid = int(os.environ.get("PROJECTXY_PARENT_PID", "0") or "0")
    if not ppid:
        return
    import threading
    import time

    def _loop():
        try:
            import ctypes
            k = ctypes.windll.kernel32
            STILL_ACTIVE = 259
            while True:
                time.sleep(3)
                h = k.OpenProcess(0x1000, False, ppid)   # PROCESS_QUERY_LIMITED_INFORMATION
                if not h:
                    os._exit(0)
                code = ctypes.c_ulong()
                ok = k.GetExitCodeProcess(h, ctypes.byref(code))
                k.CloseHandle(h)
                if ok and code.value != STILL_ACTIVE:
                    os._exit(0)
        except Exception:
            return

    threading.Thread(target=_loop, daemon=True).start()


def main() -> None:
    _watch_parent()
    try:
        import numpy as np  # noqa: F401
        import torch
        # resemble-perth sometimes ships PerthImplicitWatermarker=None (its optional watermark
        # backend failed to import); Chatterbox calls it unconditionally → crash. Install a no-op
        # so synthesis works. The watermark just tags audio as AI-generated; fine to skip locally.
        try:
            import perth
            if getattr(perth, "PerthImplicitWatermarker", None) is None:
                class _NoWatermark:
                    def apply_watermark(self, wav, sample_rate=None, **kw):
                        return wav

                    def get_watermark(self, *a, **kw):
                        return None
                perth.PerthImplicitWatermarker = _NoWatermark
        except Exception:
            pass
        from chatterbox.tts import ChatterboxTTS
        device = "cuda" if torch.cuda.is_available() else "cpu"
        model = ChatterboxTTS.from_pretrained(device=device)
        sr = int(getattr(model, "sr", 24000))
    except Exception as e:
        _emit({"ready": False, "error": f"{type(e).__name__}: {e}"})
        return
    _emit({"ready": True, "device": device, "sr": sr})

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            text = req.get("text", "") or ""
            ref = req.get("ref") or None
            out = req["out"]
            if ref and not os.path.isfile(ref):
                ref = None
            wav = model.generate(text, audio_prompt_path=ref) if ref else model.generate(text)
            a = wav.squeeze().detach().cpu().numpy().astype("float32")
            a.tofile(out)
            _emit({"ok": True, "path": out, "sr": sr, "n": int(a.size)})
        except Exception as e:
            _emit({"ok": False, "error": f"{type(e).__name__}: {e}"})


if __name__ == "__main__":
    main()
