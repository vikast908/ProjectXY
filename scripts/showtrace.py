"""Pretty-print the last N turns from data/trace.jsonl for debugging.

Usage:
  python scripts/showtrace.py            # last 1 turn
  python scripts/showtrace.py 3          # last 3 turns
  python scripts/showtrace.py --errors   # only turns that had an error
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

PATH = Path(__file__).resolve().parent.parent / "data" / "trace.jsonl"


def main() -> None:
    try:                                  # traces contain emoji/unicode; Windows console is cp1252
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    args = sys.argv[1:]
    errors_only = "--errors" in args
    n = next((int(a) for a in args if a.isdigit()), 1)
    if not PATH.exists():
        print(f"no trace at {PATH}")
        return
    rows = [json.loads(ln) for ln in PATH.read_text(encoding="utf-8").splitlines() if ln.strip()]

    # Segment events into turn blocks in FILE (wall-clock append) order. The per-turn
    # counter (trace._turn) resets to 0 when the core restarts and only ever increments
    # within a run, so grouping by turn NUMBER and sorting by it would surface a stale
    # pre-restart turn (e.g. yesterday's turn 138 outranks today's turn 14) and even merge
    # two different turns that share a number across restarts. Start a new block at each
    # turn_start event or whenever the turn id changes.
    blocks: list[tuple[int, list]] = []
    for r in rows:
        tid = r.get("turn", 0)
        if not blocks or r.get("kind") == "turn_start" or blocks[-1][0] != tid:
            blocks.append((tid, []))
        blocks[-1][1].append(r)
    if errors_only:
        blocks = [b for b in blocks if any(e["kind"] in ("error", "turn_error") for e in b[1])]
    for tid, events in blocks[-n:]:
        _print_turn(tid, events)


def _print_turn(tid: int, events: list) -> None:
    print(f"\n{'=' * 78}\nTURN {tid}\n{'=' * 78}")
    for e in events:
        k, t = e["kind"], e.get("t", "")
        if k == "turn_start":
            print(f"[{t}] USER ({e.get('source')}): {e.get('text','')!r}")
        elif k == "stt":
            print(f"[{t}] stt {e.get('secs')}s: {e.get('transcript','')!r}")
        elif k == "skills":
            print(f"[{t}] skills matched: {e.get('matched')}")
        elif k == "round_request":
            print(f"[{t}] --> model round {e.get('i')} (msgs={e.get('messages')}, effort={e.get('effort')})")
        elif k == "round_response":
            tools = ", ".join(f"{c['name']}({c['args']})" for c in e.get("tools", []))
            txt = (e.get("text") or "").strip()
            if txt:
                print(f"[{t}]     model text: {txt}")
            if tools:
                print(f"[{t}]     model tools: {tools}")
        elif k == "tool_call":
            print(f"[{t}]   >> {e.get('tool')} {e.get('args')}")
        elif k == "tool_result":
            res = (e.get("result") or "").replace("\n", "\n        ")
            print(f"[{t}]   << {e.get('tool')} {e.get('secs')}s:\n        {res}")
        elif k == "answer":
            print(f"[{t}] ANSWER: {e.get('text','')}")
        elif k in ("error", "turn_error"):
            print(f"[{t}] !! {k}: {e.get('reason') or e.get('error')}")
            if e.get("traceback"):
                print("    " + e["traceback"].replace("\n", "\n    "))
        elif k == "browser_launch":
            print(f"[{t}] (launched Chrome on port {e.get('port')}, profile {e.get('profile')})")


if __name__ == "__main__":
    main()
