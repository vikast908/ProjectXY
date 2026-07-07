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
           voice: STT (faster-whisper, GPU large-v3-turbo / CPU distil-small.en, device-selectable;
           acoustic "hey jarvis" wake tap + live mic-level stream) +
           TTS (Kokoro, configurable voice/accent/speed/effects — 22 voices incl. Hindi); perception, actions
           (desktop + browser/CDP), sessions, skills, trace log, learning memory (facts/lessons/skills),
           mcp_actuators.py (MCP server exposing our Windows actuators to Hermes);
           audio/earcons.py (numpy earcons) + audio/ducking.py (pycaw audio ducking)
overlay/   Electron UI — two windows: the ambient orb (14 designs + color picker; voice-reactive,
           hover/press feedback, drag-to-reposition, position persisted) + a control panel
           (chat-history sessions with title+content search; full-page Settings/Memory views; single
           composer bar with mic/type/send/stop; activity-grouped action pills; "heard" toast pill;
           in-app confirm modal; suggestion chips on empty state; "ready — models warmed" line); Tau theme
skills/    *.md how-tos (browser, windows11, files, system, media, web-research, vscode, clipboard,
           help) injected per task; hot-reload — edit to improve behavior; agent-written auto-*.md
scripts/   run.ps1 (launch both; removes .maintenance marker) · supervisor.ps1 (20s health-check,
           auto-relaunch, .maintenance-aware) · restart_and_update.ps1 (restart + git-sync/update
           Hermes; Desktop hermes.bash/.bat wrap it) · smoke_test.py · showtrace.py · passk.py · start_chrome_debug.ps1
           · install_autostart.ps1 (registers supervisor at logon) · render_orbs.py (offline shader
           contact sheets — "never author shaders blind") · test_e2e.py / inject.py
```

> **Current status:** Phases 0–2 built and running; Phase 3 largely complete — see `design.md` §0
> (as-built) and `plan.md` §4. Includes sessions chat history, browser control (CDP), a per-task skill
> library, a trace log, switchable orb designs, the Tau UI, and a four-store **learning memory**
> (facts / sessions / skills / lessons — Memory panel, `design.md` §12). **2026-07-05:** memory +
> task-reliability hardening (Tiers 1–4), UI/UX overhaul (`design.md` §10), **configurable voice /
> accent / effects** (`design.md` §7), opt-in **Hermes-Agent brain over ACP** (`design.md` §13),
> **Speculative Perception Cache** (7–11× faster), GPU STT (faster-whisper large-v3-turbo), **orb
> overhaul** (14 designs + color picker), **production-feel hardening** (attention gate / wake word,
> earcons, spoken-error translation, LLM retry, progress narration, mic hot-swap recovery, audio ducking,
> supervisor + `.maintenance` marker, single-instance guard, ready signal — FR-24/25/26). **2026-07-06:**
> optional **Langfuse tracing + LLM-as-judge evaluations** (Helpfulness / Answer Relevance / custom Voice
> Conciseness / Toxicity on every final answer, both brains), speech simplified to **Whisper + Kokoro
> only** (alternative engines removed — GPU hangs), **spoken "stop"** aborts a running task, activity
> pills resolve to ✓/✗. **2026-07-07:** a **UI/UX craft pass** (press feedback everywhere, enter/exit
> motion, instant orb click, in-app confirms replacing native dialogs), **voice-reactive + draggable
> orb**, **acoustic wake word** ("hey jarvis" during TTS playback), **sidebar content search** (FTS5),
> **reference-informed barge-in** (works without headphones in speech gaps), and **Hindi TTS** (Kokoro
> lang `h`, no new deps). Next: land Hermes branch / Gmail email skill (`roadmap.md`).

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

> **Optional LLM tracing (Langfuse):** off by default. Set `LANGFUSE_PUBLIC_KEY` +
> `LANGFUSE_SECRET_KEY` (+ `LANGFUSE_BASE_URL` for US/self-hosted) in `.env` and `pip install langfuse`
> to trace every brain/memory/vision call — model, tokens, cost, latency — one trace per turn, grouped
> by session (`core/telemetry.py`, `design.md` §0). When on, transcripts + screen descriptions are sent
> to your Langfuse instance. `PROJECTXY_TRACING=0` force-disables.
