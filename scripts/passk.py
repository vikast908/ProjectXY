"""pass^k reliability harness (roadmap Tier 4; metric from tau-bench, arXiv:2406.12045).

Consistency, not peak capability, is what makes an agent trustworthy: a 90%-per-run
agent is only a 57% agent over 8 runs. This drives an isolated text-only core with a live provider
N times per task and reports pass@1 and pass^k per task and overall.

A run PASSES if the agent returns a non-empty answer with no error/timeout markers and
containing every "expect" substring for that task. Use SAFE, repeatable prompts — this
actually runs the agent, so don't put side-effecting tasks (posting, deleting) in the set.

Usage:
  python scripts/passk.py                      # default safe chat set, 5 runs each
  python scripts/passk.py -n 8                 # 8 runs each
  python scripts/passk.py --tasks tasks.json   # [{"prompt": "...", "expect": ["..."]}, ...]
  python scripts/passk.py --delay 1.5          # seconds between runs (let TTS settle)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from math import comb
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

WS = None
endpoint = None

DEFAULT_TASKS = [
    {"prompt": "In one sentence, who are you?", "expect": []},
    {"prompt": "What is 17 times 3? Reply with just the number.", "expect": ["51"]},
    {"prompt": "Reply with exactly the single word: ready", "expect": ["ready"]},
    {"prompt": "Name the capital of France in one word.", "expect": ["paris"]},
]

_MARKERS = ("[error", "[timed out", "brain offline", "didn't catch")


async def one_run(prompt: str, timeout: float) -> tuple[bool, str, str]:
    """Run one trial. Returns (got_answer, answer_text, error_reason)."""
    import websockets
    try:
        async with websockets.connect(WS, max_size=None, open_timeout=8) as ws:
            from core.gateway import login
            await login(ws, endpoint)
            await ws.send(json.dumps({"type": "clear_history"}))   # fresh context per trial
            await asyncio.sleep(0.1)
            await ws.send(json.dumps({"type": "text", "text": prompt}))
            deadline = time.time() + timeout
            while time.time() < deadline:
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=max(0.1, deadline - time.time()))
                except asyncio.TimeoutError:
                    break
                m = json.loads(raw)
                t = m.get("type")
                if t == "answer":
                    return (True, m.get("text", ""), "")
                if t == "transcript" and m.get("role") == "assistant":
                    txt = m.get("text", "")
                    if txt.startswith("[") or "offline" in txt.lower():
                        return (False, txt, txt)
            return (False, "", "timeout")
    except Exception as e:
        return (False, "", f"ws error: {e}")


def scored(expect: list[str], ok: bool, answer: str) -> bool:
    if not ok:
        return False
    a = (answer or "").lower().strip()
    if not a or any(mk in a for mk in _MARKERS):
        return False
    return all(e.lower() in a for e in (expect or []))


def pass_hat_k(c: int, n: int, k: int) -> float:
    """Unbiased pass^k: fraction of k-subsets of n runs that are all successes (tau-bench)."""
    if k > n or comb(n, k) == 0:
        return float("nan")
    return comb(c, k) / comb(n, k)


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", "--runs", type=int, default=5)
    ap.add_argument("--tasks", type=str, default="")
    ap.add_argument("--delay", type=float, default=1.0)
    ap.add_argument("--timeout", type=float, default=60.0)
    args = ap.parse_args()

    tasks = DEFAULT_TASKS
    if args.tasks:
        tasks = json.loads(Path(args.tasks).read_text(encoding="utf-8"))

    # Preflight: is the core up?
    ok0, _, why0 = await one_run("Reply with exactly the single word: ping", args.timeout)
    if not ok0 and "ws error" in why0:
        print(f"Core not reachable at {WS} ({why0}). Start it: "
              f"powershell -ExecutionPolicy Bypass -File scripts\\run.ps1")
        return 2

    n = args.runs
    print(f"pass^k harness — {n} runs/task against {WS}\n")
    rows = []
    for task in tasks:
        prompt, expect = task["prompt"], task.get("expect", [])
        results = []
        for i in range(n):
            ok, ans, why = await one_run(prompt, args.timeout)
            passed = scored(expect, ok, ans)
            results.append(passed)
            mark = "✓" if passed else "✗"
            print(f"  {mark} [{sum(results)}/{i+1}] {prompt[:48]!r} -> {(ans or why)[:60]!r}")
            await asyncio.sleep(args.delay)
        c = sum(results)
        rows.append((prompt, c, n))
        print(f"  = {prompt[:48]!r}: pass@1={c/n:.2f}  pass^{n}={pass_hat_k(c, n, n):.2f}\n")

    print("=" * 70)
    print(f"{'task':<40} {'c/n':>6} {'pass@1':>7} {'pass^'+str(min(n,3)):>8} {'pass^'+str(n):>8}")
    print("-" * 70)
    tot_c = tot_n = 0
    for prompt, c, nn in rows:
        tot_c += c; tot_n += nn
        print(f"{prompt[:40]:<40} {f'{c}/{nn}':>6} {c/nn:>7.2f} "
              f"{pass_hat_k(c, nn, min(nn,3)):>8.2f} {pass_hat_k(c, nn, nn):>8.2f}")
    print("-" * 70)
    print(f"{'OVERALL pass@1':<40} {f'{tot_c}/{tot_n}':>6} {tot_c/tot_n:>7.2f}")
    return 0


if __name__ == "__main__":
    async def isolated():
        global endpoint, WS
        from scratch_core import scratch_core
        async with scratch_core(live=True) as path:
            endpoint = json.loads(path.read_text())
            WS = f"ws://127.0.0.1:{endpoint['port']}"
            return await main()
    raise SystemExit(asyncio.run(isolated()))
