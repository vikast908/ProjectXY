# ProjectXY — Jarvis

**A personal, always-on Windows 11 voice and screen overlay agent.** Talk to a tiny, floating WebGL orb or open the Tau control panel to ask about what is on your screen, drive apps and Chrome, and keep durable local history and learning memory — with explicit consent, cancellation, and safety gates.

![Platform](https://img.shields.io/badge/platform-Windows%2011-0078D4?style=flat-square)
![Python](https://img.shields.io/badge/python-3.11%20|%203.12-3776AB?style=flat-square)
![Electron](https://img.shields.io/badge/electron-33-47848F?style=flat-square)
![OpenRouter](https://img.shields.io/badge/brain-OpenRouter-1B3FA0?style=flat-square)
![Tests](https://img.shields.io/badge/tests-41%20offline%20passing-16A34A?style=flat-square)

---

## Highlights

| Area | What it does |
| --- | --- |
| **Voice loop** | Open-mic listening with Silero/energy VAD, semantic endpointing, earcons, audio ducking, mic hot-swap recovery, reference-informed barge-in, acoustic `"hey jarvis"` wake tap during playback, and spoken `"stop"` mid-task. |
| **Speech routes** | Defaults to **OpenRouter Fish Audio** for STT (`fish-audio/transcribe-2-pro:free`) and TTS (`fish-audio/s3-pro:free`). Local **faster-whisper** (GPU `large-v3-turbo` / CPU `distil-small.en`), separately installed local **Kokoro** (US/UK/Hindi voices), and Windows **SAPI** remain selectable, plus local DSP voice effects. |
| **Screen perception** | Scoped Windows UI Automation element tree with fast-path bypass, on-demand RapidOCR, optional remote vision helper description, and a perceptual-hash Speculative Perception Cache. |
| **Desktop & browser control** | Desktop actions (`click`, `type`, `press_keys`, `scroll`, `open_app`, `run_shell`, clipboard) and deterministic **Chrome DevTools Protocol (Playwright)** web control with cross-context locking so browser tasks never leak keystrokes into desktop apps. |
| **Ambient orb & panel** | Two Electron windows: a 150px transparent, click-through, draggable WebGL orb (**14 shaders**, fixed/auto hue, voice-reactive glow, non-color-only state rings) and a light **Tau** control panel with FTS5 chat search, grouped activity pills, Settings, and Memory views. |
| **Learning memory** | Four SQLite/file stores (**facts**, **sessions**, **lessons**, **skills**) with background consolidation, keyword recall, action-time lesson injection, editable user profile, and hot-reloadable task skills (`skills/*.md`). |
| **Safety & auth** | Single authenticated local WebSocket gateway (per-run token/instance in `data/core-endpoint.json`), desktop control **off** and permission policy **`ask`** by default on new profiles, cloud STT consent gate, in-flow **Cancel step** preview banner, durable request deduplication, and redacted default traces. |
| **Optional Hermes brain** | Route turns to a local **Hermes Agent** over ACP (`core/brain/hermes_acp.py`) with isolated turn/tool IDs, approval forwarding, and optional Windows actuator MCP server (`core/mcp_actuators.py`). |

---

## Architecture

```mermaid
flowchart LR
  Orb["Ambient Orb (WebGL)"] -- "Scoped IPC" --> Main["Electron Main Process"]
  Panel["Tau Control Panel"] -- "Scoped IPC" --> Main
  Main -- "Single Authenticated WS" --> Gateway["core/gateway.py"]
  Gateway --> Core["core/main.py (State Machine & Turns)"]
  Core --> Speech["Speech (STT / TTS / VAD / Wake)"]
  Core --> Brain["OpenRouter Loop or Hermes ACP"]
  Core --> Policy["Action Policy & Confirm/Preview"]
  Policy --> Desktop["Desktop / UIA / OCR / Clipboard"]
  Policy --> Browser["Chrome CDP (Playwright)"]
  Core --> Store["SQLite Memory + FTS5 + Redacted Trace"]
```

Only Electron's main process reads `data/core-endpoint.json` and holds the authenticated WebSocket connection (`overlay/core-connection.js`). The orb receives only state, mic level, and appearance; neither renderer holds credentials or connects directly to the core.

---

## Quick start

### Prerequisites
- **Windows 11** (GPU recommended if using local faster-whisper / Kokoro)
- **Python 3.11 or 3.12** (3.13 works for Tier-0 without Kokoro)
- **Node.js 20+**
- An **OpenRouter API key** from [openrouter.ai/keys](https://openrouter.ai/keys)

### 1. Install dependencies

```powershell
python -m venv .venv312
.\.venv312\Scripts\Activate.ps1
pip install -r requirements.txt          # Kokoro is commented out; install separately for local TTS

cd overlay
npm install
cd ..
```

### 2. Configure environment

```powershell
copy .env.example .env
# Set OPENROUTER_API_KEY=... in .env
```

### 3. Validate the model (smoke test)

```powershell
python scripts/smoke_test.py
```

### 4. Run ProjectXY

Launch **both** core and overlay together:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run.ps1
```

Or run them separately (core first, then overlay):

```powershell
# Terminal 1 — core service
python -m core.main

# Terminal 2 — Electron overlay
cd overlay
npm start
```

### Optional ops helpers

- **Always-on watchdog:** `powershell -ExecutionPolicy Bypass -File scripts\supervisor.ps1` (runs the authenticated `scripts/core_health.py` probe every 20s; respects `data\.maintenance`).
- **Start at logon:** `powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1`.
- **Restart + sync Hermes:** `powershell -ExecutionPolicy Bypass -File scripts\restart_and_update.ps1`.
- **Chrome debug session (use your own Chrome profile/logins with CDP):** `powershell -ExecutionPolicy Bypass -File scripts\start_chrome_debug.ps1`.

---

## Controls & hotkeys

| Input | Action |
| --- | --- |
| **Orb single-click** | Toggle open-mic listening immediately (300ms bounce guard) |
| **Orb drag (> 5px)** | Reposition orb (clamped to work area, persisted across restarts) |
| **Orb right-click** | Toggle control panel |
| **`Ctrl+Alt+J`** | Talk / toggle listening |
| **`Ctrl+Alt+P`** | Pause / resume |
| **`Ctrl+Alt+.`** | **Stop** current reply, speech, preview, or task (works even with renderer hidden) |
| **`Ctrl+Alt+O`** | Open / hide control panel |
| **Spoken `"stop"` / `"cancel"`** | Abort a running task mid-execution (`PROJECTXY_VOICE_STOP=1`) |
| **Spoken `"pause listening"`** | Pause the mic and enter paused state |

Orb states use distinct rings as well as color (safe for color vision, high contrast, and reduced motion): **solid cyan ring** = mic open, **double amber ring** = decision/preview pending, **dashed grey ring + desaturated shader** = offline.

---

## Privacy, safety & defaults

- **Cloud speech disclosure & consent:** By default, **OpenRouter Fish Audio** handles both STT and TTS, so captured speech may be sent to OpenRouter before wake-word filtering unless you switch to local speech. The first Listen action asks for explicit consent before opening the mic on a cloud STT route.
- **Local speech option:** Select **Local Whisper** in Settings → *Speech recognition* for offline STT. For offline TTS, select **Local · Windows voice** (`SAPI`) or install **Kokoro** separately (commented out in `requirements.txt`). Note that a local speech route can still use a cloud LLM brain.
- **Screen content:** Screenshots/OCR text are sent to OpenRouter when screen perception or the remote vision helper runs (labeled `"Describing the screen (remote vision)"` in the activity feed).
- **Safe new-profile defaults:** Desktop control starts **off** (`enable_actions=False`) and destructive action policy defaults to **`ask`**. Previews show an in-flow **Cancel step** banner that waits for visible panel acknowledgement and fails closed on disconnect.
- **Diagnostics & redaction:** `data/trace.jsonl` and action logs omit raw transcripts and tool payloads by default. Set `PROJECTXY_VERBOSE_DIAGNOSTICS=1` only when actively debugging locally.
- **Optional Langfuse tracing:** Off by default. Setting both `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` (plus `pip install langfuse`) sends turn traces and screen descriptions to your configured Langfuse instance; `PROJECTXY_TRACING=0` force-disables.

> Run ProjectXY on a personal machine.

---

## Key configuration (`.env`)

All overrides live in `core/config.py` and are documented in [`.env.example`](.env.example). Common ones:

| Variable | Default | Purpose |
| --- | --- | --- |
| `OPENROUTER_API_KEY` | *(required)* | API key for the OpenRouter brain (and default Fish Audio STT/TTS) |
| `PROJECTXY_MODEL` | `openrouter/free` | Primary chat & tool-calling model |
| `PROJECTXY_VISION_MODEL` | `openrouter/free` | Vision helper model for describing screenshots (empty disables) |
| `PROJECTXY_STT_BACKEND` | `openrouter` | `openrouter` \| `local` \| `auto` |
| `PROJECTXY_TTS_BACKEND` | `openrouter` | `openrouter` \| `kokoro` \| `sapi` \| `auto` |
| `PROJECTXY_PERMISSIONS` | `ask` | Default policy for destructive actions (`ask` \| `allow`) |
| `PROJECTXY_ATTENTION` | `smart` | `smart` (wake phrase + 75s window) \| `always` |
| `PROJECTXY_VOICE_STOP` | `1` | Allow spoken `"stop"`/`"cancel"` during silent tool execution |
| `PROJECTXY_MEMORY` | `1` | Enable recall & background auto-learning |
| `PROJECTXY_HERMES` | `0` | Opt-in Hermes Agent ACP brain (`PROJECTXY_HERMES_ACTUATORS=1` exposes MCP tools) |
| `PROJECTXY_VERBOSE_DIAGNOSTICS` | `0` | Opt in to full transcript/tool-payload diagnostic logs |

---

## Testing & diagnostics

All automated tests run against isolated temporary profiles and leave `data/` untouched:

```powershell
# 41 isolated unit + headless Playwright panel/orb tests
.venv312\Scripts\python.exe -m unittest discover -s tests

# Authenticated Node/Python gateway & health-probe check
.venv312\Scripts\python.exe scripts/test_bridge.py

# Inspect local trace log (last turn or errors)
python scripts/showtrace.py
python scripts/showtrace.py --errors

# Offline WebGL shader contact sheets for all 14 orb designs
python scripts/render_orbs.py
```

---

## Project layout

```text
core/
  main.py               State machine, turn coordinator, audio/event orchestration
  gateway.py            Authenticated local WebSocket gateway + request-ID dedup
  preferences.py        Validation, atomic preference save, rollback on write error
  config.py             Central env/config defaults
  trace.py              Redacted structured JSONL trace logger
  telemetry.py          Optional opt-in Langfuse tracing
  mcp_actuators.py      Optional MCP stdio server exposing Windows actuators to Hermes
  audio/                mic.py (VAD, hot-swap, wake tap), stt.py, tts.py, effects.py, earcons.py, ducking.py
  brain/                client.py, loop.py, tools.py, prompts.py, skills.py, vision.py, hermes_acp.py
  perception/           capture.py, screen.py, uia.py, ocr.py
  actions/              desktop.py, browser.py, clipboard.py, permissions.py
  memory/               store.py (SQLite + FTS5), mind.py (recall, reflect, dreaming)
overlay/
  main.js               Electron main process, tray, global hotkeys, IPC guardrails
  core-connection.js    Single authenticated WS client for main process
  preload.js            Scoped contextBridge IPC for panel and orb
  app.html / orb.html   Tau control panel & floating ambient orb windows
  renderer/             app.js, app.css, orb.js (14 WebGL shaders), orb.css
skills/                 Hot-reloadable task guides (browser, clipboard, files, help, media,
                        system, vscode, web-research, windows11) + generated auto-*.md
scripts/                run.ps1 · supervisor.ps1 · restart_and_update.ps1 · install_autostart.ps1
                        start_chrome_debug.ps1 · core_health.py · scratch_core.py · test_bridge.py
                        smoke_test.py · showtrace.py · render_orbs.py · passk.py · inject.py · test_e2e.py
tests/                  test_controls.py (backend & safety) · test_panel.py (Playwright UI & orb)
```

---

## Documentation

| Doc | Purpose |
| --- | --- |
| [`prd.md`](prd.md) | Product requirements, functional specs, privacy & safety NFRs |
| [`design.md`](design.md) | Architecture & UX design (§0 is the authoritative as-built log) |
| [`plan.md`](plan.md) | Build phases, milestones, and risks |
| [`roadmap.md`](roadmap.md) | Shipped upgrades, deferred work, and live caveats |
| [`improvement-plan.md`](improvement-plan.md) | 2026-12-26 audit, interaction matrix, benchmarks, and remaining live items |
| [`CLAUDE.md`](CLAUDE.md) | Repo conventions, Windows restart gotchas, and contributor/agent guidance |

> **Current live caveats:** The installed local `hermes.exe` (v1.1.1) warns about a Python 3.14 dependency venv vs Python 3.11 interpreter mismatch; switching TTS to `sapi` mid-session after starting on another backend requires a core restart; hardware mic unplug recovery, audio ducking, Narrator, and live OpenRouter latency still warrant live verification.
