# CLAUDE.md — ProjectXY

Auto-loaded guidance for **any** AI session working in this repo. Read this, then **`design.md` §0**
(the as-built truth). If a local `resume.md` is present (gitignored), read it too — it has the full
lessons list and current state. These rules exist because we already hit each failure once.

**What this is:** "Jarvis", an always-on Windows 11 voice + screen overlay agent. A Python **core**
(`python -m core.main`, WebSocket `127.0.0.1:8765`) + an Electron **overlay** (ambient orb + control
panel). Brain = `deepseek/deepseek-v4-flash` (OpenRouter); STT = faster-whisper (GPU `large-v3` /
CPU `distil-small.en`, device-selectable — §Voice input);
TTS = Kokoro (local, **voice/accent/speed/effect configurable** — §Voice); browser control =
Playwright/CDP. **Optional:** route turns to a local **Hermes Agent** over ACP instead of the built-in
loop (`hermes_mode`, opt-in — §Hermes). Doc set: `prd.md` → `design.md` (§0 = as-built) → `plan.md`
→ `roadmap.md`.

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
- **One-shot restart + Hermes sync:** `scripts/restart_and_update.ps1` (the user's Desktop `hermes.bash`
  wraps it) stops app+Hermes, `git pull`s the Hermes checkout (NousResearch/hermes-agent) + runs
  `hermes update`, then relaunches core+overlay. Update runs BEFORE the core starts, so the Hermes brain
  (which spawns `hermes acp` from that install) always gets the latest.
- **Supervisor** (`scripts/supervisor.ps1`): TCP health-checks port 8765 every 20s; 2 failures →
  relaunches core + overlay; registered at logon by `install_autostart.ps1`. **`data/.maintenance`
  marker**: written by "Turn off" (`core._shutdown`) and `restart_and_update.ps1`, removed by
  `run.ps1` — while it exists the supervisor skips restarts. This is how intentional shutdowns don't
  get resurrected. If the supervisor keeps relaunching a broken core, create `data/.maintenance`
  manually to pause it, fix the issue, then `run.ps1` to re-arm.
- **Mic hot-swap recovery** (`core/audio/mic.py`): `config.MIC_RECOVER` / `MIC_RECOVER_INTERVAL_S`
  (default 2s). On headset unplug the listener reopens; on recover it speaks "Microphone is back."
  Trace kinds: `mic_lost` / `mic_recovered`.
- Overlay auto-reconnects (~1 s) → expect **2 WS clients** (orb + panel). Changing the STT model
  triggers a one-time ~150 MB download (pre-download or the first turn stalls).

## Debugging ("check the log")

**`data/trace.jsonl`** — machine-readable, per-turn, FULL content (transcript, each model round +
tool calls, tool args + results incl. which click resolver won, timings, tracebacks). Read it with
**`python scripts/showtrace.py [N|--errors]`**. `data/projectxy.log` is the human trace.

**Langfuse tracing (optional cloud observability; `core/telemetry.py`, design §0 2026-07-06).** OFF
unless `LANGFUSE_PUBLIC_KEY`+`LANGFUSE_SECRET_KEY` are set AND `langfuse` is installed (`PROJECTXY_
TRACING=0` force-disables); no-op otherwise. When on, the **OpenAI drop-in** captures every brain/
memory/vision LLM call as a *generation* (model, tokens→cost, latency); `Brain.run_turn` wraps each
turn in a span so rounds + tool-time vision **nest** under one trace, grouped by the episodic session
id, tagged `local-brain`; memory-loop calls are their own `memory-*` traces. Query it with the
**langfuse skill** (`.claude/skills/langfuse/`) via `npx langfuse-cli` — it surfaces failures
`trace.jsonl` can't (e.g. it caught reasoning tokens starving `_chat_json` to empty `content`; see
below). Host resolves from `LANGFUSE_HOST` **or** `LANGFUSE_BASE_URL` (this repo's `.env` uses the
**US** region). Hermes mode is NOT traced (external process, its own observability). Deps are additive
(OpenTelemetry only — no numpy/torch change); import is off-loop in `_warm_all` so it never gates the
WS bind, and `Brain.client` is lazy for the same reason. **When a reasoning-by-default model (deepseek
v4) makes a `max_tokens`-capped JSON call, disable reasoning** (`extra_body={"reasoning":{"enabled":
False}}`) — hidden reasoning can eat the whole cap and starve `content` to None (fixed in
`mind._chat_json`; it now logs `memory_error: empty content` instead of failing silently).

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
- **Attention gate (open mic):** `config.ATTENTION_MODE` `"smart"` (default) / `"always"`. In smart
  mode, unaddressed speech (no wake phrase + no active window) → trace kind `unaddressed` + WS
  `{type:"heard"}` → panel toast only; never the LLM. Wake phrases: `config.WAKE_PHRASES` (jarvis /
  hey jarvis / ok jarvis / okay jarvis / jervis; word-boundary matched). Conversation window:
  `ATTENTION_WINDOW_S=75s`, reset by every addressed turn, end of speech, PTT, or barge-in.
  WS `set_attention`; persisted. **Barge-in must bump the attention window** (already does) — or an
  expired window silently eats the interruption.
- **Earcons / never speak raw errors:** `tts.chime(kind)` plays numpy-synthesized cues (listen / off /
  ack / error / ready) via `_audio_q.put_nowait` — use `put_nowait`, never blocking `put`, from
  event-loop code. Raw error strings are translated by `_friendly_error` before speaking; junk/empty
  answers are caught by `_deliver_answer`. `config.EARCONS` (`PROJECTXY_EARCONS`).
- **Voice input (STT) is accent-tuned + device-selectable** (`core/audio/stt.py`, `config.STT_*`):
  GPU (`STT_DEVICE=auto`) runs **`large-v3`** on the RTX via CTranslate2 (~0.6s/utterance; needs pip
  `nvidia-cublas-cu12`+`nvidia-cudnn-cu12`, whose DLLs `stt._add_cuda_dlls()` adds to PATH); CPU falls
  back to `distil-small.en` then `base.en`. **beam=5 + temperature fallback + an Indian-English
  `initial_prompt`** for accent robustness; learned mishear terms via `append_terms`. Settings → Speech
  recognition; persisted. Change the model per device with `STT_MODEL_GPU`/`STT_MODEL_CPU`.
- **Endpointing/turn-taking (`core/audio/mic.py`):** neural **Silero VAD** (bundled with faster-whisper,
  onnxruntime, no new dep; `VAD_USE_SILERO`, energy fallback); base end-silence **800ms** (`VAD_SILENCE_MS`)
  so pauses don't cut you off; **semantic endpointing** holds+merges a turn that trails off on a
  continuation word (`stt.looks_incomplete`, `VAD_CONTINUE_MS`, in `main._turn_from_audio`); **echo-aware
  barge-in** (`BARGE_IN`) keeps the mic open while speaking and interrupts only on speech above the echo
  floor×`BARGE_ECHO_FACTOR` for `BARGE_MIN_MS`. All flag-guarded → degrade to the prior energy-VAD path.
  Mic-side behaviour needs LIVE tuning (can't be validated headlessly); flags above are the knobs.
- **Speech engines are pluggable** (Settings; `config.STT_ENGINE`/`TTS_ENGINE`): STT `parakeet`
  (NVIDIA Parakeet TDT — best on Indian accent) | `whisper` (large-v3-turbo); TTS `chatterbox`
  (most natural + voice cloning via `TTS_CLONE_REF`) | `kokoro`. **Chatterbox & Parakeet run in
  ISOLATED venvs as stdio subprocess workers** (`core/audio/worker.py` + `*_client.py` ↔
  `scripts/*_worker.py`) — Chatterbox's deps (numpy 1.26/torch 2.6) would wreck the core env, and
  Parakeet runs via **onnx-asr** (NOT NeMo — NeMo hard-crashes on Windows, exit 5), isolated too.
  Venvs live outside OneDrive (`%LOCALAPPDATA%\ProjectXY\venvs`), built by `scripts/setup_*.ps1`.
  `available()`=False until installed → STT falls back parakeet→whisper, TTS chatterbox→kokoro (never
  breaks). NEVER `pip install chatterbox-tts` into `.venv312` — it downgrades numpy/torch and breaks
  Kokoro + the VAD. Chatterbox's perth watermarker ships as None on this env → the worker patches a
  no-op (else load crashes). Parakeet = onnx-asr (`onnx-asr[cpu]` + `huggingface_hub`); ~0.8s/utterance.
  Isolated engine venvs live in `%LOCALAPPDATA%\ProjectXY\venvs` (built by `scripts/setup_*.ps1`); each
  worker self-exits via a **parent-PID watchdog** so GPU workers never orphan (that caused a "mic gated"
  crash). `worker.request()` waits WITHOUT its lock so `stop()`/barge-in can kill a hung synth.
- **Voice cloning is NAMED + auto-cleaned** (`data/cloned_voices.json`; panel add/select/remove): every
  reference (`.wav/.m4a/.mp3` → 24k mono via bundled `imageio-ffmpeg`) is **dereverbed (nara_wpe) +
  denoised (noisereduce) + trimmed/normalized** before cloning (`config.TTS_CLONE_CLEAN`) — Chatterbox
  copies the room otherwise. Selecting a clone forces `TTS_ENGINE=chatterbox`.
- **Orbs: never author shaders blind.** 14 designs in `overlay/renderer/orb.js`; `ui_prefs.orb_color`
  (`auto`|hue, WS `set_orb_color`) drives a user color (panel swatch + Reset). To add/fix an orb, RENDER it first (a moderngl
  standalone context → PNG, then look) — shipping shaders unseen produced junk once. Keep them seam-free
  (Cartesian noise or `sin(a*N)`, not raw `atan`).
- **Panel visuals: verify with the Playwright screenshot harness before shipping** (same rule as orbs). Stub `window.overlay` in preload, load `app.html` headlessly against the live core, screenshot every state (base/chat/settings/memory/confirm/heard/wide). A `hidden`-attribute vs CSS `display` conflict won't show up any other way.
- **Voice output is configurable** (all local, no deps/keys): `config.TTS_VOICE` (Kokoro voice; 1st
  char = accent/lang, `a`=US `b`=UK — `VOICE_CATALOG` has 18 US/UK voices; non-default voices download
  once on first use), `TTS_SPEED` (Kokoro-native), `TTS_EFFECT` (`core/audio/effects.py` — numpy DSP:
  deep/chipmunk/echo/reverb/robot/telephone + drama/horror/radio/whisper presets). `tts.py` caches a
  KPipeline **per accent** and is **pipelined**: sentence N+1 synthesizes while N plays (synth producer →
  `_audio_q` → `_play_loop`; stop() gen-purges both; `busy()` spans the whole pipeline so the mic gate
  can't flicker). Panel pickers → WS `set_voice`/`set_speed`/`set_effect`, persisted, live preview.
  Applies in BOTH local and Hermes mode. Saying "pause listening"/"go to sleep" pauses locally (no LLM).
- **Task-loop reliability is enforced in `brain/loop.py`, not just prompted** (a budget model won't
  self-verify or stop looping on prompt alone): never repeat an identical failed `(tool,args)` in a turn
  (`_turn_failed_sigs`); **bail honestly after `FAIL_BUDGET` failures** instead of grinding to
  `MAX_ROUNDS`; **enforce a post-condition read** before the model may claim success after a mutating
  action (`browser_type` also reads the field back); **recite the goal** after `RECITE_AFTER` rounds;
  browser **entry-routing** + continuation lock (see below).
- **Web tasks = browser tools only.** `capture_screen` is blind inside web pages (returns just the
  browser frame); it warns when the foreground is a browser. Use `browser_read`/`browser_click`/
  `browser_type`. Never `type_text`/`press_keys` for web input — pyautogui types into the focused OS
  window and can leak keystrokes into the wrong app (a post once landed in the terminal). This is now
  **enforced** in `tools._dispatch`: a browser task locks out desktop actuators (media keys exempt).
  `uia.foreground_is_browser()` detects a browser by **process name** (chrome/msedge/firefox/…), not
  just window title; the loop **steers to browser tools at turn start** when a browser is foreground and
  keeps the lock across a follow-up turn (`_last_turn_used_browser`). **Gotcha:** `browser_*` drives a
  **separate automation Chrome** (`data/chrome-automation`), NOT necessarily the tab you're looking at —
  to play/pause a video already on screen use a **media key** (`press_keys 'playpause'`), not browser nav.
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

## Memory (design §12, shipped + hardened)

Four stores in `core/memory/`: **facts** + **lessons** (`store.py` tables), **sessions** (episodic,
FTS5), **skills** (procedural = `skills/*.md`, incl. agent-written `auto-*.md`). `mind.py` does recall
(injected as a system message after skills, sync/no-LLM) + the background learning loop (cheap JSON LLM
via `to_thread` in `_learn_bg`, never blocking a turn). Tools: `remember`/`recall`. Local SQLite only
(`data/`, gitignored) — never leaves the machine. Toggle `app.memory_on` (`ui_prefs.json`); off = no
recall/auto-learn, stored memory kept. **In Hermes mode this loop is skipped — Hermes owns memory.**

As-built the loop now exceeds the original §12 (all local, all off the turn):
- **Learns from EVERY non-trivial turn** — incl. failed / canceled / empty-answer ones (strongest
  signal); `reflect` sees the PREVIOUS exchange so a correction ("I said agentic, not authentic")
  becomes a fact + lesson (+ an STT-correction term via `stt.append_terms`, persisted in `mem_kv`).
- **Consolidation, not append+dedup:** `_upsert_fact` reconciles each new fact vs. its neighbors →
  ADD / UPDATE(supersede) / SKIP (`mem_facts.valid_to`/`superseded_by`). **Keyword enrichment**
  (`keywords` col) makes recall paraphrase-robust; `search_turns` is `ORDER BY rank`.
- **Action-time lessons:** a matching lesson is injected into the tool result as the agent acts with
  that tool (`mind.lessons_for_action`).
- **Dreaming:** `_dream_loop` every `MEM_DREAM_MINUTES` summarizes idle sessions + synthesizes an
  editable user **profile** (`mem_kv`) injected each turn; sessions also summarize on shutdown.
- **Measure:** `scripts/passk.py` = a pass^k consistency harness (drives the running core N× per task).

## Hermes mode (optional brain, opt-in — prototype)

Instead of the built-in loop, ProjectXY can be a thin **voice/overlay client of Hermes Agent**
(NousResearch, installed at `%LOCALAPPDATA%\hermes`). Toggle "Use Hermes brain" in Settings / WS
`set_hermes` / `PROJECTXY_HERMES=1` (persisted `ui_prefs.hermes`). Off by default; local loop untouched.
- **Transport:** `core/brain/hermes_acp.py` (`HermesBrain`) drives a persistent `hermes acp` subprocess
  over ACP (newline-delimited JSON-RPC: `initialize` → `session/new` → `session/prompt`, streaming
  `agent_message_chunk`). Streams through the SAME `on_assistant_delta` → Kokoro/overlay path, so voice
  + effects still apply. Warmed at boot; barge-in sends `session/cancel`; `_active_brain()` selects it.
  Steady-state ~1.2–1.7s/turn (100% prompt-cache); the first turn after warm is slow — warm before talking.
  Each turn is ONE `session/prompt` capped at `HERMES_TURN_TIMEOUT` (600s) — a complex task (record+edit a
  video) is a single long turn, so don't set this low.
- **Our actions stay available:** `core/mcp_actuators.py` = an MCP stdio server exposing our Windows
  actuators (capture_screen / press_media_key / press_keys / type_text / click_element). `PROJECTXY_
  HERMES_ACTUATORS=1` → passed to Hermes at `session/new` (`config.HERMES_MCP_SERVERS`); launched with
  the repo on `sys.path` so cwd is irrelevant. Hermes calls them as `mcp_projectxy_*`.
- **Speculative Perception Cache** (`mcp_actuators.py`, experimental; `PROJECTXY_PERCH_CACHE=0` off):
  `capture_screen` first takes a ~26ms GDI-`StretchBlt` screen-signature; an unchanged screen → returns
  the cached perception instantly (**7–11× faster** repeat/verify captures) and restores the element-id
  map. **Never stale** (signature re-checked live). After an actuator fires, a background thread settle-
  waits then prefetches the next perception, so the model's verify-capture overlaps its thinking. Miss
  path is unchanged bar the signature. Tune `PERCH_EPS`/`PERCH_TTL`; see design §0 SPC entry.
- **OCR device is user-selectable** (the cache-*miss* lever): Settings → Screen OCR / `config.OCR_DEVICE`
  (`auto`/`gpu`/`cpu`, WS `set_ocr_device`, persisted). `core/perception/ocr.py` rebuilds the RapidOCR
  engine on change; GPU only engages when `onnxruntime` has a GPU provider (onnxruntime-gpu/directml) —
  `ocr.gpu_available()` reports the truth and the panel shows an install hint. Shared by both brains.
- **Approvals:** Hermes `session/request_permission` is routed to ProjectXY's visual+spoken confirm
  (§9) — safe actions auto-run, edits/dangerous commands prompt. `PROJECTXY_HERMES_AUTO_APPROVE=1` bypasses.
- **Self-heal (wedge/stuck-queue fix):** `session/cancel` does NOT reliably unwind a turn deep in tool
  calls — it stays `running` so every later prompt gets "Queued for the next turn (N)" forever. `run_turn`
  now **hard-resets** (respawns the ACP subprocess via `_hard_reset()`) on a prompt timeout/error or a
  wedge, then retries once on the fresh session; queued-acks are never spoken/shown. The `_reader` cleanup
  is guarded so a dying old reader can't null the new session id. No manual core restart needed anymore.
- **Config:** `HERMES_ACP_CMD` (default native venv `hermes.exe`), `HERMES_ACP_CWD` (default home),
  `HERMES_TURN_TIMEOUT` (per-turn cap, 600s).
- **Actuation ceiling:** simple desktop tasks work via our MCP (screenshot-describe, open-app; the budget
  model mixes them with Hermes's terminal/browser tools). **Complex GUI tasks don't** — record+edit a
  video (ShadowPlay/Recordly) has the model wandering in vision/click navigation without finishing. Prefer
  deterministic hotkeys (Game Bar `Win+Alt+R`) / a higher-tier model / a CLI edit for those.
- **Gotchas:** a running `hermes acp` / Desktop / gateway is a `hermes.exe` that **locks the venv exe →
  `hermes update` fails until it's stopped**. Only `hermes.cancel()` an **in-flight** turn (cancelling
  before a fresh prompt trips a Hermes NoneType bug; use `_hard_reset()` to recover a wedged session).
  It's a fast-moving 3rd-party product; updates restart its gateway. Prototype lives on the
  `hermes-prototype` git branch.

## Update discipline

Keep **`design.md` §0** current as the as-built record; log deferrals in `roadmap.md`; append new
lessons to `resume.md`. After doc/code changes, verify with a **code-truth-vs-docs grep pass** (dump
`get_schemas()` names + config values + skill files, then grep the `.md`s for stale claims). Keep this
CLAUDE.md short — it's the always-loaded distillation, not a changelog.
