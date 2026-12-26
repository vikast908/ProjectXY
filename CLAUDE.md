# CLAUDE.md — ProjectXY

Auto-loaded guidance for **any** AI session working in this repo. Read this, then **`design.md` §0**
(the as-built truth). If a local `resume.md` is present (gitignored), read it too — it has the full
lessons list and current state. These rules exist because we already hit each failure once.

**What this is:** "Jarvis", an always-on Windows 11 voice + screen overlay agent. A Python **core**
(`python -m core.main`, authenticated local WebSocket via `core/gateway.py`, published to
`data/core-endpoint.json`) + an Electron **overlay** (ambient orb + control panel connected through
one main-process socket `overlay/core-connection.js`). Default STT/TTS = OpenRouter Fish Audio
(cloud STT requires consent before mic open; local faster-whisper and separately installed Kokoro /
Windows SAPI remain selectable); browser control = Playwright/CDP. **Optional:** route turns to a
local **Hermes Agent** over ACP instead of the built-in loop (`hermes_mode`, opt-in — §Hermes).
Doc set: `prd.md` → `design.md` (§0 = as-built) → `plan.md` → `roadmap.md` → `improvement-plan.md`.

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
- **Supervisor** (`scripts/supervisor.ps1`): runs the authenticated probe `scripts/core_health.py`
  every 20s (reads `data/core-endpoint.json`; receives no user data); 2 failures → verifies PID/cmd
  and relaunches core + overlay; registered at logon by `install_autostart.ps1`. **`data/.maintenance`
  marker**: written by "Turn off" (`core._shutdown`) and `restart_and_update.ps1`, removed by
  `run.ps1` — while it exists the supervisor skips restarts. This is how intentional shutdowns don't
  get resurrected. If the supervisor keeps relaunching a broken core, create `data/.maintenance`
  manually to pause it, fix the issue, then `run.ps1` to re-arm.
- **Mic hot-swap recovery** (`core/audio/mic.py`): `config.MIC_RECOVER` / `MIC_RECOVER_INTERVAL_S`
  (default 2s). On headset unplug the listener reopens; on recover it speaks "Microphone is back."
  Trace kinds: `mic_lost` / `mic_recovered`.
- Overlay uses **1 authenticated WS client** in Electron main (`overlay/core-connection.js`), fanning
  out scoped IPC to orb + panel. Run isolated tests with `.venv312\Scripts\python.exe -m unittest
  discover -s tests` and `.venv312\Scripts\python.exe scripts/test_bridge.py` (never against `data/`).
  Changing the local STT model triggers a one-time ~150 MB download (pre-download or the first turn stalls).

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
**US** region). Hermes turns ARE traced too (a `brain-turn` span with input/output, tag `hermes`, so the
evaluators score them) — but Hermes's internal model loop/generations aren't captured (external process). Deps are additive
(OpenTelemetry only — no numpy/torch change); import is off-loop in `_warm_all` so it never gates the
WS bind, and `Brain.client` is lazy for the same reason. **When a reasoning-by-default model (deepseek
v4) makes a `max_tokens`-capped JSON call, disable reasoning** (`extra_body={"reasoning":{"enabled":
False}}`) — hidden reasoning can eat the whole cap and starve `content` to None (fixed in
`mind._chat_json`; it now logs `memory_error: empty content` instead of failing silently).
**LLM-as-judge evaluations** run in Langfuse (rules live there, not in the repo): Helpfulness / Answer
Relevance / custom **Voice Conciseness** / Toxicity, all scoped to the `brain-turn` root span (the final
answer — never internal generations), mapped `query`→input + `generation`→output. Gotchas: evaluators
score NEW traces only (no backfill), and a mode that produces no `brain-turn` spans gets zero scores —
which is why Hermes turns are wrapped in the same span.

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
  expired window silently eats the interruption. **Acoustic wake** (`WAKE_ACOUSTIC`, openwakeword
  `hey_jarvis`): a frame tap INSIDE the mic listener (`mic._make_wake` — never a second input stream)
  that only ACTS during TTS playback (the echo-gated transcript path can't hear then) — fires the
  barge path + a listen chime; trace `wake_acoustic`; threshold `WAKE_THRESHOLD` needs live tuning.
  The listener also streams a ~10Hz mic level (`MIC_LEVEL_STREAM`, WS `level`) driving the orb's
  voice-reactive intensity.
- **Spoken "stop" aborts a running task** (`config.VOICE_STOP`, default on): the mic stays OPEN during
  a turn's silent tool execution; `main._maybe_stop_from_audio` kills the turn on a stop word
  (`stop/cancel/abort/quit/halt` whole-token, or "stop it"/"never mind"/"that's enough"; trace kind
  `voice_stop`) and IGNORES all other mid-turn speech (never becomes a new turn). Before this, the
  narrator's "say stop" promise had no handler — a spoken stop was answered as a new turn after the
  fact. `PROJECTXY_VOICE_STOP=0` reverts to the gated-mic behavior.
- **Earcons / never speak raw errors:** `tts.chime(kind)` plays numpy-synthesized cues (listen / off /
  ack / error / ready) via `_audio_q.put_nowait` — use `put_nowait`, never blocking `put`, from
  event-loop code. Raw error strings are translated by `_friendly_error` before speaking; junk/empty
  answers are caught by `_deliver_answer`. `config.EARCONS` (`PROJECTXY_EARCONS`).
- **Voice input (STT) is accent-tuned + device-selectable** (`core/audio/stt.py`, `config.STT_*`):
  GPU (`STT_DEVICE=auto`) runs **`large-v3-turbo`** on the RTX via CTranslate2 (~0.6s/utterance; needs pip
  `nvidia-cublas-cu12`+`nvidia-cudnn-cu12`, whose DLLs `stt._add_cuda_dlls()` adds to PATH); CPU falls
  back to `distil-small.en` then `base.en`. **beam=5 + temperature fallback + an Indian-English
  `initial_prompt`** for accent robustness; learned mishear terms via `append_terms`. Settings → Speech
  recognition; persisted. Change the model per device with `STT_MODEL_GPU`/`STT_MODEL_CPU`.
  **Near-silence hallucination guards (both `config.dlog` the rejected text):** a repeat-loop reject
  (≥8 words, <0.4 unique ratio) AND `stt._echoes_prompt()` — Whisper on near-silence "transcribes" the
  `initial_prompt` back out, so any transcript sharing a **5-word shingle** with it is dropped (it had
  become a real LLM turn + junk memory lessons).
- **Endpointing/turn-taking (`core/audio/mic.py`):** neural **Silero VAD** (bundled with faster-whisper,
  onnxruntime, no new dep; `VAD_USE_SILERO`, energy fallback); base end-silence **800ms** (`VAD_SILENCE_MS`)
  so pauses don't cut you off; **semantic endpointing** holds+merges a turn that trails off on a
  continuation word (`stt.looks_incomplete`, `VAD_CONTINUE_MS`, in `main._turn_from_audio`); **echo-aware
  barge-in** (`BARGE_IN`) keeps the mic open while speaking and interrupts only on speech above the echo
  floor×`BARGE_ECHO_FACTOR` for `BARGE_MIN_MS` — **reference-informed** (`BARGE_ECHO_REF`, default on):
  `tts.playback_level()` gives the KNOWN speaker output, so the normal threshold applies in playback gaps
  (works without headphones) and the echo-scaled one only during loud playback. All flag-guarded → degrade
  to the prior energy-VAD path. Mic-side behaviour needs LIVE tuning (can't be validated headlessly).
- **STT = faster-whisper only; TTS = Kokoro only.** The briefly-shipped alternative speech engines
  + voice cloning were **removed 2026-07-06** — their isolated GPU workers hung and hogged the GPU
  (design.md §0). There is no engine selector, no engine/clone config keys, no worker venvs. STT is
  device-selectable (Settings → Speech recognition: GPU `large-v3-turbo` / CPU `distil-small.en`);
  TTS voice/accent/speed/effect stay configurable (below). Don't re-add subprocess GPU engines.
- **Orbs: never author shaders blind.** 14 designs in `overlay/renderer/orb.js`; `ui_prefs.orb_color`
  (`auto`|hue, WS `set_orb_color`) drives a user color (panel swatch + Reset). To add/fix an orb, RENDER
  it first with **`python scripts/render_orbs.py`** (parses the GLSL out of orb.js, moderngl → PNG
  contact sheets per state, then LOOK) — shipping shaders unseen produced junk once. Keep them seam-free
  (Cartesian noise or `sin(a*N)`, not raw `atan`). `uSat` (in the shared `hue2rgb`) desaturates every
  design — offline = grey. The orb is drag-repositionable; its position + the panel's bounds persist
  in Electron `userData/window-state.json` (validated against connected displays on restore).
- **Panel visuals: verify with the Playwright screenshot harness before shipping** (same rule as orbs). Stub `window.overlay` in preload, load `app.html` headlessly against the live core, screenshot every state (base/chat/settings/memory/confirm/heard/wide). A `hidden`-attribute vs CSS `display` conflict won't show up any other way.
- **Voice output is configurable** (all local, no deps/keys): `config.TTS_VOICE` (Kokoro voice; 1st
  char = accent/lang, `a`=US `b`=UK `h`=Hindi — `VOICE_CATALOG` has 22 voices incl. 4 Hindi
  (2026-07-07: lang `h` verified, speaks Devanagari AND accented English, no extra deps); non-default
  voices download once on first use), `TTS_SPEED` (Kokoro-native), `TTS_EFFECT` (`core/audio/effects.py` — numpy DSP:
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
  just window title. **The HARD lock arms only when a MUTATING browser tool runs in the CURRENT turn**
  (`tools._dispatch_browser`); the cross-turn `_last_turn_used_browser` case is now **steer-only** (the
  model is told to stay in `browser_*` if the task continues, else use the right desktop tool) — a
  cross-turn HARD lock once poisoned an unrelated file-delete turn (blocked its own `run_shell`,
  stuck-bail). Keystroke-leak protection is independent: `_DESKTOP_INPUT` stays blocked while a browser
  is foreground. Also: a blocked verify (`capture_screen`/`browser_read`) does NOT count as verification,
  and a blocked mutation owes no verify. **Gotcha:** `browser_*` drives a **separate automation Chrome**
  (`data/chrome-automation`), NOT necessarily the tab you're looking at — to play/pause a video already
  on screen use a **media key** (`press_keys 'playpause'`), not browser nav.
- **Permissions (destructive-action confirms):** `config.PERMISSION_MODE` (`PROJECTXY_PERMISSIONS`,
  `allow`|`ask`, **default `allow`**; persisted `ui_prefs.permissions`, WS `set_permissions`, in
  `emit_config` as `permissions`; Settings → System). `allow` = destructive actions (`run_shell` +
  `DESTRUCTIVE_MARKERS`) run without a prompt (trace `permission_auto_allow`); `ask` = per-action confirm
  (design §9). **Still guarding in `allow` mode:** the kill switch, spoken "stop" (`VOICE_STOP`), the
  `ask_user` tool, and the shadow-preview countdown. Hermes `session/request_permission` auto-approves
  when mode is `allow` OR `HERMES_AUTO_APPROVE`.
- **Power controls:** tray + panel offer "Run in background" (hide overlay, keep hotkeys) and
  "Turn off" (WS `shutdown` → core `os._exit`, then Electron quits).

## Don'ts (learned the hard way — full narrative in `resume.md`)

- Don't commit venvs (`.gitignore` uses `.venv*/`) or `data/` (holds the DB, trace, Chrome profile).
- Don't escalate reasoning effort blindly (~2 s/round) — it's adaptive (on tool failure / late rounds).
- Don't assume a config is faster/better without benching **on this machine**, and re-bench when the model
  changes (STT beam 5 == beam 1 was the old CPU `distil-small.en` bench; GPU `large-v3-turbo` runs beam 5 for accents).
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
- Don't search for a process by `CommandLine -match '<pattern>'` alone (Get-CimInstance) — your OWN
  query process contains the pattern and self-matches ("a new driver appeared" when none did, twice).
  Always ALSO filter by process `Name` (e.g. python).
- Don't trust an e2e harness verdict without checking units — a disk-free task answered 178 **GiB**
  but the verifier computed 191 decimal **GB** and did a raw ±5 match → 4 false "failures". Jarvis was
  right. Verify units before trusting a pass/fail.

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
- **Dreaming:** `_dream_loop` every `MEM_DREAM_MINUTES` (20) summarizes idle sessions + synthesizes an
  editable user **profile** (`mem_kv`) injected each turn; sessions also summarize on shutdown.
- **Daily maintenance + prune:** `mind.daily_maintenance` (once/24h at the end of a `dream()` tick,
  gated by `mem_kv['last_daily_maintenance']`) re-synthesizes the profile from CURRENT facts (deleted/
  superseded facts drop out of the always-injected profile) + `store.prune_memory(MEM_PRUNE_DAYS)` —
  deletes facts superseded >`MEM_PRUNE_DAYS` (default 30, `PROJECTXY_MEM_PRUNE_DAYS`, 0 disables) days
  ago and never-hit (`hits=0`) lessons older than that. Memory is NOT append-forever.
- **Reflector is guard-immune:** outcomes starting `[blocked` are labeled `BLOCKED-BY-SAFETY-GUARD`
  (not FAILED); the reflector may only learn "chose a tool outside the current context", NEVER a
  workaround that routes around the guard (no web/cloud file managers for local files). `[DENIED` (user
  said no) still counts as a lesson-worthy failure — that's a user signal, not a guard.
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
