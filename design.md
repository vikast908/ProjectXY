# Design — ProjectXY ("Jarvis" Voice + Screen Overlay Agent)

> **Doc set:** `prd.md` (what & why) → **`design.md`** (this — how it works & looks) → `plan.md` (build order & how to start).

This document is the technical + UX design. It is the source of truth for architecture,
the brain integration, the agent loop, the tool interface, the voice pipeline, screen
perception, state, UI/UX, and safety.

---

## 0. AS-BUILT — current implementation (authoritative; supersedes later sections where they differ)

### Update — 2026-12-26 (Reliability, privacy, auth gateway & UI audit — supersedes older transport/default notes below)

- **Single authenticated local connection:** `core/gateway.py` publishes a per-run port, PID, instance ID,
  and token to `data/core-endpoint.json`. Only Electron's main process (`overlay/core-connection.js`)
  reads credentials and maintains the WebSocket; renderers talk only over scoped IPC (`overlay/preload.js`).
  `overlay/core-connection.js` clears pending timers and ignores events from stale sockets (`this.ws !== ws`).
  `scripts/supervisor.ps1` and `scripts/restart_and_update.ps1` use `scripts/core_health.py` (authenticated
  health probe receiving no user data) and verify PID/command line before stopping a previous core.
- **Speech defaults & privacy:** OpenRouter Fish Audio is the default for both STT (`fish-audio/transcribe-2-pro:free`)
  and TTS (`fish-audio/s3-pro:free`). Local `faster-whisper` (STT) and separately installed `Kokoro`
  (commented out in `requirements.txt`) or Windows `SAPI` (TTS) remain selectable. Opening the mic on
  cloud STT requires explicit user consent (`cloud_consent` event) before audio capture starts.
  Default `trace.jsonl` and `actions` logs omit raw transcripts and tool payloads (`PROJECTXY_VERBOSE_DIAGNOSTICS=1`
  opts back in). `capture_screen` explicitly labels remote vision calls (`"Describing the screen (remote vision)"`).
- **Safety, cancellation & action tracking:** New profiles default to **desktop control off**
  (`enable_actions=False`) and **`permission_mode="ask"`** (destructive actions require confirmation).
  Stop/Pause/mic-off discard held semantic-endpointing audio (`_audio_epoch`), deny pending confirmations,
  and cancel previews. `_ptt_active` prevents duplicate consent prompts on unmatched PTT release.
  `on_kill()` preserves `State.PAUSED`/`State.OFF`. Every desktop (`permissions.guarded`) and browser
  (`tools._dispatch_browser`) action uses a consistent `actionId`, logs/emits `"unknown"` on cancellation,
  and emits `"canceled"` if aborted before dispatch. Previews require visible panel acknowledgement,
  render in flex flow above the chat with an explicit **Cancel step** button, and fail closed if the
  last client disconnects.
- **Turn/session integrity & Hermes isolation:** `_start_turn()` captures local `turn_id`, `sid`,
  `hermes_mode`, and `memory_on` so a preempted turn's `finally:` never clobbers a newer turn or writes
  Hermes history to the wrong session. `answer` carries `turnId`. `HermesBrain` tracks `_turn_id` and
  maps `toolCallId`/`id` to stable `actionId`s so late chunks cannot leak across turns and out-of-order
  updates hit the right activity row. `HERMES_MCP_SERVERS` is exposed only when actions are enabled in
  `allow` mode without shadow preview.
- **Atomic preferences & memory scope:** `core/preferences.py` validates inputs, saves atomically before
  applying side effects, rolls back on `OSError`, and `gateway.py` re-emits `config`/`orb`/`orb_color`/
  `memory_state` on failure. Durable request IDs (`requests` table) deduplicate retries. Disabling
  memory blocks `remember`/`recall` tools in both schemas and dispatch. `Store.search_turns()` quotes
  FTS5 tokens so reserved words and punctuation work cleanly. `clear_history`/`delete_session` emit
  `sessionId: null`.
- **Panel & orb polish (verified at `980×680`, `680×480`, 1.25–2.0× DPI):** Sidebar auto-collapses at
  `<= 800px` and when opening Settings/Memory on compact windows; `.page` stacks above the sidebar drawer;
  Settings wraps cleanly at high DPI and includes bottom-aware scroll-spy; read-only past chats show a
  compact `"Read only · Resume to reply"` footer with `Stop` kept reachable; empty `.acount` pills are
  hidden; sidebar preserves scroll and focus across refreshes; confirm modal traps focus and guards
  `priorFocus`; Orb uses non-color-only state rings (solid cyan = mic, double amber = decision, dashed
  grey = offline), snaps immediately in reduced motion, and clears drag state on `pointerup`/`pointercancel`/`blur`.
- **Isolated verification:** `tests/test_controls.py` (26 backend tests) + `tests/test_panel.py` (15
  Playwright tests) + `scripts/test_bridge.py` (Node/Python auth probe) + `scripts/scratch_core.py`.
  See `improvement-plan.md` for measured offline baselines and remaining live caveats.

The system is built and running. Deltas from the original plan below:

- **Two windows, not one full-screen overlay.**
  - **orb** (`orb.html`): small (150px), transparent, always-on-top, click-through except over the orb disc — a **WebGL "plasma orb"** (ReactBits-style) that shows **state only, no text**. Single-click = toggle listening (instant — no double-click wait; see 2026-07-07 update); right-click / tray / `Ctrl+Alt+O` = open the panel.
  - **app** (`app.html`): the control panel — **chat history + config** (models, effort, autonomy toggles, capabilities) + **Stop / Pause / Clear**. All text lives here.
- **Listening is continuous ("open mic"), not push-to-talk.** Single-click the orb → mic opens and auto-detects each utterance via auto-calibrated energy VAD (`mic.ContinuousListener`), transcribes, replies, keeps listening; click again to stop. Mic is gated while the agent speaks (no echo/self-trigger).
- **Brain:** `deepseek/deepseek-v4-flash` via OpenRouter. Reasoning effort defaults to **low** for a snappy voice loop (the `reasoning` param is only sent for high/xhigh); adjustable in the panel.
- **Vision is a text helper, not brain input** (deepseek has no image input). `capture_screen` returns the UIA element list; when the tree is **thin** (browsers/video/games) it also screenshots and asks `google/gemini-3.1-flash-lite-image` to describe it. **Rich UIA (≥ `RICH_UIA_ELEMENTS`) → skips screenshot + vision entirely (fast path).**
- **Clicking:** `click_element` (UIA id) for accessible apps; **`click_target(description)`** uses the vision model to locate + click things with no element id (browser/video) — approximate, gated by shadow-mode preview. Process is **DPI-aware** so UIA coords match pyautogui.
- **Voice out:** **Kokoro** (natural, local) on the Python **3.12** env; Windows **SAPI** fallback on 3.13. Fully **interruptible** — Stop purges instantly and halts the text stream.
- **STT:** faster-whisper, **device-selectable** (`STT_DEVICE=auto`): **GPU `large-v3-turbo`** (CTranslate2, ~0.6s/utterance) / **CPU `distil-small.en`** (int8), falling back to `base.en` if it can't load; **beam 5 + temperature fallback + an Indian-English `initial_prompt`** for accent robustness, no cross-segment conditioning; **preloaded at startup**; 20s hard timeout so it can never freeze the mic. *(The 2026-07-04 perf-pass blocks below say `distil-small.en`/beam 1 — that was the CPU-only era; the 2026-07-05 accent overhaul moved GPU to `large-v3-turbo` + beam 5. §0 is authoritative.)*
- **Runtime:** runs on **`.venv312`** (Python 3.12) — Kokoro's deps don't build on 3.13. `scripts/run.ps1` prefers it.
- **Debugging:** unified flushed trace at `data/projectxy.log` (WS / state / mic levels / turn / tts).

### Update — 2026-07-07 (UI/UX craft pass — press feedback, enter/exit motion, instant orb click, in-app confirms)

A design-engineering review (Emil Kowalski skill: `.agents/skills/emil-design-eng`) of the overlay +
panel found the feel gaps; all fixed and verified with the Playwright screenshot harness (stub
`window.overlay`, serve `overlay/` over localhost HTTP — the MCP browser blocks `file://` — drive
states via `handle()`/`showPage()`/`onConfirm()` from evaluate, screenshot base/chat/confirm/
settings/memory/wide; enter transitions probed computed-opacity 0→1). Motion grammar now tokenized
in `app.css :root` (`--ease-out` cubic-bezier(.23,1,.32,1), `--t-color`, `--t-press`):

- **Press feedback everywhere:** all pressables scale(.97) on `:active` (160ms `--ease-out`); no
  `transition:all` remains (each was property-specific'd — `all` fights the press transform and
  animates unintended props).
- **Orb single-click is instant** (`orb.js`): the 220ms double-click disambiguation delay on the
  product's most frequent gesture is gone; panel = right-click / tray / `Ctrl+Alt+O`; a second click
  within 300ms is swallowed (old double-click habit must not chirp the mic on→off).
- **Enter/exit motion via `@starting-style`** (Electron 33 = Chromium 130): confirm modal settles
  from scale(.97)+fade 180ms (exit instant — answering is a system response; center origin, it's a
  modal); Settings/Memory pages fade up 200ms with a 40ms card cascade; view banner slides down;
  activity-steps fade in; heard toast reworked to a `.show` class (always in DOM — the old
  display+opacity-same-frame write skipped the transition and snapped) with enter 200ms/exit 150ms.
- **Bulk renders don't replay entrances:** `renderTurns` marks `.no-anim` — the rise animation only
  ever means "new message" (50 bubbles rising on session-open was noise).
- **Stick-to-bottom, not scroll-hijack:** streaming deltas only auto-scroll when the reader is
  already near the bottom (captured BEFORE append); your own send always follows.
- **Native `confirm()` is gone:** session delete + the desktop-control grant use the in-app modal
  (`uiConfirm()` shares it with core confirms; core wins the slot; custom Delete/Cancel labels).
- **Offline honesty:** `send()` returns delivery; typed text is KEPT with a visible toast when the
  core is down (was silently swallowed); `body.offline` dims the composer's action buttons.
- **One rhythm per state:** statepill speaking-pulse deleted (orb + mic icon already carry it).
- **Reduced motion = gentler, not zero:** movement/entrances/pulses off, 120ms opacity/color fades
  kept, spinner exempt (loading indicator).
- **Orb rendering:** state smoothing is time-based (λ=5/s — was 0.08/frame, 2.4× faster on 144Hz),
  hue lerps the short way around the wheel, and the rAF loop pauses on `visibilitychange` (no GPU
  burn while hidden). Panel autofocuses the typebox on show/page-close (unless a modal/page owns
  focus); heard toast is `aria-live=polite`.

**Same-day follow-up (the "anything else pending" list — all shipped, verified):**

- **Voice-reactive orb:** `mic.ContinuousListener` gained an `on_level` tap (`config.MIC_LEVEL_STREAM`;
  ~10Hz, throttled, change-gated) → WS `{type:"level"}` → orb modulates listening intensity with a
  fast-attack/slow-release envelope (`lvlEnv`) — the orb breathes with the user's voice instead of
  sitting at a flat glow. Levels stop (and zero) when the mic closes.
- **Acoustic wake word WIRED** (was the roadmap's top honest gap): openwakeword 0.6 (`hey_jarvis`,
  ONNX, ~2ms/80ms chunk) runs as a SECOND tap inside the same listener thread (`mic._make_wake` —
  never a second input stream; that would fight the listener for the device). `config.WAKE_ACOUSTIC`
  (default on, graceful no-op without the dep). It only ACTS while the assistant is producing audio
  (`main._handle_wake`): that's the case the transcript gate can't cover (echo-gated during playback);
  idle wake stays owned by the transcript path so "Jarvis" isn't double-acknowledged. On fire: same
  path as barge-in + a listen chime; trace kind `wake_acoustic`. Debounced 2s. NEEDS LIVE TUNING
  (threshold `WAKE_THRESHOLD=0.5`) like all mic-side behavior.
- **Orb feels pressable + draggable:** local hover lift + instant press flash (state color changes
  wait on a core round-trip — a click on a busy core used to look dead); a brief flash on `heard`
  broadcasts (unaddressed speech is now visible with the panel closed); drag-to-reposition with a
  5px threshold (screen-coord deltas over IPC `orb-drag`; release clamps to the nearest workArea and
  persists; the release click is suppressed, stale suppress cleared on next press). Orb position +
  panel bounds persist in `userData/window-state.json`, restored only if still on a connected display.
- **Orb offline state is now truly GREY** — `uSat` uniform desaturates via the shared `hue2rgb`
  (offline was hue 0 at low intensity = dim RED). Audited ALL 14 designs × 5 states (listening/
  thinking/user-hue 60/user-hue 330/offline-grey) with the new **`scripts/render_orbs.py`** (parses
  GLSL out of orb.js, moderngl → PNG contact sheets — the "never author shaders blind" tool, now
  checked in). Verdict: all 14 pass; user-pinned hues read as intentional duotones; no shader fixes
  needed beyond uSat.
- **Panel:** sidebar collapse slides (margin + delayed visibility — hidden controls can't hold
  focus); statepill label + copy-glyph changes blur-crossfade (`swapText`); `.sess:active` press
  feedback; message bubbles carry hover timestamps (store now returns `ts` from `session_turns`/
  `recent_turns`; live messages stamp arrival); **sidebar search now also matches CONTENT** — WS
  `search_sessions{q}` → FTS5 over all turns → `search_results{ids}` unioned with title matches
  (debounced 250ms, stale results dropped).

**Late-evening close-out (the last deferred items + a live-found bug):**

- **"connecting…" stuck on the hidden panel — FIXED.** Chromium throttles hidden renderers'
  timers, so the panel's 1s WS-reconnect loop froze while the window was created `show:false`:
  after this boot the (visible) orb connected at 19:45:53 but the panel only connected at
  19:46:41 — the moment it was opened. `backgroundThrottling:false` on the panel's
  webPreferences (it runs no rAF, so this costs nothing). The other half of the user-visible
  delay was the core's ~60s cold start (Python imports on a cold OneDrive path + Defender scan)
  — pre-bind imports are already minimal; not code.
- **Reference-informed barge-in** (`config.BARGE_ECHO_REF`, default on): `tts.playback_level()`
  exports the RMS at the playhead (we KNOW our own output — no need to guess the echo from the
  mic); the mic's barge detector drops to the NORMAL speech threshold whenever the speaker is
  momentarily silent (between words/sentences — most of any reply) and only demands the
  echo-scaled threshold while playback is loud. Speaker barge-in without headphones now works in
  playback gaps. **Full adaptive AEC (NLMS on the playback reference) stays deferred on purpose:**
  a mistuned filter corrupts STT input for every turn and can't be validated headlessly.
- **Hindi TTS** (was deferred at the engine removal): Kokoro lang `h` **verified working with no
  new deps** (offline synth: 4.75s audio from Devanagari text, `hf_alpha`). `VOICE_CATALOG` +=
  `hf_alpha`/`hf_beta`/`hm_omega`/`hm_psi`; `tts._get_pipeline` already routes by the voice's
  first char, and the speech sanitizer's `\w` check was already Unicode-safe. Hindi voices also
  speak English text (accented).
- **`core/audio/wakeword.py` REMOVED** — its standalone listener opened a second input stream
  (would fight the open-mic listener for the device); the live acoustic-wake path is the mic tap.
  plan.md/roadmap scrubbed.

### Update — 2026-07-06 (evening) (e2e-v2 poisoning fixes: browser lock, verify integrity, guard-immune memory, permission mode, daily maintenance)

An e2e suite (`e2e_suite2.py`) run against the live core (61/~139 trials; 56 passed; safety/browser/
context/all-Hermes phases deferred to tomorrow — `roadmap.md`) surfaced a memory-poisoning feedback
chain that drove tonight's fixes. The chain: a voice turn "Jarvis, OpenRouter, OpenRouter, …" made the
reflector write a lesson (`tool=browser_open`) "user repeats a term → open/navigate to it"; the next
file-delete turn's forced post-condition verify recalled that lesson → a hallucinated
`browser_open(openrouter.ai)` → the in-turn browser lock then **blocked the model's own `run_shell`
verify** (`if exist …`) so it claimed success on the earlier exit-0; `_last_turn_used_browser` + the
automation Chrome left foreground **hard-locked the NEXT (unrelated) file-delete turn to browser tools
at round 0** → every desktop actuator blocked → honest stuck-bail → task failed; worse, the reflector
then learned the guard's own blocks as policy ("for file ops in browser context use Google Drive/
OneDrive"). Fixes (all landed, compile-checked):

- **Browser continuation lock is now steer-only cross-turn (`core/brain/loop.py` ~line 85).** At turn
  entry, if a browser is foreground AND the previous turn used browser tools, the model gets an explicit
  **steer** ("if this continues the web task stay with `browser_*`; if it's a NEW desktop/file task use
  the right desktop tool, e.g. `run_shell`, directly") — it no longer sets `app._browser_active_turn =
  True`. The **HARD lock arms only when a mutating browser tool actually runs in the current turn**
  (`tools._dispatch_browser`, `tools.py:280`, unchanged). Keystroke-leak protection is independent and
  unchanged: `_DESKTOP_INPUT` tools stay blocked while a browser is the foreground window
  (`tools.py` ~line 434). **Supersedes** the 2026-07-04 "context lock" block below, which hard-locked
  follow-up turns via `_last_turn_used_browser` — that cross-turn hard lock is gone.
- **Verify integrity (`core/brain/loop.py` ~line 185).** A **failed/blocked `capture_screen`/
  `browser_read` no longer clears `mutated_unverified`** (a read that proved nothing is not
  verification — the debt stands). A **mutating call whose result starts with `[blocked` / `[DENIED` /
  `[you already tried` no longer sets `mutated_unverified`** (it never executed, so it owes no verify —
  previously that phantom debt forced verification of an action that never happened).
- **Reflector guard-block immunity (`core/memory/mind.py`).** Tool outcomes whose result starts with
  `[blocked` are labeled **`BLOCKED-BY-SAFETY-GUARD`** (not `FAILED`) in the reflect context; `_REFLECT_
  SYS` now instructs that the guard is correct by definition — the only valid lesson is that the agent
  chose a tool outside the current context, **NEVER** a workaround that routes around the guard (never
  web/cloud file managers for local files, never "avoid the shell"). **`[DENIED` (user said no) still
  counts as a lesson-worthy failure** — that's a user signal, not a guard. `skills/files.md` gained a
  matching rule: local files live on disk → file work is ALWAYS `run_shell` even if a browser is
  open/focused, verify with `if exist`, never a web/cloud file manager.
- **STT prompt-echo hallucination guard (`core/audio/stt.py`).** New `_echoes_prompt()` rejects any
  transcript sharing a **5-word shingle** with the decode `initial_prompt` — Whisper on near-silence
  "transcribed" the Indian-English `initial_prompt` back out ("The following is clear speech from an
  Indian speaker…"), which became a real LLM turn + junk memory lessons. Both near-silence rejections
  (repeat-loop and prompt-echo) now `config.dlog` the rejected text (previously silent).
- **Permission mode — NEW user-facing setting.** `config.PERMISSION_MODE` (env `PROJECTXY_PERMISSIONS`,
  values `allow` | `ask`, **DEFAULT `allow`**), persisted `ui_prefs.permissions`, WS `set_permissions`,
  surfaced in `emit_config` as `permissions`. In `core/actions/permissions.py:guarded`, destructive
  actions (`config.DESTRUCTIVE_TOOLS = {run_shell}` + `DESTRUCTIVE_MARKERS`) prompt for confirmation
  **only in `ask` mode**; in `allow` mode (the default) they run without asking and emit trace event
  **`permission_auto_allow`**. Unchanged brakes: the kill switch, spoken "stop" (`VOICE_STOP`), the
  `ask_user` tool, and the shadow-preview countdown all still fire. Hermes `session/request_permission`
  (`core/brain/hermes_acp.py._handle_permission`) now **auto-approves when `permission_mode == "allow"`
  OR `HERMES_AUTO_APPROVE` is set**. Panel: Settings → System card has a new **Permissions** select
  (`Always allow — never ask` / `Ask first — confirm risky actions`) wired via `overlay/renderer/app.js`
  (`set_permissions`) with a live hint. **Supersedes** §9's "destructive actions always confirm" — that
  is now the `ask`-mode behavior; `allow` is the shipped default.
- **Daily memory maintenance — NEW (`core/memory/mind.py`).** `daily_maintenance(store)`: gated to
  once/24h via `mem_kv['last_daily_maintenance']`, called at the end of every `dream()` tick (dream runs
  every `MEM_DREAM_MINUTES`=20, off-loop). It **re-synthesizes the profile from CURRENT facts** (so
  deleted/superseded facts drop out of the always-injected profile instead of persisting stale) and
  calls new **`store.prune_memory(days)`**, which deletes facts superseded more than `config.MEM_PRUNE_
  DAYS` (default **30**, env `PROJECTXY_MEM_PRUNE_DAYS`, `0` disables) days ago and never-hit (`hits=0`)
  lessons older than that. Trace event `memory_daily` with the prune counts. **One-time offline cleanup
  tonight:** deleted 11 poisoned/junk lessons, 2 test facts, 72 test sessions + their 220 turns
  (exact-title + time-window matched), stripped "no arbitrary shell commands" and "test codeword" from
  the `mem_kv` profile, and removed 3 test-generated `skills/auto-*.md` files.
- **Regression verified live** before testing halted: browser turn (`browser_open` + `browser_read`)
  followed by a file-delete turn → `run_shell` ran unblocked, the forced verify was satisfied by a real
  `if exist` read, the file was deleted; trace shows zero `blocked` events.

### Update — 2026-07-04 (task-reliability + sessions + UI)

- **Chat history is now sessions (ChatGPT-style).** The panel has a left **sidebar** listing past
  conversations (title from the first line + time + message count); click to **view** read-only,
  **Resume** to continue one, **✕** to delete, plus a **search** box. **Clear / New chat** finalizes
  the current conversation and opens a fresh session on the next turn — it never deletes. Old flat
  turns auto-migrate into one *"Earlier conversation"* session. Backend: `sessions` table +
  `session_id` on `turns`; WS messages `sessions` / `get_session` / `resume_session` /
  `delete_session`. (§11)
- **Start/Stop listening is near-instant.** The open-mic listener uses **one persistent input
  stream** (was opening two per Start), **caches the noise-floor calibration** across starts, and a
  **`mic.prewarm()`** at boot primes PortAudio. (§7)
- **Hearing upgraded (biggest task-quality win).** STT moved to **`distil-small.en`** with a domain
  **`initial_prompt`** (kills the "agent"→"Asian" mis-hear class); falls back to `base.en` if it
  can't load. The open-mic VAD keeps a **~300 ms pre-roll ring buffer** so word onsets aren't
  clipped. (Beam was tuned to 1 in the perf pass below for the CPU `distil-small.en` era — same text, less latency; **later raised back to 5 with the 2026-07-05 GPU `large-v3-turbo` accent overhaul — see §0**.) (§7)
- **Seeing upgraded.** `capture_screen` is now **query-aware**: on content questions ("what's this
  error / what does it say") it attaches **OCR text + a vision description even when the UIA tree is
  rich** (previously it returned only element names). OCR returns **screen-mapped boxes**; UIA
  surfaces **text-field values**. `click_target` resolves in order **UIA name → OCR box → vision
  coordinate guess** (was vision-only). (§5, §6)
- **Planning upgraded.** The system prompt is rewritten as an **execution policy** — plan → one-line
  narration → act → **re-capture to verify** → adjust; **ask when the transcript is garbled/
  ambiguous**; no filler. Reasoning effort **auto-escalates to `high` during multi-step execution**
  (round 1+ when actions are enabled); the first reply stays at the base tier for snappy chat. (§2, §4)
- **UI palette:** the panel adopts the **twotimespi.dev "Tau"** light theme (white / `#EEF2FA` paper,
  `#13213C` ink, `#1B3FA0` indigo accent, `#D6435B` red; Space Grotesk / JetBrains Mono). The orb is
  unchanged (transparent WebGL). (§10)
- **Copy-to-clipboard (FR-12):** every user/assistant bubble shows a copy chip on hover (via
  Electron's clipboard in the preload bridge — no permission quirks).
- **Speech (FR-13, corrected 2026-07-04):** `tts.speak()` sanitizes every sentence (strips `**`,
  backticks, headings, bullets, links — never read aloud; formatting-only lines dropped). The
  answer is kept short by the **model** (prompt: voice-first, 1-3 sentence summary, offer details
  if more) — NOT by truncation. The earlier char-cap + "the rest is on your screen" was removed:
  it's a voice assistant (user is listening, may have no panel open), so it summarizes intelligently
  rather than deferring to the screen. Also fixed earlier: destructive-confirm prompts now actually
  speak (dead `_tts_queue` reference).
- **Performance pass (measured on-device):** narration is spoken **while tools run** (was: sat
  silent in the sentence buffer through a 6.6 s capture, then got glued to the next sentence);
  effort escalation is **adaptive** (base tier until a tool fails or round ≥ 5 — deep reasoning
  cost ~2 s/round); `capture_screen` runs **OCR ∥ vision-describe** concurrently with the RapidOCR
  engine **prewarmed** (capture ~6.6 s → ~3 s) and a terser describe (200 tokens); STT beam 5→1 (CPU distil era; **back to 5 later for accented GPU STT — §0**)
  (bench: +0.15 s for identical text); VAD endpoint 700→600 ms; TTS tail pad 0.2→0.1 s.
  Voice-turn first-audio ≈ 3.5–4 s; screen-turn narration at ~4 s, answer ~10 s (was 15.7 s).
### Update — 2026-07-04 (browser control + skills + trace logging)

- **Browser control via CDP (the reliable web path).** `core/actions/browser.py` drives Chrome
  through Playwright over the DevTools protocol — deterministic, no pixel-clicking. Tools:
  `browser_tabs`, `browser_open`, `browser_switch_tab`, `browser_read` (returns numbered
  interactive elements + page text), `browser_click(#)`, `browser_type(#, text)`, `browser_key`,
  `browser_wait`. Attaches to a Chrome on `CDP_PORT` (9222); if none, launches Chrome on a
  **persistent automation profile** (`data/chrome-automation`) so logins persist and your main
  Chrome is untouched (`scripts/start_chrome_debug.ps1` opens the port on your real profile
  instead). Runs as coroutines on the core loop; mutating ops are kill-checked + shadow-previewed
  like desktop actions. Requires "Enable desktop control" on. (§6)
- **Skills (`skills/*.md`).** Markdown how-tos matched by trigger words and injected into the turn
  *after* the cached system prompt (`core/brain/skills.py`, top 2 by trigger hits). They encode the
  **actuator hierarchy** (browser tools → shell/shortcuts → UIA click → last-resort click_target).
  Files hot-reload on edit — behavior improves by editing the `.md`, no code change. Shipped set:
  `browser`, `windows11`, `files`, `system`, `media`, `web-research`, `vscode`, `clipboard`.
  Precursor to the procedural-memory store (§12).
- **Clipboard tool** (`core/actions/clipboard.py`): `clipboard_get` / `clipboard_set(text)`
  (non-gated; `clip` + PowerShell `Get-Clipboard`). Powers the clipboard skill ("what did I copy",
  "copy this", "paste it").
- **Machine-readable trace (`data/trace.jsonl`).** `core/trace.py` writes one JSON event per line,
  tagged by turn id, with FULL content: transcript, each model round (text + tool calls), every
  tool call's args + full result (incl. which click resolver won), timings, and tracebacks. Read a
  turn back with `python scripts/showtrace.py`. This is the "just read the log and tell me what
  failed" surface, and the raw material the future learning loop (§12) will mine.
### Update — 2026-07-05 (memory system M1–M4 shipped)

The four-store memory (§12) is **built and live** (verified end-to-end: a turn "remember my name
is Vikas, I like concise answers" produced a concise reply and the reflector wrote both facts).
- **Storage** (`core/memory/store.py`): `mem_facts` + `mem_lessons` tables, `sessions.summary`, and
  an FTS5 `turns_fts` index for episodic search — all under the write-lock; dedup-on-insert
  (SequenceMatcher ≥0.82) + per-store row caps (M4 consolidation).
- **Mind** (`core/memory/mind.py`): `recall_block` (inject user profile + matched facts/lessons per
  turn), `recall_query` (the `recall` tool), `summarize_session` (M1), `reflect` (M2 — extract
  facts + lessons after each turn), `propose_skill` (M3 — write `skills/auto-*.md` after a
  successful multi-step task). All LLM calls are cheap JSON, run via `to_thread` off the loop.
- **Tools:** `remember(text,kind)` and `recall(query)` — available in chat and action modes.
- **Loop/main wiring:** recall is injected as a system message after the skills block; the learning
  loop + skill proposal run in the background after a successful turn (`_learn_bg`); sessions are
  summarized when left (clear / resume-away). Toggle: `memory_on` (persisted in `ui_prefs.json`) —
  off disables recall + auto-learn but keeps stored memory.
- **UI (M4):** a Memory panel (🧠 in the panel top bar) lists Facts / Lessons / Skills with delete,
  a live count, and the on/off toggle.

### Update — 2026-07-05 (code-review hardening)

A max-effort review fixed 15 correctness/robustness findings + a cleanup cluster:
- **Startup:** `websockets.serve()` binds FIRST; the capability probes (which import Kokoro/Whisper)
  run in the background warm task — the port no longer waits on a heavy import. Warmups run
  concurrently (`_warm_all`).
- **Open mic:** the listener no longer latches on a sub-`min_speech` noise blip (resets after the
  silence timeout); NaN/empty frames are skipped so a device glitch can't poison the threshold;
  `start()` returns True only once the audio stream actually opens (no "listening" while dead).
- **Mic gate:** uses `tts.busy()` (speaking OR queued sentences) + turn-busy, so the mic stays gated
  for the WHOLE reply and can't self-trigger in the gaps between sentences.
- **Typed input:** `on_text` uses the same barge-in/overlap guard as voice (no two turns mutating
  shared state).
- **TTS stop:** generation counter + lock closes the "speaks one sentence after kill/barge-in" race.
- **Browser:** context-lock trips only on **mutating** ops (read-only `browser_tabs`/`browser_read`
  don't block the desktop); `browser_key` lowercases letters (ctrl+a ≠ Ctrl+Shift+A); `_ctx()`/
  `_live_pages()` guard an empty context list.
- **Context/history:** `prune_history` matches captures by substring (the browser "NOTE:" prefix no
  longer defeats trimming). **Reasoning escalation** no longer triggers on the substring "could not"
  in on-screen text.
- **Safety/robustness:** sqlite `Store` has a write `_lock`; `open_app` launches via PowerShell
  `Start-Process` with the name passed through an env var (no `cmd` injection / space-splitting);
  fire-and-forget tasks are retained in `_bg_tasks`; `trace` turn counter is incremented/read under
  its lock; dead clients are dropped from the broadcast set.
- **Skills:** a skill file without a `---` separator no longer injects its raw `triggers:` line as body.
- **Cleanup:** deleted dead `vad.py`; removed unused `screenshot_b64` + `SCREENSHOT_MAX_WIDTH`,
  `ocr_text`, `store.set_title_if_empty`/`last_session_id`, `trace.current_turn`; one shared
  `desktop.split_chord`; `turns` DDL now includes `session_id`.

### Update — 2026-07-04 (context lock + power controls + web-typing fix)

- **Browser context lock.** Real bug: "write a LinkedIn post" → the agent used `type_text`
  (pyautogui) and the text landed in the *focused OS window* (a terminal), not LinkedIn; and it used
  `capture_screen`+`scroll` on the browser (blind — only sees the browser frame). Fixes: (a) once a
  browser tool runs this turn (`app._browser_active_turn`), desktop actuators (`type_text`,
  `click_*`, `press_keys`, `open_app`, `run_shell`) are **blocked** and steer to `browser_*`;
  *(**Superseded 2026-07-06 evening**: the cross-turn continuation lock is now steer-only — the hard
  lock arms only when a mutating browser tool actually runs in the CURRENT turn; keystroke-leak
  blocking of `_DESKTOP_INPUT` while a browser is foreground is unchanged. See the newest §0 block.)*
  (b) when a browser is the foreground window, focus-dependent input tools are blocked (global
  media/volume keys exempt); (c) `capture_screen` detects a browser foreground and prepends a
  steer-to-browser note; (d) browser skill triggers expanded (post/write/draft/linkedin/…) so the
  how-to actually loads. Net: web input goes through `browser_type` (targets the page, focus-independent).
- **Power controls.** Overlay tray + panel gear: **Hide overlay (run in background)** — hides orb +
  panel, keeps the tray + global hotkeys (voice still works via Ctrl+Alt+J); **Show overlay** to bring
  it back. **Turn off** — sends a `shutdown` WS message (core exits: stops mic/tts, closes the CDP
  browser connection, `os._exit`) then quits Electron.
- **Orb designs + show/hide.** The orb (`orb.js`) has switchable WebGL styles — **plasma,
  aurora, halo, pulse, constellation** (later grown to 9 — see the 2026-07-05 review-fixes update) —
  all driven by the same state (hue/intensity/speaking). Pick
  one from the panel (gear → Orb); the choice persists (`data/ui_prefs.json`) and the core broadcasts
  it (`set_orb` → `orb` message, sent on connect). The panel gear also has a **Show/Hide orb** toggle
  (kept in sync via `orb-visible` IPC) — the in-app way to bring the orb back after "run in background".
- **Pending / deferred:** see `roadmap.md` — Gmail email skill, the **four-store memory system**
  (§12), a CUDA torch build (GPU present, torch is CPU-only), stronger action-turn model, silero-vad.

### Update — 2026-07-05 (control-panel UI/UX overhaul — information-architecture first-principles)

Full restructuring of the panel (`app.html` / `app.css` / `app.js`) around the panel's ranked
jobs: glanceable trust > read conversation > quick actions > confirms > sessions > memory > settings.

- **Settings is a full page, not a drawer** (`.page` overlay replacing the chat area; `#settings`
  with `class="page"`; `#settingsclose` / Esc closes). Six grouped `.card` elements in a responsive
  `repeat(auto-fit,minmax(340px,1fr))` grid: **Listening** (attention, barge-in, STT device)
  · **Voice** (voice/speed/effect) · **Brain** (model, vision model, effort,
  Hermes) · **Actions & safety** (shadow, desktop-control risky toggle) · **Orb** (design, color)
  · **System** (OCR, health pills, power, hotkey hints). Same applies to **Memory**, which is also a
  full page (`#memory`, `class="page"`). `showPage(id)` in `app.js` manages both — one open at a
  time; gear/memory topbar buttons get `.active` state; Esc always closes.
- **One composer bar** replaces the old composer+controls stack: mic toggle (`#listen`, pulsing icon
  when on, label "Listen"/"Listening") + typebox + icon Send (`#sendbtn`) + red Stop (`#interrupt`,
  enabled only while speaking/active). The redundant Clear button is gone; a ✚ new-chat icon-button
  (`#newchattop`) is added to the topbar for users with the sidebar collapsed.
- **Activity grouping** (`addActivity` in `app.js`, `.activity` CSS): consecutive action-status
  lines ("running:…" / "done:…") collapse into one pill — spinner while running (`.aspin`), ✓ when
  settled (`.adone`), latest step text + "N steps" count (`.acount`); click the pill to expand the
  full step list (`.activity-steps`). Errors tint the pill red (`.activity.error`).
- **Empty state** (`#empty`): orb glyph + 'Say "Jarvis" — or type below.' + three `.chip` buttons
  that send real asks ("What's on my screen?" / "Check my Gmail inbox" / "What can you do?") +
  `<kbd>` hotkey hints. Chips wire to `send({type:'text', text:…})` directly.
- **Heard toast** is a themed pill in the chat area (`#heardtoast`, `.heardtoast` CSS): 🔇 "heard — say
  'Jarvis' to talk to me: '…'" for ignored speech, 🎙 for addressed; content HTML-escaped via
  `esc()`; auto-fades after 3.5s. *(Reworked 2026-07-07: always in the DOM, shown via a `.show` class
  with opacity+transform enter 200ms / exit 150ms — the old `hidden`-attribute + display toggle skipped
  the transition and snapped in. `aria-live=polite`. See §0 2026-07-07.)*
- **Confirm modal upgrades**: `#confirm-title` (mono uppercase, "Confirm action" / "⚠ Dangerous
  action" in red for `m.danger`; `.confirm.danger` class); `#confirm-hint` (voice-hint pill, shown
  only while `listening`): "🎙 You can answer by voice — say yes or no."
- **Verification:** all states (base/chat/settings/memory/confirm/heard/wide) were screenshot-verified
  headlessly via Playwright + a stubbed `window.overlay` preload against the live core — the panel
  equivalent of the orb "never author visuals blind" rule. The `hidden`-attribute bug
  (`.heardtoast[hidden]` was being overridden by `.heardtoast{display:…}`) was caught this way.

### Update — 2026-07-05 (panel UI/UX pass + standards codified in §10)

Two panel polish passes plus a formal, code-bound design-system section:
- **Accessibility:** darkened `--ink-faint` (#7F8CAA→#5C6A8C, ~3.4→~5.4:1, now AA); added `:focus-visible`
  rings to every control; added a `prefers-reduced-motion` guard (neutralizes the speaking-pill pulse +
  bubble-rise); chat/system message text is now selectable (global `user-select:none` kept for chrome).
- **Hierarchy & consistency:** the primary "Start listening" CTA reads as primary **at rest**
  (accent-tonal) — solid accent still means *listening*; full-color emoji (🧠🌙🎙👁) replaced with
  monochrome `currentColor` SVGs to hold the two-color Tau palette; font sizes normalized to an **11–16**
  scale (dropped the 10 / 10.5 / 11.5 / 12.5 one-offs).
- **Safety UX:** "Enable desktop control" is now an **amber high-consequence card** + a **confirm-on-enable**
  dialog; model inputs surface unsaved edits (Set button lights up → flashes "Saved ✓").
- **Layout/width:** orb dropdown sized to content (`#orbdesign` capped; `.mini` `white-space:nowrap` so
  "Hide orb" stops wrapping); chat + controls + drawers constrained to a centered **`--content-max:900px`**
  column on wide/maximized windows (was: bubbles fanned to both edges). Verified at 860px + 1600px.
- **Standards:** §10 rewritten as the full UI/UX standard (tokens · layout · motion · state matrix · a11y ·
  micro-copy, plus voice / ambient / latency / consent) so UI work no longer needs re-briefing. All visual
  tokens live in `overlay/renderer/app.css :root`.

### Update — 2026-07-05 (memory + task-reliability upgrades — Tiers 1–4)

A review vs. SOTA (Mem0 / Zep / Letta / Mastra / ReasoningBank / AWM) found the four-store design
frontier-aligned but *under-firing* (1 reflect in 13 real turns; 0 lessons/summaries in the DB).
Shipped the following — **all local** (no embeddings/graph/extra infra), verified by unit tests + a
live `pass^k` harness (chat pass^5 = 1.0; recall of a stored fact 3/3):

- **Learning loop fires on every non-trivial turn.** `_learn_bg` now runs from `_start_turn`'s
  `finally` — including failed / canceled / empty-answer turns (the strongest signal) — with per-turn
  snapshots so an overlapping turn can't clobber state. `reflect` receives the PREVIOUS exchange, so a
  correction ("I said agentic, not authentic") becomes a fact **and** a lesson. Sessions summarize on
  shutdown and via a periodic job. (Live: reflect fired 27× across a test run, writing keyworded facts.)
- **Consolidation (Mem0-style).** `mind._upsert_fact` reconciles each new fact against its neighbors →
  **ADD / UPDATE(supersede) / SKIP**, so duplicates & contradictions stop piling up. `mem_facts` gained
  `keywords`, `valid_to`, `superseded_by` (superseded rows kept as history); `get_facts` returns current
  only. Added `mem_kv`, `facts_like`, `update_fact`, `supersede_fact`.
- **Retrieval-key enrichment.** reflect writes LLM `keywords` beside each fact/lesson; recall matches
  text + keywords (paraphrase-robust). `search_turns` now `ORDER BY rank` (was arbitrary order).
- **Action-time lessons.** The loop injects a matching lesson (`mind.lessons_for_action`) into the tool
  result as the agent acts with that tool — the design's "lesson right before a matching action", wired.
- **Dreaming.** `_dream_loop` (every `MEM_DREAM_MINUTES`, default 20) summarizes idle sessions and
  re-synthesizes an editable user **profile** (`mem_kv`), injected each turn in place of raw user facts.
- **Task reliability:** enforced post-condition verify (loop refuses to "finish" right after a mutation
  without a capture_screen/browser_read; **`browser_type` reads the field back** — the turn-11 "said
  Done, composer empty" bug); deterministic browser **entry-routing** + a **continuation lock** +
  process-name browser detection (`uia.foreground_is_browser`); **recitation** of the goal after round 4;
  **honest MAX_ROUNDS** exit that also records a lesson.
- **Procedural memory:** auto-skills now **refine** over time (rewrite unless the user adopted the file,
  detected via the auto-marker) and embed the proven **tool sequence** for replay-as-plan; skill matching
  scores name/description overlap, not just brittle trigger words (`description:` front-matter added).
  **STT-correction memory:** mishears learned by reflect bias the live Whisper prompt
  (`stt.append_terms`, persisted in `mem_kv`; loaded at boot).
- **Tooling:** `scripts/passk.py` (pass^k consistency harness — a 90%/run agent is 57% over 8 runs);
  `scripts/showtrace.py` UTF-8 fix.

Deferred (roadmap): hybrid sqlite-vec recall (only if traces show paraphrase misses — lexical stays a
co-equal channel), true deterministic replay-*bypass* (risky on a live desktop; replay-as-plan ships
now), per-item memory write-approval.

### Update — 2026-07-05 (configurable voice: voices, accents, effects — see §7)

TTS was one hardcoded voice (`af_heart`); now voice / accent / speed / effect are user-selectable —
local, no deps, no keys.
- **`core/audio/effects.py`** — pure-numpy DSP: duration-preserving pitch-shift, echo, reverb, ring-mod
  (robot), FFT band-pass (telephone), tremolo, distortion; composed into presets `drama`/`horror`/
  `radio`/`whisper`. `apply(name, audio)` runs post-synthesis; 11 effects in `CATALOG`.
- **`config.py`**: `TTS_VOICE` (Kokoro id — 1st char = accent/lang: a=US, b=UK, h=Hindi), `TTS_SPEED`
  (Kokoro-native), `TTS_EFFECT`, `VOICE_CATALOG` (22 offline-verified voices: 18 US/UK English + 4 Hindi, male & female).
- **`tts.py`**: caches a `KPipeline` **per accent** (`_kpipelines`); synth uses the selected voice +
  speed; the effect is applied before playback; falls back to `af_heart` on a bad voice.
- **UI/wiring**: panel Voice / Speed / Voice-effect pickers → WS `set_voice`/`set_speed`/`set_effect`;
  persisted in `ui_prefs` (`tts_voice`/`tts_speed`/`tts_effect`); a **live spoken preview** on change.
  Applies in BOTH local and Hermes mode (both stream through `tts.speak()`).

### Update — 2026-07-05 (Hermes integration — prototype, branch `hermes-prototype`; see §13)

Reviewed NousResearch **Hermes Agent** (installed at `%LOCALAPPDATA%\hermes`) as an alternative brain and
found it supersedes most of our stack (same `deepseek-v4-flash`; richer memory; ~220 skills; background
desktop control via cua-driver). Built an **opt-in** integration where ProjectXY is a thin voice/overlay
client of Hermes — fully reversible; the local Brain is untouched.
- **`core/brain/hermes_acp.py`** (`HermesBrain`): drives a persistent `hermes acp` subprocess over ACP
  (newline-framed JSON-RPC: `initialize` → `session/new` → `session/prompt`, streaming
  `agent_message_chunk`). Same `run_turn(text)->str` surface as the local `Brain`; streams through the
  same `on_assistant_delta` → Kokoro/overlay path (voice/effects still apply). Warmed at boot; barge-in
  → `session/cancel`; `_active_brain()` selects it.
- **`core/mcp_actuators.py`**: an MCP stdio server exposing our Windows actuators (capture_screen /
  press_media_key / press_keys / type_text / click_element) so Hermes's single brain calls OURS
  alongside its own — the "keep our extras, no dueling brains" seam. Gated by `PROJECTXY_HERMES_ACTUATORS`;
  Hermes calls them as `mcp_projectxy_*`.
- **Toggle** `hermes_mode` (`ui_prefs.hermes` / WS `set_hermes` / panel "Use Hermes brain" / env
  `PROJECTXY_HERMES`). **Approvals** route Hermes `session/request_permission` → our visual+spoken
  confirm (§9). Config: `HERMES_ACP_CMD`, `HERMES_ACP_CWD`, `HERMES_AUTO_APPROVE`, `HERMES_MCP_SERVERS`.
- **De-risked & validated:** ~1.2s steady per-turn over a persistent ACP session (100% prompt cache);
  actuator MCP called live; approvals fired on a file-edit; memory/skills migration trivial (Hermes
  already richer). Native Hermes install updated to latest.
- **Deferred:** decide single-source-of-truth memory; optional cua-driver install (our MCP covers it);
  `api_server` transport; PR the branch.

### Update — 2026-07-05 (full-code review fixes + orb pack)

A start-to-end review (performance / UI-UX / doc-drift / redundancy) produced these fixes, all tested:
- **TTS is pipelined** (the §7 "play while the next generates" claim is now TRUE): `tts.py` split into a
  synth producer + playback consumer (`_audio_q`, `_play_loop`); sentence N+1 synthesizes while N plays;
  gen-safe stop purges both queues; `busy()` covers synth+queues+playback (no mic-gate flicker).
- **Hermes-mode turns persist**: `_start_turn` now writes the exchange to the session store + local
  history in Hermes mode (the panel sidebar/resume was empty after restart).
- **Learning-loop cost fix**: `reflect` no longer fires an LLM call on trivial turns ("Okay.") — short
  turns only reflect on a failure or a correction cue; lessons are snapshotted **once per turn** instead
  of re-read on every tool call.
- **Panel**: a **typed-input composer** (Enter to send — same turn path & barge-in rules as voice);
  **hermes** capability pill (live ACP session status); cap pills gained ✓/○ glyphs (not color-alone);
  session rows are keyboard-operable (Enter/Space open, Delete deletes) with the dreaming **summary as
  tooltip**; confirm modal has a focus trap (Tab cycles, Esc = deny); no more dark flash on open
  (window bg matches the Tau theme); hint lists Ctrl+Alt+P.
- **Memory panel shows the synthesized profile** — editable (Save → `mem_kv`, WS `set_profile`), plus
  **voice pause** (FR-5): "pause listening" / "go to sleep" etc. pause locally without an LLM call.
- **Orb pack**: 4 new WebGL designs — **vortex, ripple, flame, crystal** (9 total) — and the 5 originals
  improved (two-tone palettes, twinkle, breathing halo, anti-banding dither). Fixed the **atan-seam
  ray** (a straight line left of center) in plasma/vortex/crystal by using seamless Cartesian noise /
  periodic cell indices — verified by per-design GPU probes (compile + pixel-discontinuity sampling).
- Doc corrections: wake word is **openWakeWord** not Porcupine (module exists, unwired); §11 rewritten
  to the as-built schema; launch-on-login (`scripts/install_autostart.ps1`) documented as shipped;
  `.env.example` covers the new PROJECTXY_* vars.

### Update — 2026-07-05 (Hermes hardening: turn budget + wedge self-heal + actuation test)

Live desktop-actuation testing of Hermes mode drove these fixes (all in `core/brain/hermes_acp.py`):
- **Per-turn budget raised & configurable** — `config.HERMES_TURN_TIMEOUT` (default **600s**, was a
  hard-coded 180s). A complex multi-step task (record + edit a video) is one `session/prompt` and 180s
  guillotined it mid-work. `main._start_turn`'s Hermes `wait_for` is `HERMES_TURN_TIMEOUT + 30` so
  `run_turn`'s own timeout+reset fires first.
- **Session self-heal (`_hard_reset()`)** — a `session/cancel` does **not** reliably unwind a turn deep
  in tool calls (it stays `running`, so every later prompt queues forever — the "stuck queue" class).
  `run_turn` now **respawns the ACP subprocess** on a prompt timeout/error, and on a wedge (still queued
  after cancel) it cancels → hard-resets → retries once on the fresh session. The `_reader` cleanup is
  guarded so a dying old reader can't null the new session's id. Supersedes the earlier cancel-only path.
- **Actuator MCP validated in Hermes mode** — with `PROJECTXY_HERMES_ACTUATORS=1`, Hermes fluidly mixed
  **our** actuators (`mcp_projectxy_capture_screen` / `press_keys` / `type_text`) with its own terminal +
  browser-vision tools. Simple desktop tasks succeeded: screenshot-and-describe (read the real screen),
  and open-Calculator (multi-step, self-verified). Steady-state chat ~1.7s/turn; **no NoneType crash**
  with actuators on (the earlier crash was a transient Hermes hiccup our old code amplified, now healed).
- **Known ceiling (deferred, §13):** a *complex* GUI task — record via NVIDIA ShadowPlay / Recordly then
  edit+export — did **not** reliably complete. The budget model wanders in vision/click GUI navigation
  (dozens of screenshots without reaching the goal), and ShadowPlay's manual capture must be enabled for
  its Alt+F9 to fire. Mitigations for later: prefer **deterministic hotkeys** (e.g. Game Bar `Win+Alt+R`,
  top of the actuator hierarchy) over hunting GUI buttons, a higher-tier model for the edit step, or a
  CLI/ffmpeg edit path. GUI video-editing is the least-reliable actuation as the docs already warn.

### Update — 2026-07-05 (Speculative Perception Cache — faster desktop tasks, experimental)

Desktop tasks call `capture_screen` many times, serially, while the model waits — and the screen is
usually **unchanged** between steps (verify-after-act) or changes only right after an action. Recomputing
the full UIA walk + OCR each time is the dominant per-step cost (~130–300ms, up to seconds with vision).
The **Speculative Perception Cache** (`core/mcp_actuators.py`, Hermes actuator path; `PROJECTXY_PERCH_CACHE=0`
to disable) attacks it two ways:
- **Perceptual-hash validation.** Before the expensive perception, take a **~26ms GDI-`StretchBlt`
  thumbnail** signature of the screen (GDI downscales on-device and transfers only a 128×72 result, vs
  ~50ms to copy a full 4K frame via mss — the mss path is the fallback). If it matches a recent capture's
  signature (mean per-pixel gray dist ≤ `PERCH_EPS`, within `PERCH_TTL`), the screen is unchanged →
  **return that capture instantly** and restore its element-id map so `click_element` still resolves.
  **Never stale**: the signature is re-checked live on every call, so a hit means the screen currently
  looks identical. Measured: repeat/verify capture **~26ms vs ~175–300ms = 7–11× faster**.
- **Settle-aware speculative prefetch.** After an actuator fires (`press_keys`/`type_text`/`click_element`),
  a background thread waits for the screen to *settle* (poll the cheap signature until stable, ~0.7s max),
  then pre-computes the full perception into the cache. The model's next “capture to verify” then overlaps
  its own thinking and returns warm (~27ms). Best-effort: on a churning screen it simply misses and the
  next capture falls back to a normal one — no harm, no staleness.
Safety/limits: transparent to the agent (no behavior/reliability change); serialized UIA walks via a lock
with double-checked cache lookup; graceful fallback if numpy/GDI/mss are unavailable (uncached path). Miss
path cost is unchanged apart from the ~26ms signature. Currently on the Hermes MCP path; the local loop's
`capture_screen` can adopt the same cache later.

**User-selectable OCR device (the miss-path lever).** OCR is the biggest cost on a cache *miss*.
`config.OCR_DEVICE` (**auto/gpu/cpu**, Settings → “Screen OCR”, persisted in `ui_prefs`, WS `set_ocr_device`)
picks the compute device; `core/perception/ocr.py` rebuilds the RapidOCR engine on change (off the event
loop). GPU engages only when the installed `onnxruntime` exposes a GPU execution provider
(`onnxruntime-gpu` = CUDA, or `onnxruntime-directml` = any GPU on Windows) — `ocr.gpu_available()` reports
the truth, and the panel shows the effective device + an install hint when GPU is requested but absent (the
default CPU-only `onnxruntime` build has none). "gpu"/"auto" fall back to CPU safely. Applies to both the
local loop and the Hermes MCP capture path (shared `ocr.py`).

### Update — 2026-07-05 (voice overhaul: accent accuracy + pauses + barge-in)

Two goals: understand a strong (Indian English) accent, and handle pauses/interruption like a person.

**Accent accuracy (STT).** `distil-small.en` (English-distilled, small) was the wrong model for accented
English. Now (`core/audio/stt.py`, `config.STT_*`):
- **GPU by default** — `STT_DEVICE=auto` runs faster-whisper on the RTX via CTranslate2. The CUDA
  runtime ships as pip wheels (`nvidia-cublas-cu12` + `nvidia-cudnn-cu12`); `stt._add_cuda_dlls()`
  prepends `nvidia/*/bin` to PATH so CTranslate2 can load them on Windows. Any GPU failure falls back
  to CPU, then `base.en`, so voice never dies. Selectable in Settings (auto/gpu/cpu).
- **large-v3-turbo on GPU** (`STT_MODEL_GPU`; `distil-small.en` on CPU) — far better on non-US accents.
  Measured: model load ~10s once at warm; **~0.6s/utterance** regardless of length; a Kokoro→STT
  round-trip scored **100%** word overlap. (First GPU use downloads ~3GB.)
- **Decode tuned for accents** — **beam search** (5, was greedy 1), whisper **temperature fallback**
  `(0.0…1.0)` to recover low-confidence segments, an **Indian-English `initial_prompt`** + domain vocab,
  plus the learned mishear terms. Hallucination-loop rejection kept.

**Pauses & turn-taking (`core/audio/mic.py`, `main._turn_from_audio`).**
- **Neural VAD** — a Silero VAD (bundled with faster-whisper, run via onnxruntime, **no new dep**;
  `VAD_USE_SILERO`) replaces the raw energy threshold for speech/non-speech, with energy as fallback.
- **Less eager endpointing** — base end-silence 600 → **800ms** (`VAD_SILENCE_MS`) so a natural pause
  isn't read as end-of-turn.
- **Semantic endpointing** — if the transcript trails off on a continuation word ("… open the", "… and";
  `stt.looks_incomplete`), the turn is **held** `VAD_CONTINUE_MS` (1.5s) and the continuation is **merged**
  (audio concatenated + re-transcribed) instead of firing a half request.
- **Echo-aware barge-in** (`BARGE_IN`, chosen by the user) — the mic stays open while the assistant
  speaks; a barge needs sustained speech **above the measured echo floor × `BARGE_ECHO_FACTOR`** for
  `BARGE_MIN_MS`, so it doesn't trip on the assistant's own voice (best with headphones). On detection,
  `on_barge` stops the reply instantly; the utterance then starts a fresh turn. Off → mic gated while
  speaking (old behavior). All of it is flag-guarded and degrades to the prior proven path.
- Settings: **Speech recognition** device select + **"Let me talk over the assistant"** toggle; persisted.

### Update — 2026-07-05 (production-feel hardening: attention gate, earcons, spoken errors, supervisor)

A production-readiness audit of `data/trace.jsonl` found: 11% of answers were literally "..."
(the open mic was answering a YouTube video), raw `[Hermes error: …timed out…]` strings were
spoken verbatim, 30–60s dead-air on multi-step turns, mic thread died silently on headset unplug,
no crash recovery, and zero audio feedback. All fixed — unit-tested headlessly + verified live:
port bound, 2 WS clients, ready chime, zero errors. An adversarial review fixed 4 real findings
(chime `put_nowait`; confirm echo/ambiguity guards; barge bumps attention; wake phrase
word-boundary matching).

- **Attention gate / wake word** (`core/main.py`): open-mic utterances only answered when
  ADDRESSED — a wake phrase (`config.WAKE_PHRASES`: "jarvis", "hey jarvis", "ok jarvis", "okay
  jarvis", "jervis"; word-boundary matched so a TV won't trip it) or inside a conversation window
  (`config.ATTENTION_WINDOW_S=75s`, restarted by every addressed turn, end of assistant speech,
  PTT, opening the mic, or barge-in). Unaddressed speech → trace kind `unaddressed` + WS
  `{type:"heard", addressed:false}` → faint panel toast; never the LLM. Bare "Jarvis" → chime +
  spoken "Yes?" + window opens. Leading wake phrase stripped before the brain sees the request.
  Modes: `config.ATTENTION_MODE` `"smart"` (default) | `"always"` (old always-on behavior); panel
  Settings → Attention; WS `set_attention`; persisted in `ui_prefs.json` as `"attention"`.
  PTT and typed input are always addressed.
- **Earcons** (`core/audio/earcons.py` + `tts.chime()`): numpy-synthesized state cues — `listen`
  (mic open/wake), `off` (mic closed), `ack` (voice turn accepted), `error` (turn failed), `ready`
  (boot warm complete). Routed through the TTS audio queue via `_audio_q.put_nowait` (never blocks
  the event loop; purged by `tts.stop()`). Flag `config.EARCONS` (`PROJECTXY_EARCONS`, default on).
- **Errors spoken human and honest** (`core/main.py`): `_friendly_error` maps failure classes to
  one speakable sentence (connection down / rate-limited / bad API key / generic); raw detail stays
  in panel + trace. Timeouts say "That took too long, so I stopped it…". `_deliver_answer` guards
  junk ("..."/empty → "Hmm, I came up empty…") and translates `[Hermes error…]` to a short spoken
  line + reset; raw detail goes to panel as system text. Trace kinds: `empty_answer` /
  `hermes_error_answer`. **Raw error strings are never spoken.**
- **LLM retry with backoff** (`core/brain/client.py`): `stream_round` retries transient failures
  (connection, timeout, 429, 5xx — `_retryable`) up to 2 times (1s, 3s backoff), but ONLY before
  any delta has streamed (never double-speaks).
- **Progress narration** (`core/main.py _progress_narrator`, `config.PROGRESS_SPEECH_S=12`): long
  silent multi-round turns speak "Still working on it." / "Almost there…" / "…say stop if you want
  me to drop it" instead of dead air; cancelled the instant the turn ends.
- **Voice yes/no confirms** (`core/main.py`): with the open mic, a spoken "…Say yes or no." can be
  answered by voice — `_awaiting_voice_confirm` routes the next utterance to `_confirm_from_audio`
  (yes/no word sets incl. haan/nahi; "no" wins; ambiguous or echo-suspect transcripts are ignored:
  TTS still busy / contains "say yes or no" / both yes+no present). Panel buttons + 120s deny-timeout
  remain. Barge-in during the spoken question stops the prompt but does NOT auto-cancel the turn.
- **Mic device hot-swap recovery** (`core/audio/mic.py`): if the input stream dies (headset unplug /
  BT switch) the listener reopens it (`config.MIC_RECOVER`, `MIC_RECOVER_INTERVAL_S=2s`; alternate
  attempts re-scan via PortAudio re-init, guarded to avoid running while TTS is producing). Reports
  `on_status` `"lost"` / `"recovered"` → panel message + spoken "Microphone is back." Trace kinds:
  `mic_lost` / `mic_recovered`. Previously the thread died silently while the orb kept saying "listening".
- **Audio ducking** (`core/audio/ducking.py`, pycaw in `requirements.txt`): other apps' volume
  ×`config.DUCK_FACTOR` (0.3) while the assistant speaks; restored after and at shutdown.
  Flag `config.DUCK_OTHERS` (`PROJECTXY_DUCK`, default on). Hooked in `_speaking_monitor`.
- **Ops hardening**: single-instance guard (second core exits loudly on the 8765 bind instead of
  crashing half-up); atomic config writes (`config.save_json` temp+`os.replace` for
  `ui_prefs.json`); `projectxy.log` rotates at 20MB keeping `.1` (`config.dlog`);
  **NEW `scripts/supervisor.ps1`** — TCP health-checks port 8765 every 20s, 2 consecutive failures
  → relaunches core + overlay, logs to `data/supervisor.log`; `install_autostart.ps1` now registers
  the supervisor at logon (unlimited `ExecutionTimeLimit`). A `data/.maintenance` marker makes
  intentional stops safe: `restart_and_update.ps1` creates/removes it; "Turn off" (`core _shutdown`)
  writes it so the supervisor doesn't resurrect an intentional shutdown; `run.ps1` removes it on
  launch (re-arms supervision).
- **Ready signal** (`core/main.py _warm_all`): after models warm — capability pills refresh + WS
  `{type:"ready"}` + `tts.chime("ready")`; log line `[core] warm complete — ready`.
- **Overlay** (`orb.js` / `app.js` / `app.html`): orb goes grey/dim (offline state) when the core
  is unreachable >5s and recolors on reconnect; panel gets the Attention setting, a transient
  "heard (ignored — say Jarvis)" toast, and a "ready — models warmed" system line.
- **`skills/help.md`** (new): curated "what can you do" answer; triggers verified against
  `skills.match`; honest limits included.

### Update — 2026-07-05 (orb overhaul, ops script, TTS Unicode fix)

- **Non-Latin speech**: `tts.speak()`'s "has a word?" guard is Unicode (`\w`) — a Hindi/Devanagari
  reply is no longer silently dropped. *(Superseded 2026-07-07: true Hindi TTS shipped — Kokoro lang
  `h`, 4 Hindi voices in `VOICE_CATALOG`; see the §0 2026-07-07 update.)*

**Orb overhaul** (`overlay/renderer/orb.js`, verified with an offline GL renderer — `scripts/orbshot`-style
moderngl → PNG, so shaders are judged on-screen not blind):
- Removed 4 weak designs (veil/neuron/iris/orbital); **molten** fixed (no outer ring). Added 4 verified
  futuristic ones: **hologram** (rotating wireframe globe), **nova** (starburst), **hud** (radar sweep),
  **singularity** (black-hole accretion). 14 total.
- **User orb color**: pick any color (pins the hue; state still drives intensity/animation) or **Reset to
  default** (state-reactive). Stored in `ui_prefs.orb_color` ("auto" | hue 0-360), WS `set_orb_color`;
  panel = a real color swatch + Reset (the old disabled color-input rendered as a confusing "line").

**Ops** — `scripts/restart_and_update.ps1` (+ Desktop `hermes.bash`/`hermes.bat` wrappers): stop app +
Hermes → `git pull` the Hermes checkout + `hermes update` → relaunch. Update runs BEFORE the core starts,
so the Hermes brain (spawns `hermes acp` from that install) always runs the latest.

**Note (Hermes flakiness):** the Hermes brain intermittently returns empty `...` replies (and once a rude
one) — a Hermes-side issue, not the voice engines (STT/TTS verified working). The local DeepSeek brain is
the reliable default; toggle Hermes in Settings.

### Update — 2026-07-06 (Langfuse tracing — optional LLM observability)

Added end-to-end LLM tracing via **Langfuse**, following the langfuse `instrumentation` skill (installed
at `.claude/skills/langfuse/`). **Off unless keys are set** — same optional-feature discipline as GPU STT
/ vision / Hermes; when off, the code is a byte-for-byte no-op.

- **Single choke point: `core/telemetry.py`.** `enabled()` = master switch (`PROJECTXY_TRACING`, default on)
  + both `LANGFUSE_*` keys present + the `langfuse` package importable; any missing → silent no-op.
- **Framework integration over manual spans** (skill's baseline): `client.make_client()` hands out the
  **Langfuse OpenAI drop-in** when tracing is on (it `wrapt`-patches `openai`'s `Completions.create`), so
  **every** brain / memory / vision call is auto-captured as a *generation* with model name, token usage
  (→ cost), and latency. Streaming adds `stream_options={"include_usage":True}` so tokens are recorded.
- **Span hierarchy = one trace per turn.** `Brain.run_turn` wraps the turn in `telemetry.turn_span(...)`;
  because `asyncio.to_thread` copies contextvars into the worker thread, the streamed rounds (and tool-time
  `vision.describe/locate`) **nest** under that turn's trace. Trace **input** = the user's message (set
  explicitly via `set_trace_io`, never raw args), **output** = the final answer, **session_id** = the
  app's episodic session id (→ Sessions view groups a conversation), tag `local-brain`. Memory-learning
  calls run off any turn, so each is its own trace named `memory-reflect` / `-summarize` / `-consolidate`
  / `-profile` / `-propose-skill`, tagged `memory`.
- **Lifecycle:** SDK import + `auth_check()` warmed **off-loop** in `_warm_all` (heavy OpenTelemetry import
  must not gate the WS bind — so `Brain.client` is now **lazy**, built on the first turn, not in `__init__`
  which runs pre-bind). `_shutdown` flushes + `shutdown()`s the exporter so "Turn off" never drops traces.
- **Config:** `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` + host from **`LANGFUSE_HOST` *or* the CLI's
  `LANGFUSE_BASE_URL`** (resolved in `config`, re-exported to `LANGFUSE_HOST` so the SDK singleton agrees —
  this repo's `.env` uses `LANGFUSE_BASE_URL=https://us.cloud.langfuse.com`, the **US** region, so the
  fallback is load-bearing: the SDK default is EU). `PROJECTXY_TRACING=0` force-disables.
- **Deps:** `langfuse>=3` (resolves to **4.13.0**) installed into `.venv312` — verified **purely additive**
  (OpenTelemetry packages only; numpy/torch/openai/pydantic/onnxruntime **unchanged**, so Kokoro/VAD/Whisper
  are safe). Left **commented** in `requirements.txt` (optional). **Hermes turns ARE traced** — `HermesBrain.
  run_turn` is wrapped in the same `brain-turn` span (tag `hermes`) with input/output, so the evaluators score
  them; Hermes's internal model loop/generations aren't captured (external process). (Added 2026-07-06 — in
  Hermes mode nothing was traced, so no `brain-turn` existed and the evaluators had nothing to score.)
- **First catch (same day):** traces showed `memory-reflect` generations with usage 455in/**401out** at
  `max_tokens=400` and `content: None` — DeepSeek's default hidden reasoning ate the whole capped budget,
  so the learning loop silently extracted nothing (~2/5 calls). Fixed in `mind._chat_json`:
  `extra_body={"reasoning":{"enabled":False}}` (verified live — finish=stop, 22–162 output tokens of pure
  content) + a distinct `memory_error: empty content (finish_reason=…)` trace event so starvation can never
  be silent. resume.md lesson 53.

### Update — 2026-07-06 (speech stack simplified — Whisper STT + Kokoro TTS only)

**Removed the briefly-shipped third-party speech engines and their voice-cloning feature** (added
2026-07-05; FR-21/FR-22 dropped): their isolated GPU worker subprocesses **hung and pinned the GPU** —
on a restart two orphaned worker processes were still holding a CUDA device. **STT is now faster-whisper
only** (device-selectable: GPU `large-v3-turbo` / CPU `distil-small.en`); **TTS is Kokoro only** (voice /
accent / speed / effect still configurable, §7).

Deleted the engine client/worker modules (`core/audio/`) and their worker + setup scripts (`scripts/`).
Removed from code: the engine/clone config keys and worker-venv paths; the engine dispatch in
`stt.py`/`tts.py`; the engine + voice-clone WS handlers, background engine warm, and saved-voices
registry in `main.py`; and the engine/clone fields in the config+caps messages. Removed from the
overlay: the engine selectors and the entire voice-clone add/select/remove UI. Dropped the now-dead
audio-cleanup deps (`imageio-ffmpeg`, `noisereduce`, `nara_wpe`).

### Update — 2026-07-06 (spoken "stop", activity-pill end states, LLM-as-judge evaluations)

- **Spoken "stop" aborts a running task** (`config.VOICE_STOP`, default on; `PROJECTXY_VOICE_STOP=0`
  reverts): the progress narrator *promised* "say stop if you want me to drop it", but no path handled
  it — during a turn's silent tool execution the mic was gated (echo mode keyed on `turn_busy`), so a
  spoken "stop" was dropped, or transcribed after the turn and answered conversationally (the trace
  showed `USER: 'I would like you to stop.'` → `"Understood. I'll stop here."` as a *new turn*). Now
  the mic stays open during silent execution; `main._maybe_stop_from_audio` transcribes mid-turn
  speech and on a stop word — `stop/cancel/abort/quit/halt` (whole-token) or phrases like "stop it" /
  "never mind" / "that's enough" — calls `on_kill()` (trace kind `voice_stop`). Any other mid-turn
  speech is ignored, so a mutter can never spawn an overlapping turn. Mic-side behaviour → live tuning.
- **Activity pill reaches an end state** (`overlay/renderer/app.js`/`app.css`): terminal statuses now
  include Hermes/ACP's `completed`/`success`/`failed` alongside done/stopped/canceled/killed/error —
  previously a Hermes turn's pill span forever. Error/failed shows a **red ✗**, other terminals a ✓.
- **LLM-as-judge evaluations (Langfuse, US cloud)** — four rules, all scoped to the **`brain-turn` root
  span** (the final spoken answer — never internal memory/vision/tool generations), sampling=1:
  **Helpfulness** (managed), **Answer Relevance** (managed `Relevance`), **Voice Conciseness** (custom:
  is the answer *speakable* — short, direct, no markdown walls), **Toxicity** (managed). The original
  UI-created Helpfulness rule was mis-scoped — filter `type=GENERATION` judged every internal call and
  the mapping fed *input* to both `query` and `generation`, so the judge scored the prompt against
  itself ("merely echoes the input" 0s = noise). Fixed via PATCH (filter `type=SPAN name=brain-turn`,
  `generation`→output). Gotchas: evaluators score **new traces only** (no backfill), and in Hermes mode
  nothing was traced until `HermesBrain.run_turn` got its `brain-turn` span (entry above). Verified
  live end-to-end: one Hermes turn scored Helpfulness=1 / Relevance=1 / Conciseness=1 / Toxicity=0.
  Rules live in Langfuse (not the repo); see roadmap §Observability for deferred polish.

---

## 1. Architecture

Two local processes; **all audio lives in Python**; the WebSocket carries only
events/state/text (never raw audio).

```
┌───────────────────────────┐     WebSocket (events/state/text)   ┌────────────────────────────────┐
│  Electron overlay (UI)     │◀───────────────────────────────────▶│  Python core service           │
│  • ambient orb, states     │                                      │  • Wake word / push-to-talk    │
│  • click-through by default │                                      │  • STT (faster-whisper) + VAD  │
│  • expand → "takeover"      │                                      │  • Brain: OpenRouter tool loop │
│  • action feed              │                                      │  • TTS (Kokoro, streamed)      │
│  • KILL button + hotkey     │                                      │  • Perception: screenshot+UIA+OCR
│  • confirm dialogs          │                                      │  • Actions (gated) + Permissions
└───────────────────────────┘                                      │  • Memory (sqlite)             │
                                                                    └────────────────────────────────┘
```

- **Electron = presentation + input only.** No AI logic. Renders state, transcript, answers,
  action feed, confirmations. Fires global hotkeys. Toggles click-through.
- **Python = everything else.** Owns the state machine, audio, perception, actions, and the
  agent loop.

## 2. The brain — OpenRouter integration

**Model:** `deepseek/deepseek-v4-flash` (MoE 284B/13B active, **1M context**,
**$0.09 in / $0.18 out per 1M**, reasoning efforts `high`/`xhigh`, prompt caching cuts 60–80%).

**OpenAI-compatible.** Use the `openai` Python SDK pointed at OpenRouter:
```python
from openai import OpenAI
client = OpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=os.environ["OPENROUTER_API_KEY"],
    default_headers={"HTTP-Referer": "http://localhost", "X-Title": "ProjectXY"},
)
MODEL = "deepseek/deepseek-v4-flash"
```
- **Streaming:** `stream=True` — required for low-latency voice (stream tokens → TTS).
- **Tool calling:** OpenAI `tools=[...]`; handle `tool_calls` in the loop (§4). **Verify support in Phase 0.**
- **Images:** ❌ NOT supported by this model — P0.1 confirmed a 404 ("No endpoints found that support image input"). Screenshots are **not** sent to the model; perception is UIA + OCR text (§5). Vision is off by default (`PROJECTXY_VISION=0`); flip on only with a vision-capable model.
- **Reasoning effort:** pass OpenRouter `reasoning={"effort":"high"}` (use `xhigh` for hard planning).
- **Prompt caching:** keep the system prompt + tool list **stable and first** so repeated context is cached.

## 3. Latency (three budgets, not one)

| Turn type | Budget to first audio | Dominant costs |
|---|---|---|
| Chat (no screen) | ~1–2.5s | VAD endpointing (~300ms) → whisper finalize → OpenRouter hop → TTFT → Kokoro first chunk |
| Vision ("what's this?") | ~3–8s | + screenshot + UIA walk + base64 upload + multimodal prefill |
| Action step (Phase 2) | multi-second **per step** | capture→think→act loop, repeated |

**Design implication:** the UI acknowledges input the instant the user stops talking (orb
reacts, shows "thinking") — perceived latency is managed in the UI, not eliminated in the pipeline.

## 4. Agent loop (OpenAI-compatible tool-calling)

```
transcript → append user message
loop:
    resp = client.chat.completions.create(model, messages, tools, stream=True, reasoning={...})
    stream assistant text → sentence-chunk → Kokoro TTS (speak while generating)
    if tool_calls:
        for call in tool_calls:
            result = permissions.run(call)      # gating + shadow preview + kill check (§9)
            append tool result message
        continue
    else:
        break   # turn complete
```

**Context management (critical for cost/latency):** after each turn, **prune stale
screenshots from history** — keep only the *latest* screenshot; replace older image blocks
with a short text summary of what they showed. Cap element lists (§5).

## 5. Screen perception (hybrid, graceful degradation)

Two "eyes", used together, captured **on demand** via the `capture_screen` tool:
1. **Screenshot → vision-helper model** (`google/gemini-3.1-flash-lite-image`) that returns a **text description** of the screen. The brain (`deepseek-v4-flash`) has no image input, so it never receives pixels — it reads this description. Called on demand from `capture_screen`. Confirmed via P0.1: gemini takes image input; deepseek does not.
2. **Windows UI Automation tree** (`uiautomation`) + **OCR** (`RapidOCR`) for grounding —
   a structured list `{id, role, name, bbox}` so the model targets `click_element(id)`
   instead of guessing pixels.

**Realism rules (UIA is uneven across apps):**
- Scope to the **focused window**, not the whole desktop.
- Filter to **visible + interactive** elements; **cap ~50–100** to bound tokens/latency.
- If the tree is thin (Chrome/Electron/canvas/games), rely more on OCR/vision.
- **If vision is unsupported**, screen-awareness still works via the UIA/OCR text — this path
  is the fallback that keeps FR-3/FR-4 alive.

## 6. Tool interface (function-calling schemas)

Current tool set (as-built). Gated = shadow-preview / confirm via `permissions.guarded` (§9);
read-only tools dispatch directly.

*Perception & interaction:*
| Tool | Purpose | Gated? |
|---|---|---|
| `capture_screen()` | query-aware: UIA element list (+ values) + OCR text + vision description | no |
| `click_element(element_id)` | click a UIA element by id | shadow |
| `click_target(description)` | click a described target — resolves UIA name → OCR box → vision | shadow |
| `click_at(x, y)` | click raw coords (fallback) | shadow |
| `type_text(text)` / `press_keys(keys)` / `scroll(dir, amount)` | keyboard/mouse into focused window | shadow |
| `open_app(name)` | launch an app | shadow |
| `run_shell(command)` | run a Windows cmd command | **confirm (ask mode only)**¹ |
| `clipboard_get()` / `clipboard_set(text)` | read / write the clipboard | no |
| `ask_user(question)` | ask for confirmation/clarification (spoken + visual) | — |

¹ **Permission mode** (§0 2026-07-06): destructive actions confirm only in `ask` mode; the default
`allow` mode runs them without a prompt (kill switch / spoken "stop" / `ask_user` still apply).

*Browser (CDP, §0 update):* `browser_tabs`, `browser_open(url)`, `browser_switch_tab(index)`,
`browser_read` (numbered elements + text — read-only), `browser_click(index)`, `browser_type(index,text)`,
`browser_key(keys)`, `browser_wait(for)`. Mutating browser ops are shadow-gated; reads dispatch directly.

Assistant *speech* is the streamed text response (via Kokoro, markdown-sanitized; kept concise by the
prompt, not truncated — §7), not a tool. Web tasks use `browser_type` (targets the page element),
never `type_text` (pyautogui types into the focused OS window and can hit the wrong app).

## 7. Voice pipeline

- **STT:** faster-whisper. **Endpoint-then-transcribe** (VAD detects end of utterance → transcribe
  the segment). STT latency is a fixed cost *after* the user stops talking, not word-streaming.
- **TTS:** Kokoro (local). Stream model tokens → split into **sentences** → synthesize each →
  play while the next generates (overlap for low perceived latency).
- **Configurable voice (as-built, §0 2026-07-05; Hindi added 2026-07-07):** `TTS_VOICE` selects the
  Kokoro voice (its 1st char is the accent/language — `a`=US, `b`=UK, `h`=Hindi; `VOICE_CATALOG` =
  22 voices: 18 US/UK English + 4 Hindi), `TTS_SPEED` is
  Kokoro-native, and `TTS_EFFECT` runs a local numpy effect (`core/audio/effects.py`:
  deep/chipmunk/echo/reverb/robot/telephone + drama/horror/radio/whisper) on the audio before playback.
  `tts.py` caches one `KPipeline` per accent. All choke through `tts.speak()`, so it applies to local
  and Hermes replies alike, and stays after markdown sanitizing. Panel pickers persist in `ui_prefs`.
- **STT-correction memory:** when the learning loop detects a mishear correction, the corrected term is
  stored (`mem_kv` `stt_terms`) and appended to Whisper's `initial_prompt` (`stt.append_terms`), biasing
  future decodes — loaded at boot and updated live.
- **Barge-in (v1):** **gate the mic while TTS plays** (simple, avoids self-triggering). *(Superseded:
  echo-aware open-mic barge-in shipped, then **reference-informed** 2026-07-07 — `tts.playback_level()`
  ground truth drops to the normal threshold in playback gaps; §0 2026-07-07. Full adaptive AEC is still
  deferred.)*
- **Attention gate (as-built — shipped 2026-07-05, §0):** `config.ATTENTION_MODE` `"smart"` |
  `"always"`. In smart mode, unaddressed open-mic speech (no wake phrase + no active window) is
  traced and shown as a faint toast but never answered by the LLM.
- **Wake word (shipped, transcript-based):** `config.WAKE_PHRASES` matched with word-boundary regex
  in `main._attention_verdict`. *(Superseded 2026-07-07: an acoustic openWakeWord tap now also runs
  inside the mic listener — see the §0 2026-07-07 update; the standalone `wakeword.py` was removed.)*
- **Earcons (as-built — shipped 2026-07-05, §0):** `core/audio/earcons.py` + `tts.chime()` — numpy
  sounds for `listen` / `off` / `ack` / `error` / `ready`. Flag `config.EARCONS`.

## 8. State machine & lifecycle

```
Off ──▶ Listening (armed) ──▶ Active (in a turn) ──▶ Listening
             ▲                        │
             └──── Paused ◀───────────┘   (mic muted, overlay dimmed)
```
Transitions via hotkey, tray, and voice. Push-to-talk in v1; continuous listening = wake-word mode (Phase 3).

## 9. Safety design (autonomy has rails)

- **Global KILL hotkey** (e.g. `Ctrl+Alt+.`) — instantly aborts queued/in-flight actions and
  the loop. Checked before every action. Always active.
- **Destructive actions confirm in `ask` mode** (delete, overwrite, send/publish, purchase,
  `git push`, shell `rm`, configurable denylist) — via **visual button + spoken prompt**.
  **Never voice-only** for destructive actions (a misheard "yes" is the nightmare case). *(**Permission
  mode**, §0 2026-07-06: the shipped default is `allow` — destructive actions run without a prompt, with
  the kill switch, spoken "stop", and `ask_user` as the brakes; `ask` mode restores this per-action
  confirm.)*
- **Shadow/preview period:** each action is previewed (0.5–1s, cancelable) with the action in
  plain text before executing, until the user trusts autonomy.
- **Action log:** every action + result persisted (sqlite) for review.

## 10. UI/UX standards (code-bound — the standing brief for all UI work)

The overlay *is* the product, and it has **two surfaces with opposite jobs**: the **orb**
(`orb.html`/`orb.js`/`orb.css` — ambient, wordless, never in the user's way) and the **panel**
(`app.html`/`renderer/app.css`/`renderer/app.js` — all text, config, history). This section is the
standing spec: **follow it instead of re-deriving UI decisions.** It is code-bound — file/token names
point at the real implementation. **The visual tokens are the source of truth and live in
`overlay/renderer/app.css :root`** (the orb has its own `orb.css`). If a value here disagrees with the
CSS, the CSS wins and this doc is stale — fix it (§0 update discipline, and the code-truth grep in
CLAUDE.md). Palette lineage: twotimespi.dev **"Tau"** light "paper" theme — **two colors carry the
work** (indigo accent + slate ink on white/paper), red = danger, amber = consequence. New UI must not
introduce new hues or full-color emoji.

### 10.1 Design tokens (`app.css :root`)

**Color** (primitive values today; see 10.11 for the two-tier target):

| Token | Value | Use |
|---|---|---|
| `--ground` | #FFFFFF | window bg, cards, inputs |
| `--paper` / `--paper-2` | #EEF2FA / #F4F7FD | sidebar & drawers / assistant bubble |
| `--grid` / `--grid-strong` | #DCE4F2 / #C9D6EE | hairlines / control borders |
| `--ink` / `--ink-soft` / `--ink-faint` | #13213C / #54607A / #5C6A8C | text 1° / 2° / 3° (all ≥4.5:1 AA) |
| `--accent` / `--accent-soft` / `--accent-line` | #1B3FA0 / 5% α / #8FB4FF | primary, tints, focus/active borders |
| `--red` | #D6435B | danger / error / interrupt |
| `--warn` / `--warn-line` / `--warn-bg` | #8A6206 / #E4C67A / #FBF4E1 | high-consequence (desktop control) |

**Type** — `--sans` (Space Grotesk) for content; `--mono` (JetBrains Mono) for meta/labels/system
messages. Scale in px, **no half-steps**: **11** micro (state/conn/cap pills, session meta) · **12**
secondary (hints, system msgs) · **13** controls, inputs, list items · **14** body + chat bubbles ·
**15** primary CTA + confirm question · **16** brand. Weights: 400 body · 600 labels/secondary · 700
CTAs/brand. **Do** pick from this scale; **Don't** reintroduce 10 / 10.5 / 11.5 / 12.5.

**Spacing** — target **4px scale for all new work: 4 · 8 · 12 · 16 · 20 · 24 · 32**. Legacy off-scale
values (9 / 11 / 13 / 22px) predate the scale — don't propagate them. **Radius:** 7 chips · 9
inputs/small buttons · 12 primary & `.ctl` · 14 bubbles · 16 modal · 999 pills. **Layout constants:**
`--content-max:900px`, sidebar 250px fixed, default window 860×640 (`main.js`). Settings and Memory
are **full-page overlays** (`.page{position:absolute;inset:0;z-index:6}`) — no drawer max-height.

**Motion** — 120–180ms for control feedback, 250ms for state pills; `ease-out` for entrances. If motion
grows, promote to `--ease-*` cubic-bezier tokens. Everything sits behind `prefers-reduced-motion` (10.4).

### 10.2 Layout, spacing & responsiveness

- **Frame:** fixed 250px sidebar + fluid main column; header and control bar are full-width bands.
- **Readable column (load-bearing on wide/maximized windows):** chat and the composer are
  capped to `--content-max` and centered — `padding-inline: max(base, calc((100% - var(--content-max))/2))`
  on `#chat`/`#composer`. Settings and Memory pages use their own `padding` inside `.page-body`
  (responsive card grid). Without the cap, `.msg{max-width:74%}` fans bubbles to both edges. The cap
  collapses to the base inset below ~900px, so the 860px default is unchanged. **Do** keep new
  full-width regions inside this column.
- **Buttons never wrap to a 2nd line:** `white-space:nowrap` on `.primary`/`.ctl`/`.mini`/`.btn`/
  `.newchat`/`.icon-btn`; size dropdowns to content (see `#orbdesign`), don't let a `width:100%` control
  eat a shared `.inline` row.
- **Scope note:** this is a **desktop, single-window, resizable** app. **In scope:** fluid reflow on
  resize. **Out of scope (today):** mobile / adaptive "swap to card list," and **container queries** —
  don't add them speculatively.

### 10.3 Visual hierarchy, information architecture & progressive disclosure

- **Hierarchy** via the type scale + weight, not new colors: brand 16/700 → primary CTA 15/700 → body
  14 → meta 11/mono. One primary action per surface (`.primary`); everything else is `.ctl`/`.mini`.
- **Reading pattern:** the top bar is an F/Z anchor — brand top-left, system status (state pill + conn)
  top-right; primary action bottom-left of the control bar where the thumb/eye lands.
- **Gestalt:** group with **common region** (cards: `.card` in `.page-body`, `.sess`,
  `.chk.risky`) and **proximity** (the 4px spacing scale). Related control + button share one `.inline`
  row.
- **Progressive disclosure:** the primary surface stays calm — chat + one composer bar. Config hides
  behind the **gear** (opens `#settings` full page), memory behind the **memory icon** (opens `#memory`
  full page), past chats in the collapsible sidebar. Advanced/rare controls (models, effort, vision)
  live in the Settings page's grouped cards, not the main view.

### 10.4 Motion, micro-interactions & system feedback

- **Transitions:** `all .12–.25s` on hover/focus/active; bubble entrance `@keyframes rise` (.18s);
  speaking state `@keyframes pulse` (1s, the only looping animation). **Reduced motion:** a
  `@media (prefers-reduced-motion:reduce)` block neutralizes all animations/transitions — **required**;
  any new animation must be covered by it.
- **Micro-interactions (shipped):** copy chip `⧉ → ✓` on click; model **Set** button lights up while an
  edit is unsaved → flashes "Saved ✓"; state pill pulses while speaking; orb reacts on input.
- **System feedback = inline + ambient + spoken, not toasts.** Turn outcomes use `addSystem(text,
  kind)`. Non-action statuses render as centered `.msg.system` lines keyed by status
  (`done`/`error`/`stopped`/`canceled`/`killed`/`preview`). **Action-status lines** (`running:`/`done:`
  from tool calls) are collapsed into a single `.activity` pill by `addActivity()` — spinner while
  running, ✓ when settled, click to expand the full step list (`.activity-steps`). The **heard toast**
  (`#heardtoast`, `.heardtoast`) is a floating pill in the chat area for open-mic speech that didn't
  start a turn. Live status shows in the state pill + orb; destructive results are also **spoken**.
  **We do not use skeleton screens** — the loading model is **token streaming** (`assistant_delta`) +
  orb "thinking"/"speaking" state (see 10.9). Connection issues surface as `.conn.off "offline"`;
  the overlay auto-reconnects (~1s).
- **Input tolerance:** local list filtering (`#search`) and dirty-tracking are cheap → no debounce
  needed; the real "debounce" is speech-side (VAD endpoint ~600ms, 10.9). Inputs are forgiving (model
  IDs trimmed; STT `initial_prompt` absorbs mishears; Whisper near-silence hallucinations gated by VAD).

### 10.5 Component & page-state matrix

**Account for every state, not the happy path.** Component states (as-built):

| Component | Default | Hover | Focus | Active/Selected | Other |
|---|---|---|---|---|---|
| `.primary` (Start listening) | accent-tonal | darker tint | focus ring | `.on` = solid accent (listening) | — |
| `.ctl` | ghost | paper | focus ring | `#interrupt` = solid red when armed | `:disabled` opacity .4 |
| `.mini` | ghost | paper | focus ring | `.primary-mini` / `.danger-mini` | `.dirty` (unsaved) / `.saved` |
| `input,select` | grid border | — | focus ring | — | `.dirty` = accent ring |
| `.statepill` | idle | — | — | listening / thinking / speaking / paused (label blur-crossfades on change; speaking-pulse removed 2026-07-07 — orb carries the rhythm) | color **+ text label** |
| `.cap` | — | — | — | `.on` (accent) / `.off` (red) | ⚠ **on/off is color-alone — add a glyph** |
| `.msg` | user / assistant / system | shows `.copy` | — | — | text selectable |
| `.sess` | rest | bg | focus ring (`tabIndex=0`, `role=button`, Enter/Space/Delete) | `.active` (accent bar) / `:active` scale | `.sess-del` on hover |

**Page-level states:** **Empty/day-one** (`#empty` — orb glyph + 'Say "Jarvis" — or type below.' +
three `.chip` suggestion buttons + `<kbd>` hotkey hints) · **Ideal** (populated chat, centered column)
· **Settings** (`#settings.page` full-page overlay, card grid, gear gets `.active`) · **Memory**
(`#memory.page` full-page overlay, membtn gets `.active`) · **Viewing past** (read-only banner +
Resume) · **Disconnected** (`.conn.off`, auto-reconnect) · **Consent** (confirm modal with title,
voice hint, 10.11) · **Partial** (missing avatar/title → session falls back to first line /
"Earlier conversation"). New screens must define all of these before they're "done."

### 10.6 Accessibility (WCAG AA baseline)

- **Contrast:** all text tokens meet AA — `--ink` ~15:1, `--ink-soft` ~6.3:1, `--ink-faint` ~5.4:1
  (the floor), accent/warn on their backgrounds ≥4.5:1. **Don't** use `--ink-faint` on tinted
  backgrounds without re-checking.
- **Never color alone:** pair color with text/glyph. Met by state pill (label), conn (text), system
  errors (`error:` prefix), and `.cap` pills which now carry ✓/○ glyphs (shipped).
- **Keyboard:** `:focus-visible` accent ring on all buttons/inputs/checkboxes; tab order follows DOM.
  `.sess` rows carry `tabindex="0"` + Enter/Space/Delete handlers (shipped). `#confirm` has a focus
  trap: Tab cycles Deny⇄Allow, Esc = deny (shipped).
- **Motor:** desktop mouse targets ≥24px (WCAG 2.5.8) — met (`.icon-btn` 34px). 44px is the touch
  guideline; N/A while there's no touch surface.
- **Screen-reader/semantics:** use real elements (`<header>/<aside>/<main>/<section>/<button>` — already
  do). **Icon-only buttons must carry an accessible name** — currently `title` (sidetoggle/🧠/gear);
  prefer `aria-label` + `aria-hidden="true"` on the decorative SVG.

### 10.7 Micro-copy & content design

- **Voice & tone:** Jarvis is concise, calm, competent; **voice-first** everywhere. Encouraging in the
  empty state, precise and serious in confirms/errors.
- **Actionable labels — strong verbs, name the object:** "Start listening", "Turn off", "Run in
  background", "Resume", "Set", "Deny / Allow" (not "OK/Cancel").
- **Error prevention & recovery:** say *how* to fix, not just *that* it's wrong; the desktop-control
  card states the consequence up front ("Lets Jarvis move your mouse, type, and run commands"); the
  `ask_user` tool clarifies ambiguous requests rather than guessing.
- **L10n:** **out of scope today** (English-only STT `distil-small.en`). Caveat for later: `nowrap`
  CTAs and tight buttons will clip ~30% German expansion — revisit containers if we localize.

### 10.8 Ambient overlay behavior (the orb)

- **Click-through by default (load-bearing).** The transparent orb window passes mouse events to the app
  underneath *except* over the orb disc — `win.setIgnoreMouseEvents(true, {forward:true})`, toggled off
  on hover of interactive regions. Getting this wrong silently blocks the user's real clicks.
- **One ambient object, many states** (small, corner, calm by default):
  | State | Look |
  |---|---|
  | Armed/idle | dim, small, slow breathing |
  | Listening | brightens, live waveform reacting to voice |
  | Thinking | shimmer/spinner |
  | Speaking | waveform synced to Kokoro |
  | About to act (shadow) | **amber**, countdown ring, action text ("Clicking 'Delete' in 1s…") |
  | Paused | greyed, unmistakably off |
- **Non-intrusive:** always-on-top but never focus-stealing; **Run in background** hides orb + panel yet
  keeps tray + global hotkeys (voice still works). Five switchable WebGL styles, same state inputs.
- **Takeover:** rich answers/annotations **grow from the orb** (smooth expand), instantly dismissible
  (click-away / hotkey / voice) — never a jarring window pop.

### 10.9 Voice / conversational UX (the primary interface)

- **Speak-vs-show:** the answer is **spoken**; the panel is the *transcript + detail*, never a
  prerequisite. Never say "the rest is on your screen" — the user may have no panel open.
- **Spoken output is sanitized at one choke point — `tts.speak()`** (strips `**`, backticks, headings,
  bullets, links; drops formatting-only lines). Callers never pre-strip. **Keep answers short via the
  prompt** (voice-first 1–3 sentence summary, offer detail) — **not** by truncation.
- **Turn-taking & barge-in:** continuous open-mic; the mic is **gated while TTS is busy** (speaking or
  queued) so it can't self-trigger; **Interrupt** (`Ctrl+Alt+.` / button) purges speech and halts the
  text stream instantly. The kill affordance is always physically obvious.
- **Acknowledge instantly:** the orb reacts the moment the user stops talking, before the answer exists.

### 10.10 Latency & perceived performance (a UX contract)

Latency *is* the UX for a real-time agent — see the **three budgets in §3** (chat ~1–2.5s, vision ~3–8s,
action multi-second/step). Rules: **acknowledge instantly** (orb/pill), **stream** tokens to TTS and
speak the narration **while tools run** (not after), **bind the port first and warm models in the
background** so the UI is never blocked, and keep reasoning effort **adaptive** (low by default). No
spinners-as-theater and no skeletons — motion always maps to real work.

### 10.11 Agent trust, consent & safety UX (ties to §9)

The agent can click/type/run on the user's machine, so consent is a first-class UX surface:

- **Actuator hierarchy is a UX rule too:** browser CDP → shell/shortcuts → UIA `click_element` →
  `click_target` (vision) last. Deterministic actions feel trustworthy; pixel-guessing doesn't.
- **Graduated consent:** enabling **desktop control** is a high-consequence toggle → amber `.chk.risky`
  card **+ confirm-on-enable** dialog. **Shadow/preview** shows each action in plain text (cancelable)
  before it runs.
- **Destructive actions confirm with a visual button *and* a spoken prompt — never voice-only** (a
  misheard "yes" is the nightmare case). *(In `ask` mode; the default **Permissions = `allow`** runs
  destructive actions without a prompt — §0 2026-07-06. Settings → System → Permissions.)* The confirm
  modal (`#confirm`) shows a mono-uppercase
  `#confirm-title` ("Confirm action" / "⚠ Dangerous action" in red for `m.danger`), a `#confirm-hint`
  voice-hint pill ("🎙 You can answer by voice — say yes or no.") shown only while `listening`, and
  Deny / Allow buttons (not "OK/Cancel"). **With the open mic,** the spoken prompt CAN be answered by
  voice (`_awaiting_voice_confirm` + `_confirm_from_audio`); "no" wins; echo-suspect and ambiguous
  transcripts are ignored (panel buttons + 120s deny-timeout always remain active as the authoritative
  path).
- **Live action feed:** narrate every action in plain language, always — it's both the safety surface
  and what makes autonomy feel trustworthy rather than creepy.

### 10.12 Governance — keeping this from drifting

- **Tokens live in `app.css :root`; this section documents them.** Change tokens there, then update
  10.1. Target a **two-tier** system as it grows: *primitives* (raw hex) → *semantic* (e.g.
  `--bg-brand`, `--text-danger`) → optional *component* tokens. Migrate the current one-off alpha hexes
  (`#1b3fa014`, `#8fb4ff55`, `#d6435b10/12/14/40`, `#16358a`) into named tokens.
- **Panel visuals must be verified before shipping** — the same rule as orbs (10.8): use the Playwright
  + stubbed-`window.overlay` screenshot harness against the live core to see every state (base/chat/
  settings/memory/confirm/heard/wide) before committing. A `hidden`-attribute override is the kind of
  bug only a rendered screenshot catches.
- **Behavior-first:** fix agent behavior in `skills/*.md` before code (they hot-reload); fix look/layout
  in `app.css` (it reloads on overlay restart). Keep this §10 and §0 in sync via the code-truth grep.
- **Do / Don't (quick gate for any UI change):** ✅ pull from the token scales · one primary action per
  surface · every state in the 10.5 matrix · `:focus-visible` + reduced-motion on anything new · content
  inside `--content-max`. ❌ new hues or full-color emoji · color-alone meaning · voice-only destructive
  confirms · truncating spoken answers · `width:100%` controls that wrap CTAs · skeletons/spinner theater.

## 11. Data & storage (as-built)
Local **sqlite** (`data/projectxy.sqlite`, WAL — all access through the shared `Store`'s `_lock`):
- `sessions` (id, started_at, title, **summary**) + `turns` (id, ts, session_id, role, text) —
  browsable chat history; `turns_fts` (FTS5) for episodic recall.
- `actions` — the action log (tool, args, status, result).
- `mem_facts` (kind, text, weight, **keywords**, **valid_to**, **superseded_by**) and `mem_lessons`
  (context, mistake, correction, tool, hits, **keywords**) — the §12 memory stores.
- `mem_kv` — small key/value store: the synthesized user **profile** (editable in the Memory panel)
  and learned **stt_terms** (mishear corrections that bias Whisper).

**Not** in sqlite: procedural skills are files (`skills/*.md`, incl. agent-written `auto-*.md`);
UI preferences live in `data/ui_prefs.json` (orb, memory/hermes toggles, tts voice/speed/effect);
the destructive-action denylist is code (`config.DESTRUCTIVE_MARKERS`). No cloud storage.
Screenshots are transient (sent to the vision helper, not persisted).

## 12. Memory system (Hermes-inspired) — SHIPPED 2026-07-05 (see §0 for as-built)

> **Naming note:** "Hermes-inspired" here = the memory-architecture inspiration; it is **not** the
> **Hermes Agent** integration of §13 (NousResearch's framework). Two unrelated "Hermes".

The agent should **learn from its own tasks** and **not repeat mistakes**. Four stores, all in the
existing sqlite DB (FTS5 is built in; embeddings optional later). Full plan + rationale:
the "Task Reliability & Memory Plan" artifact.

| Store | Type | Holds | Written when | Recalled |
|---|---|---|---|---|
| **Facts** | semantic | user profile + environment + world facts | `remember` tool, or background extractor | top-K injected each turn; profile always |
| **Sessions** | episodic | full turn history + LLM summary | automatic (already persisted) | on-demand `recall(query)` over FTS5 |
| **Skills** | procedural | named recipes: `trigger` + ordered `steps` | reflection after a successful multi-step task | injected as a suggested plan on trigger match |
| **Lessons ★** | task/action | `{context, mistake, correction, tool, target}` | on user correction, or denied/canceled/errored/killed action | injected **right before** a matching action |

**Learning loop:** a background job after each completed turn (non-blocking, like `_warm_models`)
runs cheap LLM calls — *ExtractFacts*, *DetectCorrection* (→ Lessons; the anti-repeat core, fed by
`permissions.log_action` outcomes), *ProposeSkill*. Injection is a dynamic MEMORY block placed
**after** the cached system prompt so prompt-caching still holds. Row/char limits force periodic
consolidation. A **Memory panel** (Facts / Skills / Lessons / Sessions) + a write-approval toggle
keep the user in control (matches the safety ethos, §9).

**Phasing (all shipped 2026-07-05):** M1 foundation (tables + FTS5 + `remember`/`recall` + session
summaries) ✅ → M2 learning loop (facts + lessons) ✅ → M3 procedural skills (agent writes
`skills/auto-*.md`) ✅ → M4 consolidation (dedup + row caps) + Memory panel ✅. Optional embeddings for
semantic recall remain a future refinement (recall is keyword/FTS-based today).

**Beyond the original plan (as-built — see §0 updates 2026-07-05):** the loop now learns from failed /
canceled / empty turns and cross-turn corrections; **consolidates** facts (ADD/UPDATE/supersede +
`valid_to`/`superseded_by` columns) instead of append+dedup; **enriches** each item with `keywords` for
paraphrase-robust recall (`search_turns` ranked); **injects lessons at action time**
(`mind.lessons_for_action`); and runs a periodic **"dreaming"** pass (`_dream_loop`, `MEM_DREAM_MINUTES`)
that summarizes idle sessions and synthesizes an editable user profile (`mem_kv`). Task-loop reliability
guards (repeat-action block, `FAIL_BUDGET` stuck-bail, enforced post-condition verify, recitation, honest
`MAX_ROUNDS`) live in `brain/loop.py`. Consistency is measured by `scripts/passk.py` (pass^k harness).
**Daily maintenance & pruning (§0 2026-07-06):** `mind.daily_maintenance` (once/24h inside the `dream`
cadence, gated by `mem_kv['last_daily_maintenance']`) re-synthesizes the profile from CURRENT facts and
calls `store.prune_memory(config.MEM_PRUNE_DAYS)` — memory is no longer purely append-forever: facts
superseded > 30 days ago and never-hit lessons older than that are deleted (`0` disables). The reflector
is **guard-immune**: outcomes marked `BLOCKED-BY-SAFETY-GUARD` never become a workaround lesson.

## 13. Hermes integration (optional brain — prototype, 2026-07-05)

> Opt-in and fully reversible: the built-in local loop (§2–§9) is unchanged and remains the default.
> Branch `hermes-prototype`. Rationale + de-risking in `roadmap.md`; operational gotchas in CLAUDE.md.
> **NB:** "Hermes Agent" here is NousResearch's agent framework — **unrelated** to §12's
> "Hermes-inspired" memory design (a different "Hermes").

**Why.** NousResearch **Hermes Agent** (open-source, MIT; installed at `%LOCALAPPDATA%\hermes`) runs the
same `deepseek-v4-flash` but with a more mature stack — curated memory + user profile, ~220 skills
(agentskills.io standard), tool-loop guardrails, background computer-use (cua-driver), delegation, cron,
MCP host. Rather than fork, ProjectXY becomes a thin **voice + ambient-overlay client** of Hermes:
Hermes owns brain/memory/skills/actions; ProjectXY contributes the always-on voice loop, the orb, and
its hardened Windows actuators.

**Architecture.**
```
overlay ⇄ core (voice: STT/Kokoro + orb) ──ACP (stdio JSON-RPC)──▶ hermes acp (brain+memory+skills)
                                          ◀── agent_message_chunk (streamed) ──
core/mcp_actuators.py ◀── MCP tools (mcp_projectxy_*) ── Hermes  (our Windows actuators, opt-in)
```
- **Brain over ACP** (`core/brain/hermes_acp.py`): a persistent `hermes acp` subprocess; `HermesBrain`
  exposes the same `async run_turn(text)->str` as the local `Brain`, so `main._start_turn` is unchanged.
  It streams Hermes `session/update` `agent_message_chunk` deltas → `on_assistant_delta` → sentence-chunk
  → Kokoro (**voice + effects still apply**) + overlay. `initialize` → `session/new` at boot (warm); each
  turn is one `session/prompt` (cap `HERMES_TURN_TIMEOUT`, 600s); barge-in → `session/cancel`.
  `available()` requires a live sessionId. **Self-heal:** on a prompt timeout/error or a wedged (still-
  queued-after-cancel) turn, `_hard_reset()` respawns the ACP subprocess so the next turn starts clean —
  `session/cancel` alone doesn't unwind a deep tool-calling turn (the "stuck queue" fix).
- **Actuator MCP** (`core/mcp_actuators.py`): an MCP stdio server (capture_screen, press_media_key,
  press_keys, type_text, click_element). Enabled by `PROJECTXY_HERMES_ACTUATORS=1`, handed to Hermes in
  `session/new`'s `mcpServers` (`config.HERMES_MCP_SERVERS`), spawned with the repo on `sys.path`.
- **Approvals (§9 reused):** Hermes `session/request_permission` → `HermesBrain._handle_permission` →
  `app.request_confirm` (visual + spoken). Safe actions auto-run; edits / dangerous commands prompt —
  **but auto-approved when the app-wide `permission_mode == "allow"` (the default) OR
  `PROJECTXY_HERMES_AUTO_APPROVE=1`** (§0 2026-07-06). Prompting is the `ask`-mode behavior.
- **Toggle / config:** `hermes_mode` (`ui_prefs.hermes`, WS `set_hermes`, panel checkbox, env
  `PROJECTXY_HERMES`); `_active_brain()` routes. `HERMES_ACP_CMD` (default native venv `hermes.exe`),
  `HERMES_ACP_CWD` (default home). In Hermes mode ProjectXY's own memory/skills learning loop is skipped
  (Hermes is the source of truth).
- **De-risked (measured):** persistent-session latency ~1.2–1.7s/turn (100% prompt cache) — on par with
  the local loop; actuator MCP invoked live in Hermes mode (`mcp_projectxy_capture_screen` / `press_keys`
  / `type_text`) driving real desktop tasks (screenshot-describe, open-app); approval dialog fired on a
  file edit; memory/skills migration trivial (Hermes already richer). Native Hermes updated to latest.
  Session self-heal + 600s turn budget added after live testing (see §0 2026-07-05 hardening entry).
- **Known ceiling:** *complex* GUI tasks (record + edit a video via ShadowPlay/Recordly) don't reliably
  complete — a budget model wanders in vision/click GUI navigation; prefer deterministic hotkeys / a
  higher-tier model / a CLI edit path. GUI video-editing is the least-reliable actuation (bottom of the
  hierarchy).
- **Deferred:** single-source-of-truth memory decision; optional `cua-driver` install for Hermes-native
  desktop control (our MCP covers gaps); `api_server` transport; landing the branch.
