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
           authenticated local WebSocket gateway (`gateway.py`), atomic preference persistence (`preferences.py`),
           voice: STT (OpenRouter Fish Audio default, or local faster-whisper GPU/CPU with explicit selection;
           acoustic "hey jarvis" wake tap + live mic-level stream) +
           TTS (OpenRouter Fish Audio default; optional local Kokoro if installed separately, or SAPI);
           perception, actions (desktop + browser/CDP), sessions, skills, trace log, learning memory
           (facts/lessons/skills), mcp_actuators.py (MCP server exposing our Windows actuators to Hermes);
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

> **2026-12-26 reliability, privacy & security pass:** Single authenticated local WebSocket gateway
> (`core/gateway.py` + `overlay/core-connection.js`, token/instance in `data/core-endpoint.json`,
> authenticated health probe `scripts/core_health.py`); OpenRouter Fish Audio cloud speech disclosure
> & consent before opening the mic; desktop control **off** and permission policy **`ask`** by default
> on new profiles; Stop/Pause/mic-off discard held speech, cancel pending decisions, and mark
> interrupted desktop/browser actions `unknown` with consistent per-action IDs; in-flow Cancel preview
> banner waiting for visible acknowledgement; atomic preference rollback + client resync
> (`core/preferences.py`); session-bound turns & read-only past-chat view; Hermes stale-chunk &
> `toolCallId` isolation; FTS5 quoted-token search; default trace redaction
> (`PROJECTXY_VERBOSE_DIAGNOSTICS=1` opts back in); compact `680×480` / 125–200% DPI UI fixes;
> 41 isolated offline tests (`tests/test_controls.py`, `tests/test_panel.py`) + Node bridge check
> (`scripts/test_bridge.py`). See `improvement-plan.md` for full status & benchmarks.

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
pip install -r requirements.txt          # Tier-0 always; Kokoro is commented out (install separately for local TTS)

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

The core and Electron main process talk over a single authenticated local WebSocket (endpoint,
per-run token, and instance ID are published to `data/core-endpoint.json`). Start the core first,
then the overlay. The control panel and orb never connect to the socket or hold credentials directly.
Run the isolated test suite with:

```powershell
python -m unittest discover -s tests
python scripts/test_bridge.py
```

> **Privacy:** By default, **OpenRouter Fish Audio is used for both STT and TTS**, so captured
> speech can be sent to OpenRouter before the wake word is checked unless you choose local speech
> (`faster-whisper` / optional local `Kokoro`, which is commented out in `requirements.txt` and
> requires separate installation). Screen content is sent to OpenRouter when perception runs.
> Default diagnostics omit raw transcripts and tool payloads (`PROJECTXY_VERBOSE_DIAGNOSTICS=1`
> opts back in). Run on a personal machine. See `prd.md` NFR-Privacy.

> **Optional LLM tracing (Langfuse):** off by default. Set `LANGFUSE_PUBLIC_KEY` +
> `LANGFUSE_SECRET_KEY` (+ `LANGFUSE_BASE_URL` for US/self-hosted) in `.env` and `pip install langfuse`
> to trace every brain/memory/vision call — model, tokens, cost, latency — one trace per turn, grouped
> by session (`core/telemetry.py`, `design.md` §0). When on, transcripts + screen descriptions are sent
> to your Langfuse instance. `PROJECTXY_TRACING=0` force-disables.
