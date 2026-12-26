"""Structured, machine-readable trace at `data/trace.jsonl` — one JSON event per
line, tagged with a per-turn id, with FULL content (not truncated like the human
`projectxy.log`). This is the "just read the log and debug it" surface: transcripts,
tool args + full results, click resolution, timings, and tracebacks.

Read the latest turn back with:  python scripts/showtrace.py
"""
from __future__ import annotations

import json
import threading
import traceback
from datetime import datetime

from core import config

_lock = threading.Lock()
_turn = 0
_PATH = config.DATA_DIR / "trace.jsonl"
_MAX_BYTES = 25 * 1024 * 1024


def new_turn(source: str, text: str = "") -> int:
    """Begin a new turn; subsequent events attach to it. Returns the turn id."""
    global _turn
    with _lock:                       # atomic increment (called from the loop; events fire from worker threads)
        _turn += 1
    event("turn_start", source=source, text=text)
    return _turn


def event(kind: str, **data) -> None:
    # Build the record (reading _turn) and write, all under the lock, so the turn tag
    # and file write are consistent even when called concurrently from worker threads.
    with _lock:
        rec = {"t": datetime.now().strftime("%H:%M:%S.%f")[:-3], "turn": _turn, "kind": kind}
        if not config.VERBOSE_DIAGNOSTICS:
            data = {k: v for k, v in data.items()
                    if isinstance(v, (int, float, bool)) or k in {"tool", "source", "status", "mode"}}
        rec.update(data)
        line = json.dumps(rec, ensure_ascii=False, default=str)
        try:
            if _PATH.exists() and _PATH.stat().st_size > _MAX_BYTES:
                bak = _PATH.with_name("trace.jsonl.1")
                if bak.exists():
                    bak.unlink()
                _PATH.rename(bak)
            with open(_PATH, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass


def error(where: str, exc: Exception) -> None:
    event("error", where=where, error=f"{type(exc).__name__}: {exc}",
          traceback=traceback.format_exc())
