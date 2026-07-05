# Design — ProjectXY ("Jarvis" Voice + Screen Overlay Agent)

> **Doc set:** `prd.md` (what & why) → **`design.md`** (this — how it works & looks) → `plan.md` (build order & how to start).

This document is the technical + UX design. It is the source of truth for architecture,
the brain integration, the agent loop, the tool interface, the voice pipeline, screen
perception, state, UI/UX, and safety.

---

## 0. AS-BUILT — current implementation (authoritative; supersedes later sections where they differ)

The system is built and running. Deltas from the original plan below:

- **Two windows, not one full-screen overlay.**
  - **orb** (`orb.html`): small (150px), transparent, always-on-top, click-through except over the orb disc — a **WebGL "plasma orb"** (ReactBits-style) that shows **state only, no text**. Single-click = toggle listening; double-click / right-click / tray / `Ctrl+Alt+O` = open the panel.
  - **app** (`app.html`): the control panel — **chat history + config** (models, effort, autonomy toggles, capabilities) + **Stop / Pause / Clear**. All text lives here.
- **Listening is continuous ("open mic"), not push-to-talk.** Single-click the orb → mic opens and auto-detects each utterance via auto-calibrated energy VAD (`mic.ContinuousListener`), transcribes, replies, keeps listening; click again to stop. Mic is gated while the agent speaks (no echo/self-trigger).
- **Brain:** `deepseek/deepseek-v4-flash` via OpenRouter. Reasoning effort defaults to **low** for a snappy voice loop (the `reasoning` param is only sent for high/xhigh); adjustable in the panel.
- **Vision is a text helper, not brain input** (deepseek has no image input). `capture_screen` returns the UIA element list; when the tree is **thin** (browsers/video/games) it also screenshots and asks `google/gemini-3.1-flash-lite-image` to describe it. **Rich UIA (≥ `RICH_UIA_ELEMENTS`) → skips screenshot + vision entirely (fast path).**
- **Clicking:** `click_element` (UIA id) for accessible apps; **`click_target(description)`** uses the vision model to locate + click things with no element id (browser/video) — approximate, gated by shadow-mode preview. Process is **DPI-aware** so UIA coords match pyautogui.
- **Voice out:** **Kokoro** (natural, local) on the Python **3.12** env; Windows **SAPI** fallback on 3.13. Fully **interruptible** — Stop purges instantly and halts the text stream.
- **STT:** faster-whisper `distil-small.en`, CPU int8, greedy decode (beam=1 — bench showed beam=5 only cost latency for identical text), a domain `initial_prompt`, no cross-segment conditioning; falls back to `base.en` if it can't load; **preloaded at startup**; 20s hard timeout so it can never freeze the mic.
- **Runtime:** runs on **`.venv312`** (Python 3.12) — Kokoro's deps don't build on 3.13. `scripts/run.ps1` prefers it.
- **Debugging:** unified flushed trace at `data/projectxy.log` (WS / state / mic levels / turn / tts).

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
  clipped. (Beam was later tuned back to 1 in the perf pass below — same text, less latency.) (§7)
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
  engine **prewarmed** (capture ~6.6 s → ~3 s) and a terser describe (200 tokens); STT beam 5→1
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
  (b) when a browser is the foreground window, focus-dependent input tools are blocked (global
  media/volume keys exempt); (c) `capture_screen` detects a browser foreground and prepends a
  steer-to-browser note; (d) browser skill triggers expanded (post/write/draft/linkedin/…) so the
  how-to actually loads. Net: web input goes through `browser_type` (targets the page, focus-independent).
- **Power controls.** Overlay tray + panel gear: **Hide overlay (run in background)** — hides orb +
  panel, keeps the tray + global hotkeys (voice still works via Ctrl+Alt+J); **Show overlay** to bring
  it back. **Turn off** — sends a `shutdown` WS message (core exits: stops mic/tts, closes the CDP
  browser connection, `os._exit`) then quits Electron.
- **Orb designs + show/hide.** The orb (`orb.js`) now has 5 switchable WebGL styles — **plasma,
  aurora, halo, pulse, constellation** — all driven by the same state (hue/intensity/speaking). Pick
  one from the panel (gear → Orb); the choice persists (`data/ui_prefs.json`) and the core broadcasts
  it (`set_orb` → `orb` message, sent on connect). The panel gear also has a **Show/Hide orb** toggle
  (kept in sync via `orb-visible` IPC) — the in-app way to bring the orb back after "run in background".
- **Pending / deferred:** see `roadmap.md` — Gmail email skill, the **four-store memory system**
  (§12), a CUDA torch build (GPU present, torch is CPU-only), stronger action-turn model, silero-vad.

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
| `run_shell(command)` | run a Windows cmd command | **confirm** |
| `clipboard_get()` / `clipboard_set(text)` | read / write the clipboard | no |
| `ask_user(question)` | ask for confirmation/clarification (spoken + visual) | — |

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
- **Barge-in (v1):** **gate the mic while TTS plays** (simple, avoids self-triggering). Real
  open-mic barge-in with acoustic echo cancellation is **Phase 3**.
- **Wake word (Phase 3):** Porcupine — "Jarvis" is a built-in free keyword (no custom-keyword plan needed).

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
- **Destructive actions always confirm** (delete, overwrite, send/publish, purchase,
  `git push`, shell `rm`, configurable denylist) — via **visual button + spoken prompt**.
  **Never voice-only** for destructive actions (a misheard "yes" is the nightmare case).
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
`--content-max:900px`, sidebar 250px fixed, default window 860×640 (`main.js`), drawers `max-height`
52vh (settings) / 56vh (memory).

**Motion** — 120–180ms for control feedback, 250ms for state pills; `ease-out` for entrances. If motion
grows, promote to `--ease-*` cubic-bezier tokens. Everything sits behind `prefers-reduced-motion` (10.4).

### 10.2 Layout, spacing & responsiveness

- **Frame:** fixed 250px sidebar + fluid main column; header and control bar are full-width bands.
- **Readable column (load-bearing on wide/maximized windows):** chat, controls, and drawer rows are
  capped to `--content-max` and centered — `padding-inline: max(base, calc((100% - var(--content-max))/2))`
  on `#chat`/`#controls`, `max-width` + centering on `.settings > *`/`.memdrawer > *`. Without this,
  `.msg{max-width:74%}` fans bubbles to both edges. The cap collapses to the base inset below ~900px, so
  the 860px default is unchanged. **Do** keep new full-width regions inside this column.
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
- **Gestalt:** group with **common region** (cards/drawers: `.settings`, `.memdrawer`, `.sess`,
  `.chk.risky`) and **proximity** (the 4px spacing scale). Related control + button share one `.inline`
  row.
- **Progressive disclosure:** the primary surface stays calm — chat + one CTA. Config hides behind the
  **gear** (`#settings`), memory behind the **🧠 drawer** (`#memory`), past chats in the collapsible
  sidebar. Advanced/rare controls (models, effort, vision) live in the drawer, not the main view.

### 10.4 Motion, micro-interactions & system feedback

- **Transitions:** `all .12–.25s` on hover/focus/active; bubble entrance `@keyframes rise` (.18s);
  speaking state `@keyframes pulse` (1s, the only looping animation). **Reduced motion:** a
  `@media (prefers-reduced-motion:reduce)` block neutralizes all animations/transitions — **required**;
  any new animation must be covered by it.
- **Micro-interactions (shipped):** copy chip `⧉ → ✓` on click; model **Set** button lights up while an
  edit is unsaved → flashes "Saved ✓"; state pill pulses while speaking; orb reacts on input.
- **System feedback = inline + ambient + spoken, not toasts.** Action/turn outcomes render as centered
  `.msg.system` lines keyed by status (`done`/`error`/`stopped`/`canceled`/`killed`/`preview` via
  `addSystem(text, kind)`); live status shows in the state pill + orb; destructive results are also
  **spoken**. **We do not use skeleton screens** — the loading model is **token streaming**
  (`assistant_delta`) + orb "thinking"/"speaking" state (see 10.9). Connection issues surface as
  `.conn.off "offline"`; the overlay auto-reconnects (~1s).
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
| `.statepill` | idle | — | — | listening / thinking / speaking(pulse) / paused | color **+ text label** |
| `.cap` | — | — | — | `.on` (accent) / `.off` (red) | ⚠ **on/off is color-alone — add a glyph** |
| `.msg` | user / assistant / system | shows `.copy` | — | — | text selectable |
| `.sess` | rest | bg | ⚠ not focusable | `.active` (accent bar) | `.sess-del` on hover |

**Page-level states:** **Empty/day-one** (`#empty` — orb + "Click *Start listening* … and just talk",
the onboarding CTA) · **Ideal** (populated chat, centered column) · **Viewing past** (read-only banner +
Resume) · **Disconnected** (`.conn.off`, auto-reconnect) · **Consent** (confirm modal, 10.11) ·
**Partial** (missing avatar/title → session falls back to first line / "Earlier conversation"). New
screens must define all of these before they're "done."

### 10.6 Accessibility (WCAG AA baseline)

- **Contrast:** all text tokens meet AA — `--ink` ~15:1, `--ink-soft` ~6.3:1, `--ink-faint` ~5.4:1
  (the floor), accent/warn on their backgrounds ≥4.5:1. **Don't** use `--ink-faint` on tinted
  backgrounds without re-checking.
- **Never color alone:** pair color with text/glyph. Met by state pill (label), conn (text), system
  errors (`error:` prefix). **Open gap:** `.cap` on/off is color-only — add a ✓/○ glyph.
- **Keyboard:** `:focus-visible` accent ring on all buttons/inputs/checkboxes; tab order follows DOM.
  **Open gap:** `.sess` rows are `<div onclick>` — not focusable/operable; a real fix needs
  `tabindex="0"` + Enter/Space handlers (+ modal focus trap for `#confirm`).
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
  misheard "yes" is the nightmare case). Buttons are "Deny / Allow", not "OK/Cancel".
- **Live action feed:** narrate every action in plain language, always — it's both the safety surface
  and what makes autonomy feel trustworthy rather than creepy.

### 10.12 Governance — keeping this from drifting

- **Tokens live in `app.css :root`; this section documents them.** Change tokens there, then update
  10.1. Target a **two-tier** system as it grows: *primitives* (raw hex) → *semantic* (e.g.
  `--bg-brand`, `--text-danger`) → optional *component* tokens. Migrate the current one-off alpha hexes
  (`#1b3fa014`, `#8fb4ff55`, `#d6435b10/12/14/40`, `#16358a`) into named tokens.
- **Behavior-first:** fix agent behavior in `skills/*.md` before code (they hot-reload); fix look/layout
  in `app.css` (it reloads on overlay restart). Keep this §10 and §0 in sync via the code-truth grep.
- **Do / Don't (quick gate for any UI change):** ✅ pull from the token scales · one primary action per
  surface · every state in the 10.5 matrix · `:focus-visible` + reduced-motion on anything new · content
  inside `--content-max`. ❌ new hues or full-color emoji · color-alone meaning · voice-only destructive
  confirms · truncating spoken answers · `width:100%` controls that wrap CTAs · skeletons/spinner theater.

## 11. Data & storage
Local **sqlite** (`data/projectxy.sqlite`, WAL): `sessions` (id, started_at, title) and `turns`
(id, ts, session_id, role, text) for browsable chat history; `actions` for the action log; and
(planned, §12) `mem_facts` / `mem_skills` / `mem_lessons` + a `turns_fts` FTS5 index for recall.
User config/preferences and the denylist also live here. No cloud storage. Screenshots are
transient (sent to the vision helper, not persisted by default).

## 12. Memory system (Hermes-inspired) — SHIPPED 2026-07-05 (see §0 for as-built)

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
