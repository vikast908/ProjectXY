"""P0.1 — OpenRouter smoke-test (THE GATE).

Validates config.MODEL (default openrouter/free) before we build anything on top of it:
  (a) text response   (b) tool/function calling   (c) image input (vision)

Run:  python scripts/smoke_test.py
Requires: OPENROUTER_API_KEY in env/.env, and `pip install openai python-dotenv`.

Exit code 0 = text + tools confirmed. Vision is reported but not required
(the design degrades to accessibility-tree/OCR text if vision is unsupported).
"""
from __future__ import annotations

import base64
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import config  # noqa: E402


def _client():
    if not config.OPENROUTER_API_KEY:
        print("FATAL: OPENROUTER_API_KEY is not set (put it in .env).")
        sys.exit(2)
    from openai import OpenAI
    return OpenAI(
        base_url=config.OPENROUTER_BASE_URL,
        api_key=config.OPENROUTER_API_KEY,
        default_headers=config.OPENROUTER_HEADERS,
    )


def test_text(client) -> bool:
    try:
        r = client.chat.completions.create(
            model=config.MODEL,
            messages=[{"role": "user", "content": "Reply with exactly: OK"}],
            max_tokens=256,  # generous: reasoning models spend output budget on hidden reasoning
        )
        out = (r.choices[0].message.content or "").strip()
        print(f"[text]   response={out!r}")
        return "OK" in out.upper()
    except Exception as e:
        print(f"[text]   FAILED: {e}")
        return False


def test_tools(client) -> bool:
    tools = [{
        "type": "function",
        "function": {
            "name": "get_time",
            "description": "Get the current time in a city.",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string"}},
                "required": ["city"],
            },
        },
    }]
    try:
        r = client.chat.completions.create(
            model=config.MODEL,
            messages=[{"role": "user", "content": "What time is it in Tokyo? Use the tool."}],
            tools=tools,
            tool_choice="auto",
            max_tokens=128,
        )
        calls = r.choices[0].message.tool_calls
        ok = bool(calls) and calls[0].function.name == "get_time"
        print(f"[tools]  tool_calls={'yes' if calls else 'none'} "
              f"name={calls[0].function.name if calls else '-'}")
        return ok
    except Exception as e:
        print(f"[tools]  FAILED: {e}")
        return False


def _red_dot_png_b64() -> str:
    """A tiny 4x4 red PNG, generated in-memory (no files needed)."""
    from PIL import Image
    img = Image.new("RGB", (4, 4), (220, 20, 20))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def test_vision(client) -> bool:
    try:
        b64 = _red_dot_png_b64()
    except Exception:
        print("[vision] SKIPPED: Pillow not installed (pip install Pillow)")
        return False
    try:
        r = client.chat.completions.create(
            model=config.MODEL,
            messages=[{
                "role": "user",
                "content": [
                    {"type": "text", "text": "What color is this image? One word."},
                    {"type": "image_url",
                     "image_url": {"url": f"data:image/png;base64,{b64}"}},
                ],
            }],
            max_tokens=16,
        )
        out = (r.choices[0].message.content or "").strip()
        print(f"[vision] response={out!r}")
        return "red" in out.lower()
    except Exception as e:
        print(f"[vision] UNSUPPORTED or error (design degrades gracefully): {e}")
        return False


def main() -> int:
    print(f"Model: {config.MODEL}  @ {config.OPENROUTER_BASE_URL}\n")
    client = _client()
    text_ok = test_text(client)
    tools_ok = test_tools(client)
    vision_ok = test_vision(client)

    print("\n=== RESULT ===")
    print(f"  text:   {'PASS' if text_ok else 'FAIL'}")
    print(f"  tools:  {'PASS' if tools_ok else 'FAIL'}  (required for Phase 2 automation)")
    print(f"  vision: {'PASS' if vision_ok else 'unsupported'}  (optional — UIA/OCR fallback)")

    if text_ok and tools_ok:
        print("\nGATE PASSED - safe to build. "
              + ("Vision available." if vision_ok else "Proceed with UIA/OCR perception."))
        return 0
    print("\nGATE FAILED - resolve model/tooling support before building on top.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
