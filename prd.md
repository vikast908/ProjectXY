# PRD — ProjectXY ("Jarvis" Voice + Screen Overlay Agent)

> **Doc set (read in order):** `prd.md` (this — *what & why*) → `design.md` (*how it works & looks*) → `plan.md` (*build order & how to start*). All three are self-contained; an implementing agent should read all three before writing code.

---

## 1. Summary

A personal, always-on desktop agent you **talk to and that talks back**. It lives as a
transparent, always-on-top overlay (a small ambient orb), can **expand to take over the
screen** when it needs to show something, **sees what's on your screen**, answers by voice,
and — in a later phase — **controls the machine** (clicks, types, opens apps, runs commands).
It runs continuously or can be **paused/resumed**.

Target platform: **Windows 11**. Single-user, personal tool (not multi-tenant, not a product for others).

## 2. Problem & who it's for

A developer constantly context-switches to ask questions about what's on screen (errors,
docs, configs) and to do repetitive desktop chores. ProjectXY removes the switch: ask out
loud, get a spoken answer grounded in your actual screen, and optionally have it act.

**User:** the author, a developer, on a personal Windows machine.

## 3. Goals / Non-goals

**Goals**
- Hands-free, low-friction, screen-aware Q&A by voice.
- A calm, always-present overlay that never gets in the way.
- Optional supervised desktop automation for narrow, repeated tasks.
- Continuous or paused operation, fully under user control.
- **Improves over time**: learns facts, skills, and lessons from its own tasks so mistakes aren't repeated (Phase 3, see `design.md` §12).

**Non-goals**
- Not a general "assistant for everything"; not a chatbot UI.
- Not multi-user, not a shipped product, not a cloud service.
- Not reliable unattended automation (see NFR-Safety; automation is *supervised*).

## 4. Users & primary use cases (phased)

- **Phase 1 — Screen-aware voice copilot (primary value):**
  "What's this error?", "Summarize this page", "What does this config do?" → spoken answer
  grounded in the current screen. Read-mostly.
- **Phase 2 — Scoped desktop automation (higher risk):**
  "Open my calendar and find a slot Thursday", "Rename these files", "Run the build."
  Mostly autonomous, with safety rails.

## 5. Functional requirements

| ID | Requirement |
|---|---|
| FR-1 | User can activate the agent by **push-to-talk** and a **"Jarvis" wake word**. ✅ *(Both shipped: transcript wake phrase + an acoustic openWakeWord tap that also interrupts during TTS playback — design §0 2026-07-07.)* |
| FR-2 | Agent transcribes user speech (local STT) and responds **by voice** (local TTS). |
| FR-3 | Agent can **capture and understand the current screen** on demand (screenshot + accessibility tree + OCR). |
| FR-4 | Agent answers questions grounded in screen content. |
| FR-5 | Agent can **pause** (mic muted, not listening) and **resume**, via hotkey, tray, and voice. |
| FR-6 | Overlay shows agent **state** at a glance and can **expand ("take over")** to display rich answers, then dismiss. |
| FR-7 | (Phase 2) Agent can perform desktop actions: click, type, key-press, scroll, open app, run shell — via tool calls. |
| FR-8 | (Phase 2) A **global kill hotkey** instantly aborts all actions and the agent loop. |
| FR-9 | (Phase 2) **Destructive actions require explicit confirmation** (visual + spoken), even in autonomous mode. With the open mic, the spoken "…Say yes or no." prompt can be answered by voice (`_confirm_from_audio`); "no" wins; echo-suspect / ambiguous transcripts are ignored; panel buttons + 120s deny-timeout are always the authoritative path. |
| FR-10 | Agent can **interrupt itself** when the user starts speaking (barge-in; v1 via mic-gating during playback). |
| FR-11 | Conversation history is persisted locally (sqlite) as **browsable sessions** (view / resume / delete / search); an **action log** is also persisted. |
| FR-12 | The user can **copy** any chat message's text from the panel. |
| FR-13 | Spoken replies are **cleaned for speech** (markdown/formatting symbols never read aloud) and are a **concise, model-generated summary** (1-3 sentences, offering details if more) — a voice assistant summarizes intelligently; it does NOT truncate and tell the user to "read the screen" (they may have no panel open). |
| FR-14 | ✅ The agent maintains a **learning memory** — semantic facts, episodic sessions, procedural skills, and task/action **lessons** — recalled into each turn and updated in the background, so it improves over time and **avoids repeating mistakes**. It learns from failed/canceled turns and corrections, **consolidates** facts (updates/supersedes rather than piling up duplicates), enriches items with keywords for paraphrase-robust recall, injects a matching lesson **at action time**, and periodically re-synthesizes a user profile. On/off toggle; viewable/editable in the Memory panel. |
| FR-15 | The agent controls the **browser directly** (Chrome via CDP — tabs, read, click, type, navigate) and follows per-task **skills** (`skills/*.md`, hot-reloadable) that encode the reliable actuator for each job (browser → shell/shortcuts → UIA click → vision). |
| FR-16 | Every turn is written to a **machine-readable trace** (`data/trace.jsonl`) with full transcript, tool calls + results, and errors, for after-the-fact debugging. |
| FR-17 | The user can **run the agent in the background** (hide the overlay; voice + hotkeys stay live) and **turn it off** (stop core + overlay), from the tray and the panel. |
| FR-18 | A task stays **inside its context**: once the agent takes a **mutating** browser action (open/click/type), it uses only browser tools for the rest of that turn — it must not type/click into other apps or open desktop apps (no cross-context leakage). Read-only browser inspection does not lock the desktop. |
| FR-19 | Spoken output is **customizable** — selectable backend (**OpenRouter Fish Audio** default, optional separately installed local **Kokoro** with US/UK/Hindi voices, or Windows **SAPI**), **voice**, **speed**, and **audio effects** (deep, chipmunk, echo, reverb, robot, telephone, drama, horror, radio, whisper); chosen in the panel, persisted, with a live preview. |
| FR-20 | (Optional) The agent can route turns to a locally-installed **Hermes Agent** brain over ACP instead of the built-in loop — with ProjectXY's Windows actuators exposed to Hermes via MCP, and Hermes's action-approval requests surfaced through the same visual+spoken confirm (FR-9). Opt-in toggle; the built-in loop stays the default and is unchanged. |
| ~~FR-21~~ | *(Updated 2026-12-26; previously reverted 2026-07-06.)* Pluggable isolated GPU workers were reverted. Current defaults use **OpenRouter Fish Audio** for STT and TTS; **local faster-whisper** (GPU/CPU) and separately installed **local Kokoro** / Windows **SAPI** remain selectable in Settings. |
| ~~FR-22~~ | *(Removed 2026-07-06.)* Voice cloning is gone (it was tied to the removed TTS engine). |
| FR-23 | The ambient **orb is customizable** — a library of switchable designs and a **user-chosen orb color** (or "auto", state-reactive). Chosen in the panel, persisted. |
| FR-24 | ✅ **Attention gate / wake word.** In `"smart"` mode the open mic only answers speech addressed to the agent — a wake phrase (`config.WAKE_PHRASES`: "jarvis" / "hey jarvis" / variants; word-boundary matched) or any utterance inside an active conversation window (`ATTENTION_WINDOW_S=75s`, reset by every addressed turn / end of speech / PTT / barge-in). Unaddressed speech is traced and shown as a faint panel toast, never sent to the LLM. Modes: `smart` (default) / `always`; persisted in `ui_prefs.json`; WS `set_attention`. PTT and typed input are always addressed. |
| FR-25 | ✅ **Production feedback layer.** Earcons (`core/audio/earcons.py`, `tts.chime()`, flag `EARCONS`): numpy-synthesized cues — listen / off / ack / error / ready — routed through the TTS audio queue (`put_nowait`) so they never block or fight speech. Errors are translated to one human sentence before speaking (`_friendly_error`); raw error strings are never spoken. Progress narration (`_progress_narrator`, `PROGRESS_SPEECH_S=12s`) speaks "Still working…" during long silent turns. Ready signal: WS `{type:"ready"}` + ready chime after models warm. |
| FR-26 | ✅ **Self-healing ops.** `scripts/supervisor.ps1` runs the authenticated health probe (`scripts/core_health.py`, using `data/core-endpoint.json`) every 20s; 2 consecutive failures → relaunches core + overlay (matching only this profile's verified `core.main` PID and Electron binary); logs to `data/supervisor.log`; registered at logon by `install_autostart.ps1`. A `data/.maintenance` marker prevents the supervisor from fighting intentional stops (written by "Turn off" / `restart_and_update.ps1`; removed by `run.ps1`). Mic hot-swap recovery (`MIC_RECOVER`, `MIC_RECOVER_INTERVAL_S=2s`) reopens the input stream on headset unplug and announces "Microphone is back." Audio ducking (`core/audio/ducking.py`, pycaw, `DUCK_OTHERS`, `DUCK_FACTOR=0.3`) lowers other apps' volume while the assistant speaks. Single-instance guard exits loudly on a duplicate bind. Atomic config writes (`config.save_json`, temp+`os.replace`). |

## 6. Non-functional requirements

- **NFR-Latency:** No single latency target — **three budgets** (see `design.md` §Latency):
  chat turn ~1–2.5s to first audio; vision turn ~3–8s; action step multi-second. The UI must
  **acknowledge input instantly** to mask round-trip latency.
- **NFR-Privacy:** By default, **OpenRouter Fish Audio is used for STT and TTS**, so captured
  speech may be sent to OpenRouter before wake-word filtering unless the user selects local speech
  (`faster-whisper` for STT; separately installed `Kokoro` or Windows SAPI for TTS). The UI
  discloses the active speech route and asks for consent before opening the mic on cloud STT.
  **Screen content (screenshots/text) goes to OpenRouter/DeepSeek** when perception runs — user
  must be able to see when mic/screen is active. Run on a **personal machine**, not a work-managed
  device. Default local trace logs omit raw transcripts and tool payloads. **If optional Langfuse
  tracing is enabled** (off by default; see NFR-Observability), transcripts + screen descriptions
  are also sent to the configured Langfuse instance — a deliberate opt-in, gated on the user's own keys.
- **NFR-Safety:** Autonomy is bounded — kill hotkey (always), a spoken **"stop"/"cancel"** that aborts
  a running task (2026-07-06), desktop control **off by default** on new profiles, destructive-action
  confirmation *(default `ask` permission mode on new profiles; `allow` runs without a prompt, guarded
  by the kill switch, spoken "stop", and `ask_user` — Settings → Permissions)*, a shadow/preview
  period with explicit Cancel before trusting full autonomy, and a full action log.
- **NFR-Cost:** Model is cheap ($0.09/$0.18 per 1M; caching cuts 60–80%), but **image tokens
  and re-sent history compound** — perception is on-demand and history is pruned (see `design.md`).
- **NFR-Reliability:** Screen perception must **degrade gracefully** — if the model turns out
  text-only, the accessibility-tree/OCR path keeps screen-awareness working.
- **NFR-Platform:** Windows 11; a **GPU is recommended** for acceptable local STT/TTS latency.
- **NFR-Observability:** LLM behaviour must be inspectable after the fact. `data/trace.jsonl`
  (local, always on) is the primary record; **optional Langfuse tracing** (off by default, opt-in
  via keys — `design.md` §0 2026-07-06) adds cloud dashboards for cost/latency/token trends and
  grouped sessions, plus **LLM-as-judge evaluations** (Helpfulness / Answer Relevance / Voice
  Conciseness / Toxicity) scored on every final answer. Tracing must **degrade to a no-op** when
  disabled and **never gate startup or break a turn** if the tracing backend is unreachable.

## 7. Acceptance criteria (per phase)

- **Phase 0 done when:** OpenRouter smoke-test passes (model responds, tool-calling works,
  image input works *or* is confirmed unsupported), overlay shows/hides and is click-through,
  Python↔Electron WebSocket carries state, kill hotkey stops the process.
- **Phase 1 done when:** push-to-talk → spoken answer works end-to-end; "what's this error?"
  on a visible error returns a correct spoken answer; pause/resume works; overlay expands to
  show a rich answer and dismisses.
- **Phase 2 done when:** agent completes a scripted multi-step task (e.g. open app → do X)
  under shadow-mode preview; kill hotkey aborts mid-task; a destructive action prompts and
  waits for confirmation.

## 8. Out of scope (v1)
- Cross-platform (macOS/Linux), multi-user, installer/distribution, mobile, cloud sync.

## 9. Key assumptions & risks
- **A1 (RESOLVED via P0.1 smoke-test):** `deepseek/deepseek-v4-flash` — text ✅, tool/function
  calling ✅, **image input ❌** (404 "No endpoints found that support image input"). Screen
  perception therefore uses the **UIA tree + OCR text** path (design §5), not screenshots;
  vision is off by default. Revisit only if switching to a vision-capable model.
- **R1:** Autonomous control via a general model is slow and error-prone → mitigated by
  supervision (shadow mode, confirmations, kill switch). Framed as *supervised* automation.
- **R2:** Accessibility-tree coverage is uneven across apps → vision + OCR fallback.
- **R3:** True barge-in (open mic during TTS) is hard → v1 uses mic-gating; real AEC is Phase 3.
