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
- ~~`webrtcvad` / `silero-vad`~~ — as-built uses a calibrated **energy VAD** in `mic.py` (silero remains a roadmap option)
- `openwakeword` — wake word (Phase 3; local pretrained `hey_jarvis`, no API key — NOT Porcupine)
- `uiautomation` (and/or `pywinauto`) — Windows accessibility tree
- `rapidocr-onnxruntime` — OCR
- `mss` + `Pillow` — screenshots
- `pyautogui` / `pydirectinput` — mouse/keyboard actions (Phase 2)
- `websockets` — IPC server
- `keyboard` — global hotkeys (or handle in Electron)
- stdlib `sqlite3` — storage
- `langfuse` *(optional)* — LLM tracing/observability; off unless keys are set (`core/telemetry.py`, design §0 2026-07-06)

**Electron overlay** (`overlay/package.json`): `electron`. Transparent, `alwaysOnTop`,
frameless, `setIgnoreMouseEvents(true,{forward:true})`; tray + `globalShortcut`.

**Brain:** `deepseek/deepseek-v4-flash` via OpenRouter (see `design.md` §2 for the exact call shape).

## 2. Repo structure

```
ProjectXY/
  prd.md  design.md  plan.md  README.md
  requirements.txt
  .env.example              # OPENROUTER_API_KEY + optional PROJECTXY_*/LANGFUSE_* overrides
  core/                     # Python service
    main.py                 # entry: state machine + WebSocket server + turn orchestration
    config.py  trace.py  state.py  telemetry.py   # telemetry.py = optional Langfuse tracing (design §0)
    mcp_actuators.py        # MCP stdio server exposing our Windows actuators (Hermes mode)
    audio/      { mic.py, stt.py, tts.py, effects.py }   # vad.py removed; wakeword.py removed 2026-07-07 (acoustic wake = a mic.py frame tap)
    brain/      { client.py, loop.py, tools.py, prompts.py, skills.py, vision.py, hermes_acp.py }
    perception/ { capture.py, screen.py, uia.py, ocr.py }
    actions/    { desktop.py, browser.py, clipboard.py, permissions.py }
    memory/     { store.py, mind.py }
  overlay/                  # Electron app (two windows: orb + control panel)
    package.json  main.js  preload.js  orb.html  app.html
    renderer/   { orb.js, orb.css, app.js, app.css }
  skills/                   # *.md how-tos (hot-reload) + agent-written auto-*.md
  scripts/                  # run.ps1 · smoke_test.py · showtrace.py · passk.py · start_chrome_debug.ps1
                            # install_autostart.ps1 (run at logon) · test_e2e.py (headless e2e)
                            # inject.py (send a typed message to the running core)
                            # render_orbs.py (offline GL shader contact sheets — audit orbs before shipping)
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
> cleanup — see `design.md` §0 and `resume.md`).
>
> **Update 2026-07-05:** the memory system shipped, then got a **Tiers 1–4 memory+reliability pass**
> (learn-from-failures/corrections, fact consolidation, keyword recall, action-time lessons,
> dreaming/profile; loop guards: repeat-block, stuck-bail, enforced verify, recitation, honest
> MAX_ROUNDS; `scripts/passk.py`); a **UI/UX overhaul** (design §10 standard); **configurable
> voice/accent/speed/effects** (design §7 + `core/audio/effects.py`); and an opt-in **Hermes-Agent
> brain over ACP** prototype (design §13, branch `hermes-prototype`). Also shipped: a
> **production-feel hardening pass** (attention gate / wake word, earcons, spoken-error translation,
> LLM retry, progress narration, voice yes/no confirms, mic hot-swap recovery, audio ducking,
> supervisor script + `.maintenance` marker, single-instance guard, ready signal, `skills/help.md`
> — FR-24/25/26; `design.md` §0). See Phase 3 below.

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
- **P2.2 Permission layer** — kill-check before every action; **destructive→confirm** (visual+spoken); denylist. *Accept:* destructive action prompts and waits. *(As-built: confirm is the `ask` **permission mode**; the default `allow` runs destructive actions without a prompt — design §0 2026-07-06.)*
- **P2.3 Shadow/preview mode** — preview each action (cancelable) + live action feed. *Accept:* actions preview before executing; feed narrates.
- **P2.4 End-to-end task** — a scripted multi-step automation under supervision. *Accept:* completes; kill aborts mid-task.

### Phase 3 — Learning, polish & UX
- **P3.1** Wake word ✅ *(shipped 2026-07-07 — openWakeWord `hey_jarvis` as a frame tap inside
  `mic.ContinuousListener`; acts during TTS playback; design §0)*. **P3.2** Barge-in during TTS:
  echo-aware + **reference-informed** *(2026-07-07: `tts.playback_level()` ground truth — normal
  threshold in playback gaps, echo-scaled only while the speaker is loud; `BARGE_ECHO_REF`)*.
  Full adaptive AEC (NLMS against the playback reference) stays deferred: a mistuned filter
  corrupts STT input for every turn, and it can't be validated headlessly.
- **P3.3 Memory system** ✅ *(shipped 2026-07-05 — `design.md` §12 + §0)* — four stores (facts /
  sessions / skills / **lessons**) so the agent learns from its own tasks and doesn't repeat
  mistakes. **M1** foundation (tables + FTS5 + `remember`/`recall` + session summaries) ✅ → **M2**
  learning loop (facts + lessons) ✅ → **M3** procedural skills (agent writes `skills/auto-*.md`) ✅ →
  **M4** consolidation + Memory panel ✅. Live-verified end-to-end. Optional embeddings remain future.
- **P3.4 Speech cleanup** ✅ *(shipped — FR-13, corrected)* — every spoken sentence is sanitized at the
  single choke point `tts.speak()` (no markdown read aloud); answers are kept concise by the **prompt**
  (voice-first 1–3 sentence summary), **not** truncated with "the rest is on your screen" (that early
  cap was removed — it's a voice assistant; the user may have no panel open).
- **P3.5 Copy transcript** ✅ *(shipped — FR-12)* — hover copy chip on every chat bubble.
- **P3.6** Latency tuning + prompt-cache optimization *(partly shipped: TTS sentence pipelining —
  sentence N+1 synthesizes while N plays; per-turn lessons snapshot)*.
- **P3.7 Launch-on-login** ✅ *(shipped — `scripts/install_autostart.ps1`, Windows Task Scheduler;
  remove with `Unregister-ScheduledTask -TaskName "ProjectXY"`). Run from source — no installer.*
- **P3.8 Configurable voice** ✅ *(shipped 2026-07-05 — FR-19)* — selectable Kokoro voice & accent
  (US/UK, m/f), speed, and local numpy audio effects (`core/audio/effects.py`: deep/chipmunk/echo/
  reverb/robot/telephone + drama/horror/radio/whisper). Panel pickers, persisted, live preview. (design §7)
- **P3.9 Memory + task-reliability hardening** ✅ *(shipped 2026-07-05 — Tiers 1–4)* — learning loop
  fires every turn (incl. failures/corrections); fact consolidation + keyword recall + action-time
  lessons + dreaming/profile; loop guards (repeat-block, stuck-bail, enforced post-condition verify,
  recitation, honest MAX_ROUNDS); `scripts/passk.py` consistency harness. (design §0, §12)
- **P3.10 Hermes-Agent brain (optional)** ⏳ *(prototype 2026-07-05 — FR-20, branch `hermes-prototype`)*
  — route turns to a local Hermes Agent over ACP; our Windows actuators exposed via MCP; approvals via
  the §9 confirm; voice/effects still apply. Latency, actuators, and approvals de-risked. (design §13)
- **P3.11 Pluggable speech engines + voice cloning** ❌ *(shipped 2026-07-05, **removed 2026-07-06** —
  FR-21/FR-22 dropped)* — the alternative STT/TTS engines + voice cloning were reverted: their isolated
  GPU workers hung and hogged the GPU. STT is now **faster-whisper only** (GPU large-v3-turbo via
  CTranslate2 / CPU distil-small.en); TTS is **Kokoro only**. (design §0 2026-07-06)
- **P3.12 Orb overhaul + ops** ✅ *(shipped 2026-07-05 — FR-23)* — 14 switchable orbs (added hologram/
  nova/hud/singularity, fixed molten; the weak ones removed after **offline GL preview**); user orb color
  picker; `scripts/restart_and_update.ps1` (+ Desktop `hermes.bash`/`.bat`) one-shot restart + Hermes git
  sync/update. (design §0)
- **P3.13 Production-feel hardening** ✅ *(shipped 2026-07-05 — FR-24/FR-25/FR-26)* — attention gate
  (wake phrase + conversation window; killed the 11%-junk-answer class at source); earcons
  (`core/audio/earcons.py`, numpy, `tts.chime()`); spoken-error translation (`_friendly_error`,
  `_deliver_answer`); LLM retry with backoff; progress narration; voice yes/no confirms; mic hot-swap
  recovery (`MIC_RECOVER`); audio ducking (`core/audio/ducking.py`, pycaw); supervisor
  (`scripts/supervisor.ps1`, 20s health-check, `.maintenance` marker); single-instance guard; atomic
  config writes; ready signal (`{type:"ready"}` + chime); `skills/help.md`. Unit-tested headlessly;
  verified live. (design §0, FR-24/25/26)
- **P3.14 Observability: Langfuse tracing + LLM-as-judge evals** ✅ *(shipped 2026-07-06 —
  NFR-Observability)* — every brain/memory/vision LLM call traced via the Langfuse OpenAI drop-in
  (opt-in via keys; no-op otherwise; `core/telemetry.py`); one trace per turn (both brains), grouped by
  session; four judge rules score each final answer (Helpfulness, Answer Relevance, custom Voice
  Conciseness, Toxicity). Same-day payoff: caught + fixed the reasoning-starvation memory bug and a
  mis-scoped evaluator. Spoken **"stop"** mid-task (`VOICE_STOP`) landed alongside. (design §0)

> **Update 2026-12-26 (Reliability, privacy & auth pass):** Single authenticated local WebSocket
> gateway (`core/gateway.py` + `overlay/core-connection.js` + `scripts/core_health.py`), OpenRouter
> Fish Audio defaults with cloud STT consent gate, desktop control off + `ask` permission default on
> new profiles, Stop/Cancel/preview/actionId hardening across desktop/browser/Hermes, atomic
> preference rollback + resync (`core/preferences.py`), FTS5 token quoting, trace redaction, compact
> `680×480` / high-DPI UI fixes, and isolated regression tests (`tests/`, `scripts/scratch_core.py`,
> `scripts/test_bridge.py` — 41 tests passing). See `design.md` §0 and `improvement-plan.md`.

## 5. Risks & mitigations
- **Model capability (vision/tools) unconfirmed** → P0.1 gates the build; design degrades to UIA/OCR text if vision is absent.
- **UIA coverage uneven** → scope to focused window, filter, cap; OCR/vision fallback (design §5).
- **Autonomy is slow/error-prone** → supervision: shadow mode, confirmations, kill switch (design §9). Framed as *supervised* automation, not unattended.
- **History/image token growth** → prune stale screenshots, keep only latest, summarize (design §4).
- **Barge-in is hard** → v1 mic-gating; real AEC deferred to P3.2.
- **Latency** → three budgets + instant UI acknowledgment; GPU recommended.
- **Privacy** → OpenRouter Fish Audio is the default for STT and TTS (cloud STT requires explicit consent before opening the mic; local faster-whisper / optional Kokoro / SAPI remain selectable); screen content leaves the machine on perception/remote vision; default diagnostics redact transcripts and payloads; personal machine only; visible active-indicator.
