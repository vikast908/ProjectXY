# CLAUDE.md — ProjectXY

Auto-loaded guidance for **any** AI session working in this repo. Read this, then **`design.md` §0**
(the as-built truth). If a local `resume.md` is present (gitignored), read it too — it has the full
lessons list and current state. These rules exist because we already hit each failure once.

**What this is:** "Jarvis", an always-on Windows 11 voice + screen overlay agent. A Python **core**
(`python -m core.main`, WebSocket `127.0.0.1:8765`) + an Electron **overlay** (ambient orb + control
panel). Brain = `deepseek/deepseek-v4-flash` (OpenRouter); STT = faster-whisper `distil-small.en`;
TTS = Kokoro (local); browser control = Playwright/CDP. Doc set: `prd.md` → `design.md` (§0 = as-built)
→ `plan.md` → `roadmap.md`.

## Running & restarting (do it exactly — these traps cost real time)

- Launch both: `powershell -ExecutionPolicy Bypass -File scripts\run.ps1`. Core alone:
  `Start-Process .venv312\Scripts\python.exe -m core.main` (workdir = repo root). Overlay: `npm start`
  in `overlay/`.
- **`.venv312` is a redirector venv** (`pyvenv.cfg` `home=` system Python312). One launch spawns **two
  `core.main` PIDs** (stub + base-python child) and reports the *system* Python path — this is **one
  logical core, NOT a duplicate/wrong-interpreter bug**. Only one PID binds `:8765`; Kokoro works
  because the venv site-packages are active.
- **Restart = kill and launch in SEPARATE PowerShell calls.** A PS script that *starts* with a
  `Get-CimInstance … | Stop-Process` pipeline exits **255** (kills the core, then dies before
  relaunching → nothing running). Kill in one call, launch in another.
- Overlay auto-reconnects (~1 s) → expect **2 WS clients** (orb + panel). Changing the STT model
  triggers a one-time ~150 MB download (pre-download or the first turn stalls).

## Debugging ("check the log")

**`data/trace.jsonl`** — machine-readable, per-turn, FULL content (transcript, each model round +
tool calls, tool args + results incl. which click resolver won, timings, tracebacks). Read it with
**`python scripts/showtrace.py [N|--errors]`**. `data/projectxy.log` is the human trace.

## Changing behavior — prefer skills over code

- **Actuator hierarchy** (bake into any task logic): browser CDP → shell / keyboard shortcuts → UIA
  `click_element` → `click_target` (vision) **last**. Don't try to make pixel-clicking reliable, and
  don't prompt-tweak the budget model past its ceiling — deterministic tools + skills are the lever.
- **Edit `skills/*.md` before touching code** — they hot-reload (no restart) and are the intended place
  to fix agent behavior. Choose *specific* trigger words and test `skills.match()` with real phrases
  (broad words like "resume" / "copy" / "current" collide across skills).
- **Prompt-cache:** inject per-turn content (skills, later memory) *after* the stable system prompt,
  never before/inside (`build_messages()` does this) — else OpenRouter caching breaks.
- **Speech:** sanitize at the single choke point `tts.speak()` (never make callers strip markdown).
  Keep answers concise via the **prompt** (voice-first summary) — do NOT truncate and say "the rest
  is on your screen" (removed; the user is listening, may have no panel). It's a voice assistant.
- **Web tasks = browser tools only.** `capture_screen` is blind inside web pages (returns just the
  browser frame); it warns when the foreground is a browser. Use `browser_read`/`browser_click`/
  `browser_type`. Never `type_text`/`press_keys` for web input — pyautogui types into the focused OS
  window and can leak keystrokes into the wrong app (a post once landed in the terminal). This is now
  **enforced** in `tools._dispatch`: a browser task locks out desktop actuators (media keys exempt).
- **Power controls:** tray + panel offer "Run in background" (hide overlay, keep hotkeys) and
  "Turn off" (WS `shutdown` → core `os._exit`, then Electron quits).

## Don'ts (learned the hard way — full narrative in `resume.md`)

- Don't commit venvs (`.gitignore` uses `.venv*/`) or `data/` (holds the DB, trace, Chrome profile).
- Don't escalate reasoning effort blindly (~2 s/round) — it's adaptive (on tool failure / late rounds).
- Don't assume a config is faster/better without benching **on this machine** (STT beam 5 == beam 1 here).
- Don't kill the user's Chrome to attach — the agent uses a dedicated automation profile by default
  (`data/chrome-automation`); real-profile is opt-in via `scripts/start_chrome_debug.ps1`.
- For Playwright in this asyncio app, use the **async** API on the core loop (sync API is thread-bound).
- Guard sqlite migrations to be idempotent — they run against the user's existing `projectxy.sqlite`.
- Whisper hallucinates short phrases on near-silence ("Thank you." on zeros); the VAD gate is the real
  guard, so a spurious short transcript in the trace is noise/TTS-bleed, not a logic bug.
- Never do a heavy/synchronous import (Kokoro/torch/Whisper) on the event loop before
  `websockets.serve()` binds — it delays the port bind 10-30s. Bind first; warm models in a
  background task (`_warm_all`). Capability probes go there too (cached after warm).
- Don't shell out with a model/user string through `cmd`/`start` (injection + space-splitting):
  `open_app` launches via PowerShell `Start-Process` with the name passed in an env var.
- Fire-and-forget coroutines must keep a strong ref (`self._spawn` / `_bg_tasks`) or the loop can GC
  them mid-flight. The sqlite `Store` is one shared connection — every access goes through its `_lock`.

## Memory (design §12, shipped)

Four stores in `core/memory/`: **facts** + **lessons** (`store.py` tables), **sessions** (episodic,
FTS5), **skills** (procedural = `skills/*.md`, incl. agent-written `auto-*.md`). `mind.py` does
recall (injected as a system message after skills, sync/no-LLM), and the learning loop — `reflect`
(facts+lessons), `summarize_session`, `propose_skill` — all cheap JSON LLM calls run via `to_thread`
in the background (`_learn_bg` / `_summarize_bg`), never blocking a turn. Tools: `remember`/`recall`.
Toggle: `app.memory_on` (persisted in `ui_prefs.json`); off = no recall/auto-learn but keeps stored
memory. It's all local SQLite (`data/`, gitignored) — memory never leaves the machine.

## Update discipline

Keep **`design.md` §0** current as the as-built record; log deferrals in `roadmap.md`; append new
lessons to `resume.md`. After doc/code changes, verify with a **code-truth-vs-docs grep pass** (dump
`get_schemas()` names + config values + skill files, then grep the `.md`s for stale claims). Keep this
CLAUDE.md short — it's the always-loaded distillation, not a changelog.
