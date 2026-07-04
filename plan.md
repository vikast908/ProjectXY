# Plan — ProjectXY ("Jarvis" Voice + Screen Overlay Agent)

> **Doc set:** `prd.md` (what & why) → `design.md` (how it works & looks) → **`plan.md`** (this — build order & how to start).

This is the execution roadmap. It assumes `prd.md` and `design.md` have been read.

---

## 0. For the implementing agent — start here

1. **Read `prd.md` then `design.md` first.** They define the requirements and the design; this
   plan only sequences the work.
2. **Prerequisites:**
   - Windows 11, **GPU recommended** (for faster-whisper + Kokoro latency; CPU works but is slow).
   - Python 3.11+, Node.js 20+.
   - An **OpenRouter API key** in env var `OPENROUTER_API_KEY`.
3. **Do Phase 0 Task P0.1 (the smoke-test) before anything else** — it validates the model's
   vision + tool-calling support, which the whole design assumes. Do not build on top until it passes.
4. Build phases in order; each task lists its acceptance criterion.

## 1. Tech stack & dependencies

**Python core** (`requirements.txt`):
- `openai` — OpenRouter client (OpenAI-compatible; base_url `https://openrouter.ai/api/v1`)
- `faster-whisper` — local STT
- `kokoro` (+ `soundfile`/`sounddevice`) — local TTS
- `webrtcvad` or `silero-vad` — voice activity detection / endpointing
- `pvporcupine` — wake word (Phase 3; "Jarvis" is a built-in keyword)
- `uiautomation` (and/or `pywinauto`) — Windows accessibility tree
- `rapidocr-onnxruntime` — OCR
- `mss` + `Pillow` — screenshots
- `pyautogui` / `pydirectinput` — mouse/keyboard actions (Phase 2)
- `websockets` — IPC server
- `keyboard` — global hotkeys (or handle in Electron)
- stdlib `sqlite3` — storage

**Electron overlay** (`overlay/package.json`): `electron`. Transparent, `alwaysOnTop`,
frameless, `setIgnoreMouseEvents(true,{forward:true})`; tray + `globalShortcut`.

**Brain:** `deepseek/deepseek-v4-flash` via OpenRouter (see `design.md` §2 for the exact call shape).

## 2. Repo structure

```
ProjectXY/
  prd.md  design.md  plan.md  README.md
  requirements.txt
  .env.example              # OPENROUTER_API_KEY, PORCUPINE_KEY (phase 3), ...
  core/                     # Python service
    main.py                 # entry: state machine + WebSocket server
    config.py
    audio/      { wakeword.py, stt.py, tts.py, vad.py }
    brain/      { client.py, loop.py, tools.py, prompts.py }
    perception/ { screen.py, uia.py, ocr.py }
    actions/    { desktop.py, permissions.py }
    memory/     { store.py }
  overlay/                  # Electron app (two windows: orb + control panel)
    package.json  main.js  preload.js  orb.html  app.html
    renderer/   { orb.js, orb.css, app.js, app.css }
```

## 3. Latency budgets (targets, see `design.md` §3)
Chat ~1–2.5s · Vision ~3–8s · Action step multi-second. UI acknowledges input instantly.

## 4. Phased milestones

> **Status (2026-07-04):** Phases 0–2 are built and running (voice loop, perception, action tools,
> permission / shadow / kill). Recent upgrades landed on top: **sessions** chat history (extends
> P1.5), a **Start/Stop latency** fix, an **agentic task-reliability pass** (`distil-small.en` STT +
> beam + domain prompt, VAD pre-roll, query-aware perception, OCR-box `click_target`, execution-policy
> prompt, reasoning escalation), the **Tau** UI palette, **browser control via CDP**, a **clipboard**
> tool, a hot-reloading **skill library** (`skills/`: browser, windows11, files, system, media,
> web-research, vscode, clipboard), and a machine-readable **trace log** (`data/trace.jsonl`, read via
> `scripts/showtrace.py`). See `design.md` §0 for as-built detail; `roadmap.md` for what's deferred.
> Hardened 2026-07-05 by a max-effort code review (15 correctness/robustness fixes + dead-code
> cleanup — see `design.md` §0 and `resume.md`). Remaining work is Phase 3.

### Phase 0 — Skeleton & validation
- **P0.1 OpenRouter smoke-test** — script that calls `deepseek/deepseek-v4-flash` and verifies:
  (a) text response, (b) **tool/function calling**, (c) **image input** (send a test screenshot).
  *Accept:* all three confirmed, or vision/tools documented as unsupported (design already degrades).
- **P0.2 Electron overlay** — transparent, always-on-top, frameless, tray, **click-through**
  (mouse passes through except over the orb). *Accept:* overlay visible, doesn't block clicks on apps beneath.
- **P0.3 Python core + WebSocket** — service with the state machine (`Off/Listening/Active/Paused`);
  overlay reflects state over WS (text/events only, **no audio on the wire**). *Accept:* state changes render in overlay.
- **P0.4 Global hotkeys** — activate, pause, **kill**. *Accept:* kill hotkey stops the loop/process.

### Phase 1 — Screen-aware voice copilot (primary value)
- **P1.1 Voice loop** — push-to-talk → VAD endpoint → faster-whisper → model (stream) →
  sentence-chunked Kokoro TTS. *Accept:* spoken Q → spoken A end-to-end.
- **P1.2 Barge-in (v1)** — gate mic during TTS; user speech stops playback + starts new turn. *Accept:* talking over it interrupts cleanly.
- **P1.3 Perception** — `capture_screen` (scoped UIA tree + OCR + optional screenshot); wire into loop. *Accept:* "what's this error?" on a visible error returns a correct spoken answer.
- **P1.4 Overlay states + takeover** — orb states (design §10); expand to show rich answers, dismiss. *Accept:* states legible; takeover expands/dismisses.
- **P1.5 Pause/resume + memory** — pause mutes mic; sqlite conversation history. *Accept:* pause/resume works; history persists across restart.

### Phase 2 — Scoped desktop automation (supervised)
- **P2.1 Action tools** — `click_element/click_at/type_text/press_keys/scroll/open_app/run_shell`. *Accept:* each tool works in isolation.
- **P2.2 Permission layer** — kill-check before every action; **destructive→confirm** (visual+spoken); denylist. *Accept:* destructive action prompts and waits.
- **P2.3 Shadow/preview mode** — preview each action (cancelable) + live action feed. *Accept:* actions preview before executing; feed narrates.
- **P2.4 End-to-end task** — a scripted multi-step automation under supervision. *Accept:* completes; kill aborts mid-task.

### Phase 3 — Learning, polish & UX
- **P3.1** Wake word ("Jarvis", Porcupine) → always-listening mode. **P3.2** True barge-in with
  acoustic echo cancellation (open mic during TTS).
- **P3.3 Memory system** ✅ *(shipped 2026-07-05 — `design.md` §12 + §0)* — four stores (facts /
  sessions / skills / **lessons**) so the agent learns from its own tasks and doesn't repeat
  mistakes. **M1** foundation (tables + FTS5 + `remember`/`recall` + session summaries) ✅ → **M2**
  learning loop (facts + lessons) ✅ → **M3** procedural skills (agent writes `skills/auto-*.md`) ✅ →
  **M4** consolidation + Memory panel ✅. Live-verified end-to-end. Optional embeddings remain future.
- **P3.4 Speech cleanup** ✅ *(shipped — FR-13)* — every spoken sentence is sanitized (no markdown
  symbols read aloud) and long answers are spoken only up to `SPEECH_MAX_CHARS` (~20 s), then
  "the rest is on your screen"; the panel keeps the full text.
- **P3.5 Copy transcript** ✅ *(shipped — FR-12)* — hover copy chip on every chat bubble.
- **P3.6** Latency tuning + prompt-cache optimization. **P3.7** Launch-on-login (Task Scheduler).
  *Run from source — no installer for a personal tool.*

## 5. Risks & mitigations
- **Model capability (vision/tools) unconfirmed** → P0.1 gates the build; design degrades to UIA/OCR text if vision is absent.
- **UIA coverage uneven** → scope to focused window, filter, cap; OCR/vision fallback (design §5).
- **Autonomy is slow/error-prone** → supervision: shadow mode, confirmations, kill switch (design §9). Framed as *supervised* automation, not unattended.
- **History/image token growth** → prune stale screenshots, keep only latest, summarize (design §4).
- **Barge-in is hard** → v1 mic-gating; real AEC deferred to P3.2.
- **Latency** → three budgets + instant UI acknowledgment; GPU recommended.
- **Privacy** → voice local; screen content leaves the machine on perception; personal machine only; visible active-indicator.
