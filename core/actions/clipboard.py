"""Clipboard read/write (Windows). Low-risk, non-gated. `clip` sets, PowerShell
Get-Clipboard reads. Call via asyncio.to_thread (each shells out, ~100-300ms)."""
from __future__ import annotations

import subprocess


def get_text() -> str:
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                           capture_output=True, text=True, timeout=10)
        return (r.stdout or "").rstrip("\r\n")
    except Exception:
        return ""


def set_text(text: str) -> bool:
    try:
        # built-in `clip` reads stdin and puts it on the clipboard
        p = subprocess.run("clip", input=str(text), text=True, timeout=10)
        return p.returncode == 0
    except Exception:
        return False
