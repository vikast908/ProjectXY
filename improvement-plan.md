# ProjectXY improvement plan

Source review of commit `ecb92b4` on 26 December 2026. This is a proposal. The examples below describe intended behavior. No live microphone, desktop actions, provider calls or performance measurements were used for this review.

## Product direction

Keep the small, text-free orb, the Tau panel, local SQLite history and the choice of built-in or Hermes reasoning. Make four questions easy to answer even when the panel is closed. Is the mic open? Where is my data going? What is Jarvis about to do? Did it stop?

Give the orb three jobs. It signals availability, shows mic activity and opens the panel. The panel owns details and decisions. The tray keeps essential controls reachable when both windows are hidden. Preserve click to talk, right-click for the panel and the current shortcuts.

## What warrants a change

| Priority | Evidence at the reviewed commit | Consequence and proposed change |
|---|---|---|
| P0 | [Privacy requirement](prd.md#L84), [speech input](core/config.py#L98), [output](core/config.py#L172), [attention check](core/main.py#L888) | Both speech defaults use OpenRouter. A captured utterance can go to cloud transcription before the wake phrase is checked. Correct the local-only promise immediately. Before opening the mic, show the effective route and offer an explicit local speech choice. |
| P0 | [Connection setup](core/main.py#L153), [command dispatch](core/main.py#L401), [panel](overlay/renderer/app.js#L30), [orb](overlay/renderer/orb.js#L708) | Both windows connect separately to a hardcoded port. The core sends history before authenticating a client and processes controls on the same channel. Authenticate before sending data, scope each client and use one configurable endpoint. |
| P0 | [Defaults](core/main.py#L101), [policy](core/config.py#L94), [desktop](core/actions/permissions.py#L69), [browser](core/brain/tools.py#L275), [Hermes](core/brain/hermes_acp.py#L214), [MCP](core/mcp_actuators.py#L1) | Desktop control starts enabled. In the default allow mode, a destructive desktop action skips the preview branch. Browser mutations, clipboard calls, ACP permission requests and separate MCP tools have different paths. Apply a common policy before every supported side effect and expose any unmanaged capabilities. |
| P0 | [Preview and confirmation](core/main.py#L1214), [duration](core/main.py#L23), [activity](overlay/renderer/app.js#L202), [dialog](overlay/renderer/app.js#L467) | The core offers 0.8 seconds to cancel a preview. The panel logs it as activity without a Cancel control. Voice resolution and expiry lack a matching dialog-close event. Give each decision an ID, deadline and terminal event. |
| P0 | [Stop](core/main.py#L859), [held speech](core/main.py#L946), [worker execution](core/actions/permissions.py#L90) | Stop cancels the turn task but leaves the held-utterance timer intact. A later callback can start another turn. Canceling an await also cannot undo a worker's external effect. Invalidate pending input and distinguish stopped, completed and outcome unknown. |
| P0 | [History view](overlay/renderer/app.js#L318), [send](overlay/renderer/app.js#L497), [session switch](core/main.py#L490), [write path](core/main.py#L1266) | Viewing a past conversation leaves Send active while new messages are hidden from that view. An in-flight reply can also encounter a changed session ID. Bind a turn to its original chat and require Resume to write to a past chat. |
| P1 | [Preferences](core/main.py#L229), [model changes](core/main.py#L434), [profile](overlay/renderer/app.js#L553), [model UI](overlay/renderer/app.js#L618) | The panel can show Saved after a failed send. Model changes are runtime-only. Separate applied, persisted and rejected, and keep unsaved drafts. |
| P1 | [Memory tools](core/brain/tools.py#L189), [explicit writes](core/brain/tools.py#L369), [session storage](core/main.py#L980), [traces](core/trace.py#L24) | Disabling recall and auto-learning still leaves history, traces and explicit memory tools. Explain each control and enforce the selected scope in the core. |
| P1 | [Live test](scripts/test_e2e.py#L1), [previous contamination](roadmap.md#L6) | Tests have previously written synthetic memories into real data. Isolate the harness before expanding end-to-end coverage. |

## First release walkthrough

1. On a clean install the panel opens to a usable composer. A compact status line reads “Mic off · Cloud speech · Desktop control off”. Missing voice dependencies leave typing available when the brain is ready.
2. The first Listen action explains that captured speech may be sent for transcription before “Jarvis” is recognized. Offer “Use cloud speech”, “Set up local speech” and “Cancel”. Remember the choice for that route. Local speech still permits a cloud brain, which gets its own label.
3. A spoken request becomes one transcript and one activity group. A screen read shows “Reading screen” and identifies any remote vision processing. A proposed change shows the target and effect with a visible way to decline.
4. Stop immediately silences playback and prevents further dispatch. If a click or command has already been handed off, show “Stopped further steps · Checking last action”. Keep the outcome visible even if the user opens another chat.
5. Reopening the panel after a connection loss restores the active turn, mic state and unresolved decisions. Preserve an independently viewed past session and any draft. Never automatically repeat an action whose result is unknown.

## Interaction specification

Each row is a proposed acceptance test. Run applicable cases with the panel open, hidden and reconnecting. Check keyboard, pointer and spoken routes against the same outcome.

| Surface or trigger | Expected feedback | Failure, reversal or edge case |
|---|---|---|
| Startup and warm-up | Show Connecting, then capability readiness in the header. Keep the empty-state suggestions available. | A missing model gets a specific setup link. A ready event must never create a chat step or hide the empty state. |
| Orb hover, press and click | Fine-pointer hover only. Immediate press response, then a distinct pending indicator until the mic actually opens. | Offline press reveals connection help. A rapid second click cannot accidentally toggle twice. |
| Orb drag | Preserve the existing 5 px threshold. Capture the pointer, move with it and save only the final clamped position. | Release outside, lost capture, display unplug or DPI change leaves the orb reachable and never sends Talk. |
| Orb state and custom hue | Preserve the chosen color. Use a ring or distinct silhouette for mic open, pending approval and disconnected states. | Keep these cues in reduced motion, high contrast and every shader. No color-only warnings. |
| Tray, shortcuts and window close | Indicate whether the mic is open. Close hides the panel. Hide overlay keeps background behavior explicit. | Surface shortcut registration failures. Stop works with a hidden or crashed renderer. Turn off waits for core acknowledgement or explains failure. |
| Mic on, mute and pause | Display the actual input device, recognition route and listening state. Pause stops capture, playback and pending speech. Resume returns to armed with mic off. | Do not report listening during device loss. Recovery respects a mute or pause made during reconnection. |
| Wake phrase and ignored speech | Explain the follow-up window. Default to a discreet “Waiting for Jarvis” hint outside it. | Do not echo bystander speech in a toast or ordinary diagnostic log. Make detailed transcript debugging opt-in. |
| Barge-in, spoken Stop and hotkey | Use the same interruption logic. Distinguish Stop task from Mute mic. Keep Stop reachable during transcription, tool work and audio synthesis. | Ignore late audio, tokens and delayed approvals. Report work already committed separately. |
| Typed input and suggestions | Use one send path. Enter sends, Shift+Enter inserts a newline, IME composition never sends. Show pending immediately and clear on acceptance. | Keep rejected text, offer Retry and guard double submission. While busy, make “Stop and send” explicit. |
| Streaming and final answer | One bubble per turn. Preserve selection and scroll position. Offer Jump to latest when reading above the bottom. | Render a final answer even without deltas. Reconcile partial text with the final result. Label interrupted text and never duplicate it after reconnect. |
| Copy and message actions | Reveal on hover or focus. Announce Copied on success. | A failed copy offers selection. Repeated clicks restart one feedback timer. |
| Activity details | Count action IDs, update each row in place and expose expanded state to assistive tech. | Distinguish denied, canceled, failed, unknown and completed. A canceled action never gets a success checkmark. |
| Preview | Show target, effect, remaining time and Cancel step. Start the grace period after the notice is visible. | If the notice cannot be shown, hold for a decision or cancel. Risky actions require an explicit decision under Ask. |
| Confirmation | Make background content inert. Focus Deny, allow Escape to deny, show one scoped decision and restore prior focus. | Voice, click, timeout and Stop settle the same request once. Discard delayed speech intended for an earlier prompt. Keep actions visible for long command text. |
| Search and sidebar | Show title matches immediately and indicate content search in progress. Show a matching snippet and jump to the matching message. | Clear stale matches on every edit. Ignore out-of-order responses. Preserve focused row and scroll through list refresh. Separate Open and Delete buttons. |
| New, resume and delete chat | Replace the historic composer with Resume and Back to current. Keep global Stop accessible. Preserve per-chat drafts. | Block switching the live destination during a turn until it finishes or is stopped. On deletion close the stale view and focus a surviving row. |
| Settings and navigation | Group daily controls first and tuck provider details into Advanced. Track the visible section as it scrolls. Restore focus on exit. | Preserve dirty fields on refresh. Show Applying, Saved, Applied until restart or Retry according to the core result. |
| Voice, device and orb pickers | Separate engine choice from hardware choice. Offer a short interruptible voice sample and live local color preview. | Stop the old sample on change. Save color on commit. Explain unavailable devices and request consent before moving local audio to a cloud route. |
| Memory and profile | Distinguish history, learning, explicit memories, generated skills and diagnostic retention. Show source and date where recorded. | Confirm permanent forget or implement undo. Explain what survives chat deletion. A late refresh cannot erase a profile draft. |
| Offline and retry | Show Reconnecting and last confirmed state as stale. Allow drafting and local window controls. | No success flashes, stale approvals or automatic command replays. Reconcile uncertain sends using request IDs. |

### Motion review

| Before | After | Why |
|---|---|---|
| [Sidebar animates margin](overlay/renderer/app.css#L95) | Snap the wide layout. On compact panels use a transform-based overlay drawer with a 200 ms ease-out entrance. | Avoid reflowing chat text throughout a resize. |
| [Messages rise](overlay/renderer/app.css#L184) and [empty content replays](overlay/renderer/app.css#L274) | Insert keyboard sends and restored content instantly. Reserve motion for state changes that need explanation. | Frequent actions stay immediate. |
| [Status label waits for a timer](overlay/renderer/app.js#L111) | Set status text and semantics immediately. Transition the decorative indicator separately. | Fast state changes cannot leave the old word beside the new color. |
| [Chip hover](overlay/renderer/app.css#L297) and [press rules](overlay/renderer/app.css#L553) | Gate movement on hover capability and fine pointer. Keep pointer press scale at 0.97, with 160 ms press and 100 ms release. | Touch and keyboard get appropriate feedback. |
| [Forced smooth scroll](overlay/renderer/app.js#L565), [continuous shader](overlay/renderer/orb.js#L669) and [CSS reduction](overlay/renderer/app.css#L571) | Honor reduced motion in JS and CSS. Use instant navigation, static state cues and opacity changes. Preserve the existing hidden-window rendering pause. | CSS alone cannot govern WebGL or explicit JS scrolling. |

**Verdict — fix before adding motion.** Prioritize immediate status, interruption and accessible focus. Verify at 680 × 480, 980 × 680 and Windows 125–200% scaling. Test with keyboard only, Narrator, reduced motion and rapid reversals. Check all 14 designs with fixed and automatic hue.

## Architecture and backend

Keep Python, Electron, SQLite and the existing WebSocket transport. Extract behavior as each flow changes. The current [Python coordinator](core/main.py), [panel renderer](overlay/renderer/app.js) and [orb renderer](overlay/renderer/orb.js) remain entry points during migration.

| Proposed owner | Interface and responsibility | First test |
|---|---|---|
| Electron main and preload | One authenticated core connection. Validate IPC callers and expose separate panel and orb operations. Main handles global Stop, tray and shutdown. Send the orb only state, mic level and appearance. | Kill the orb renderer during playback. The hotkey still reaches the core. |
| Core gateway | Versioned, validated commands. Authenticate before any snapshot, restrict origins and bind locally by default. Provision a per-install credential through user-protected storage for the independently launched core and Electron main. Keep secrets out of renderers and logs. | An unrecognized client receives no history and cannot change settings. A configured nondefault port works for launch, health and reconnect. |
| Turn coordinator | Own a turn ID, immutable destination session, brain choice, cancellation token, timers and pending decisions. Serialize replacement and cleanup. Recheck current permissions at dispatch. | Stop during held audio, start another chat, then finish the old worker. No new speech, action or cross-chat write. |
| Speech | Own capture, transcription, output queue, earcons and ducking. Report requested and effective routes, device health and actual playback. Carry turn identity through callbacks. | Unplug a headset, mute, reconnect and return a delayed cloud response. No automatic unmute or stale playback. |
| Action policy | Classify observation, mutation and destructive effects across desktop, browser, clipboard and Hermes. Decide deny, ask, preview or run. Check scope again immediately before execution. | Run the same permit, deny, timeout and revocation cases through each supported adapter with fake actuators. |
| Session and memory storage | Write by explicit session ID. Separate persisted history, prompt context and learning. Page older turns, preserve scroll anchors and make search return stable turn IDs. | Switching chats cannot move a result. Verify history, search index, learned facts and logs separately after deletion. |
| Settings | Validate changes, distinguish runtime from durable scope, persist atomically and return the effective value or a field error. | A failed disk write leaves the previous preference intact and the draft editable. |
| Panel state and views | One state reducer for transport, capabilities, active turn, mic, playback and pending decisions. Keep navigation, scroll and drafts local. Render chat, activity, settings and memory independently. | Replay the same event fixture after reconnect. No duplicate bubble, resurrected dialog or lost draft. |

### Protocol rules

- A command has a request ID. Acknowledgement means accepted or rejected, separate from completion. A repeated ID returns its known outcome. Never infer delivery from a socket write.
- Events carry a core instance ID and sequence number, plus session, turn, action and decision IDs where applicable. The core owns deadlines. A restart invalidates decisions from the old instance.
- On connect, send one scoped snapshot with readiness, effective configuration, mic, playback, active work, partial answer and outstanding decisions. Reconcile any sequence gap before accepting more input. Return history queries and searches only to the requester.
- Low-priority mic levels may be coalesced. Ordered state and completion events must survive a slow renderer. Cap outbound buffers and resync slow clients. Batch streamed text updates per animation frame and flush on completion.
- Store a small record of accepted side-effecting requests before dispatch. After a crash, show unknown until verified. Never automatically replay a click, shell command or message send.

### Decisions to settle during implementation

Recommended defaults for a new profile are desktop control off and risky actions set to Ask. Preserve explicit existing choices and explain legacy defaults once. Treat the cloud speech choice independently from desktop access. Fail closed if a local-only route is unavailable. For an unattended preview, prefer cancel over silent execution.

Hermes maintains its own conversation context. On New chat or Resume, create or restore a matching ACP session, or clearly label a fresh context. Inventory which Hermes tools the app can actually govern. Disable unsupported mutations in restricted mode until they can honor the same policy. Keep read-only functionality available where possible.

## Delivery sequence

Each row is a release milestone, not a single pull request. Ship narrow changes with their tests. Estimates are planning ranges for one engineer familiar with this codebase. They exclude new providers, packaging and large upstream Hermes changes.

| Order | Scope | Exit condition | Effort |
|---|---|---|---|
| 0 · Establish facts | Correct README, PRD and setup notes. Add scratch data, preferences, skills, trace paths, a separate port, fake providers and fake desktop tools. Disable external telemetry in tests. | Test runs leave production files untouched. Record current latency and idle resource baselines. | 2–3 days |
| 1 · Control and privacy | Add speech disclosure and route selection, remove raw transcript/tool payloads from default diagnostics, fix Stop and held audio, and add a real preview/decision lifecycle. | No capture before the selected route is accepted. Deny, expiry, disconnection and Stop prevent pending dispatch. | 4–7 days |
| 2 · Connection and authority | Introduce the gateway and Electron main connection, update scripts and health checks, then centralize policy across adapters. | Only authorized clients receive scoped data. Reconnect, hidden-window Stop and policy tests pass with both brains. | 5–9 days |
| 3 · Chat integrity | Bind turns to sessions, handle final-only responses, protect historical views, add acknowledged sends and settings, fix memory scope and search races. | No wrong-chat writes, false saves, duplicate submissions or lost drafts in deterministic fault tests. | 4–7 days |
| 4 · Interaction polish | Apply the interaction matrix to the panel, tray, orb, settings and memory. Finish compact layout, focus, reduced motion and device recovery. | Pass the Windows interaction checks and verify all visual states with actual captures. | 4–6 days |
| 5 · Measure and release | Profile voice latency, streaming, OCR, database work and shader cost. Fix measured bottlenecks. Run isolated browser, deny-path, context and Hermes regressions. | Publish baseline versus candidate results, remaining limitations and rollback instructions. | 3–5 days |

**Total estimate — 22–37 engineering days.** Re-estimate after milestone 0 and the Hermes capability inventory. Keep schema changes additive, back up the scratch migration fixture, test restoration and release matched core/overlay versions. Refuse incompatible control connections with an actionable update message.

### Measurement and release checks

- Record p50 and p95 by speech route, brain and task type. Measure end of speech to transcript, first text, first audible sample, first action and final result. Compare with the [existing product budgets](prd.md#L81) of roughly 1–2.5 seconds for chat and 3–8 seconds for vision. Report warm and cold starts separately.
- Proposed local targets are visible input feedback within 100 ms and local playback silence within 200 ms of Stop at p95. Measure spoken Stop from recognition separately from the time required to recognize it. Track dropped frames, idle CPU/GPU and memory over a full work session.
- Exercise socket loss before acknowledgement, after dispatch and during streaming. Inject out-of-order events, provider timeout, rate limiting, disk failure, unavailable GPU, stuck worker and stale approval. Assert exactly one terminal result per accepted turn.
- Keep deterministic tests offline. Run opt-in live trials only with scratch profiles and harmless targets. Fix the GiB verifier described in the roadmap before counting failures. Record provider availability separately from product failures.
- Prefer a lightweight application heartbeat over the [current TCP probe](scripts/supervisor.ps1#L25). Identify the ProjectXY instance specifically. Verify intentional shutdown, restart backoff and recovery with another Electron app open.

## First implementation slice

Start with isolated test storage and a regression for **Stop during a mid-sentence pause**. Hold a partial utterance, request Stop, advance beyond the hold deadline and assert zero brain calls, audio playback, tool calls and history writes. Repeat for Pause and mic-off, then accept a fresh user request. In the same release, correct the speech privacy wording and expose the current route. This gives users a verifiable improvement before the larger connection migration.

Defer new orb designs, Gmail actions, extra speech engines, a renderer framework migration and GPU OCR changes until the control and reliability checks pass.

## Implementation status — 2026-12-26

Offline-verifiable P0/P1/UI items from this plan have been implemented and verified without touching production `data/`:

- **Completed:** isolated test harness (`tests/test_controls.py`, `tests/test_panel.py`, `scripts/scratch_core.py`, `scripts/test_bridge.py`), authenticated single-connection gateway (`core/gateway.py`, `overlay/core-connection.js`, `scripts/core_health.py`), OpenRouter Fish Audio disclosure + cloud STT consent gate, default desktop control off + `ask` mode, default trace/action redaction, Stop/Pause/mic-off held-audio cancellation + `on_kill()` preserving `PAUSED`/`OFF`, in-flow Cancel preview banner with visible ack + disconnect fail-closed, consistent `actionId` + `"unknown"` cancel status across desktop & browser, session/turn-bound `_start_turn()` cleanup, Hermes `_turn_id` + `toolCallId` isolation + gated MCP servers, atomic preference rollback + resync (`core/preferences.py`), durable request-ID deduplication, memory-off tool enforcement, FTS5 token quoting, read-only past-chat view with slim `Stop` bar, compact `680×480` & 125–200% DPI visual fixes, Settings scroll-spy, sidebar focus/scroll preservation, confirm focus trap & `priorFocus` fallback, and non-color-only Orb cues with reduced-motion snapping and drag-blur cleanup.
- **Verified offline:** `41` unit/Playwright tests passing in `~7.1s`; `scripts/test_bridge.py` passed; `node --check` passed on all 4 JS entry files; PowerShell parser returned `0` errors on `supervisor.ps1` and `restart_and_update.ps1`; `0` WebGL errors across all 14 orb shaders; visual PNG captures inspected at `980×680` and `680×480` (1.25×, 1.5×, 2.0× DPI).
- **Offline baseline measurements:** Settings open `83.9 ms`, WS authenticated connect `16.63 ms`, WS ping p50/p95 `0.15 / 0.22 ms`, core Stop ack `0.25 ms`, SQLite FTS5 insert (1,000 turns) `485.5 ms`, FTS5 search p50/p95 `1.17 / 1.54 ms`.
- **Remaining live/hardware & deferred items:** live mic/headset unplug recovery, audio ducking, Windows Narrator pass, live OpenRouter STT/TTS/LLM p50/p95 benchmarks, live Hermes ACP session check (note: installed `hermes.exe` v1.1.1 warns of a Python 3.14 dependency venv vs Python 3.11 interpreter mismatch), mid-session TTS switch to `sapi` requiring restart, and gradual modular extraction of `core/main.py` / `app.js` / `orb.js`.
