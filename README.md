# ProjectXY — "Jarvis" voice + screen overlay agent

A personal, always-on Windows desktop agent you talk to and that talks back. See the design
docs before the code:

- **[`prd.md`](prd.md)** — what & why (requirements)
- **[`design.md`](design.md)** — how it works & looks (architecture + UI/UX; §0 is the as-built truth)
- **[`plan.md`](plan.md)** — build order & how to start
- **[`roadmap.md`](roadmap.md)** — deferred / next (Hermes integration, Gmail email, perf)

## Layout

```
core/      Python service — state machine, brain (OpenRouter) + optional Hermes-Agent brain (ACP),
           voice (STT + Kokoro TTS with configurable voice/accent/speed/effects), perception, actions
           (desktop + browser/CDP), sessions, skills, trace log, learning memory (facts/lessons/skills),
           and mcp_actuators.py (MCP server exposing our Windows actuators to Hermes)
overlay/   Electron UI — two windows: the ambient orb + a control panel (chat-history sessions;
           config incl. voice/speed/effect + "Use Hermes brain" toggle; Stop/Interrupt/Clear); Tau theme
skills/    *.md how-tos (browser, windows11, files, system, media, web-research, vscode, clipboard)
           injected per task; hot-reload — edit to improve behavior; agent-written auto-*.md
scripts/   run.ps1 (launch both) · smoke_test.py (Phase-0 gate) · showtrace.py (read data/trace.jsonl)
           · passk.py (pass^k consistency harness) · start_chrome_debug.ps1
           · install_autostart.ps1 (run at logon) · test_e2e.py / inject.py (headless & live testing)
```

> **Current status:** Phases 0–2 built and running; Phase 3 largely in progress — see `design.md` §0
> (as-built) and `plan.md` §4. Includes sessions chat history, browser control (CDP), a per-task skill
> library, a trace log, switchable orb designs, the Tau UI, and a four-store **learning memory**
> (facts / sessions / skills / lessons — 🧠 Memory panel, `design.md` §12). **2026-07-05:** a memory +
> task-reliability hardening pass (Tiers 1–4), a UI/UX overhaul (`design.md` §10), **configurable
> voice / accent / effects** (`design.md` §7), and an opt-in **Hermes-Agent brain over ACP** prototype
> (`design.md` §13, branch `hermes-prototype`). Next: land Hermes / the Gmail email skill (`roadmap.md`).

## Quick start

```powershell
# 1) Python env (3.11–3.12 recommended for ML wheels; 3.13 works for Tier-0)
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt          # Tier-0 always; comment/uncomment tiers as you go

# 2) Configure
copy .env.example .env                    # then put your OPENROUTER_API_KEY in .env

# 3) THE GATE — validate the model first (Phase 0, P0.1)
python scripts/smoke_test.py

# 4) Run the core service
python -m core.main

# 5) Run the overlay (separate terminal)
cd overlay
npm install
npm start
```

The core and overlay talk over a local WebSocket (`127.0.0.1:8765` by default). Start the core
first, then the overlay. Push-to-talk and hotkeys are wired in Phase 0/1; see `design.md` §8/§10.

> **Privacy:** voice stays local; screen content is sent to OpenRouter when perception runs.
> Run on a personal machine. See `prd.md` NFR-Privacy.
