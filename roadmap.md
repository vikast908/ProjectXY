# Roadmap — deferred / next

Living list of things intentionally punted. Newest intent at top. See `design.md`
§0 (as-built) and `plan.md` §4 (phases) for what's already shipped.

## Reliability, privacy & auth hardening — ✅ SHIPPED 2026-12-26 (see `design.md` §0 & `improvement-plan.md`)

Completed offline-verifiable hardening without touching production `data/`:
- **Authenticated single-connection gateway** (`core/gateway.py`, `overlay/core-connection.js`,
  `scripts/core_health.py`): token/instance handshake, scoped IPC, request-ID deduplication, stale
  socket cleanup, and authenticated supervisor/restart probes.
- **Privacy & defaults**: OpenRouter Fish Audio default disclosure, cloud STT consent gate before
  mic capture, desktop control off and `ask` mode default on new profiles, trace/action log redaction,
  and remote vision action labeling.
- **Interruption & turn integrity**: held-audio invalidation on Stop/Pause/mic-off, `on_kill()`
  respects `PAUSED`/`OFF`, in-flow Cancel preview banner with visible ack + disconnect fail-closed,
  consistent `actionId` + `"unknown"` status on cancel (desktop & browser), session/turn-bound
  `_start_turn()` cleanup, Hermes `_turn_id` and `toolCallId` isolation, atomic preference rollback
  with client resync (`core/preferences.py`), and quoted FTS5 search tokens.
- **Isolated test harness**: `tests/test_controls.py` (26 tests), `tests/test_panel.py` (15 Playwright
  tests), `scripts/test_bridge.py`, and `scripts/scratch_core.py` (production `data/` verified untouched).
- **Still pending (live/hardware):** GiB unit fix in `e2e_suite2.py` verifier, live mic/headset unplug
  & audio ducking verification, Windows Narrator pass, live OpenRouter p50/p95 benchmarks, Hermes
  Python 3.11 vs 3.14 venv mismatch warning, and mid-session TTS switch to SAPI before restart.

## e2e suite v2 — ⏳ DEFERRED 2026-07-06 (finish tomorrow)

`e2e_suite2.py` (~21 local-brain tasks ×5 + 12 Hermes tasks ×3, driven over WS with per-trial
`clear_history`) ran against the live core; 61/~139 trials completed (56 passed) before the driver
died. The poisoning chain it surfaced is fixed (design.md §0 2026-07-06 evening). Remaining:
- **Finish the deferred phases tomorrow:** safety deny-path, browser, context, and ALL Hermes tasks
  did not run — re-run them once the driver is stable.
- **Fix the disk-free verifier to compare GiB.** 4 "failures" were a harness bug: Jarvis answered
  178 GiB, the verifier computed 191 decimal GB and did a raw ±5 number match (unit mismatch) — Jarvis
  was right. Compare GiB, or normalize units before the ±tolerance check.
- **Scratch-DB / memory-off mode for e2e runs.** The suite's deny-paths and fake prompts learned into
  PRODUCTION memory (poisoned facts/lessons/sessions/profile + wrote `skills/auto-*.md`); tonight's
  cleanup was manual (exact-title + time-window matched). Give future runs a scratch DB (or force
  `memory_on=off`) so tests can't write into the user's real memory.

## Production feel & self-healing — ✅ SHIPPED 2026-07-05 (FR-24/25/26; design.md §0)

Evidence: `data/trace.jsonl` audit — 11% junk "..." answers (open mic answering a YouTube video),
raw error strings spoken verbatim, dead-air multi-step turns, silent mic-thread death on headset unplug.
All fixed; unit-tested headlessly + verified live (port bound, 2 WS clients, ready chime, no errors).

Shipped:
- **Attention gate / wake word** (`core/main.py`): `config.ATTENTION_MODE` `"smart"` (default) / `"always"`;
  `WAKE_PHRASES` (jarvis/hey jarvis/ok jarvis/okay jarvis/jervis; word-boundary matched); conversation
  window `ATTENTION_WINDOW_S=75s`. Unaddressed speech → trace kind `unaddressed` + WS `{type:"heard",
  addressed:false}` → panel toast only. Bare "Jarvis" → chime + "Yes?" + window opens. WS `set_attention`;
  persisted in `ui_prefs.json`.
- **Earcons** (`core/audio/earcons.py`, `tts.chime()`): numpy-synthesized — listen / off / ack / error /
  ready. Flag `config.EARCONS` (`PROJECTXY_EARCONS`, default on). Via `_audio_q.put_nowait` — never blocks.
- **Spoken-error translation** (`core/main.py _friendly_error`, `_deliver_answer`): raw errors never spoken;
  one human sentence per failure class; junk/empty answers caught. Trace kinds: `empty_answer` /
  `hermes_error_answer`.
- **LLM retry** (`core/brain/client.py _retryable`, `stream_round`): transient failures (network, timeout,
  429, 5xx) retried up to 2× (1s, 3s backoff), but only before any delta has streamed.
- **Progress narration** (`_progress_narrator`, `PROGRESS_SPEECH_S=12`): "Still working…" / "Almost there…"
  / "…say stop…" during long silent turns.
- **Voice yes/no confirms**: `_awaiting_voice_confirm` / `_confirm_from_audio`; "no" wins; echo-suspect /
  ambiguous transcripts ignored; panel buttons + 120s deny-timeout remain authoritative.
- **Mic hot-swap recovery** (`core/audio/mic.py`): `MIC_RECOVER`, `MIC_RECOVER_INTERVAL_S=2s`; trace kinds
  `mic_lost` / `mic_recovered`; spoken "Microphone is back."
- **Audio ducking** (`core/audio/ducking.py`, pycaw): `DUCK_OTHERS` / `DUCK_FACTOR=0.3`; via `_speaking_monitor`.
- **Supervisor** (`scripts/supervisor.ps1`): TCP health-check port 8765 every 20s; 2 failures → relaunch;
  `data/supervisor.log`; registered at logon by `install_autostart.ps1`. `data/.maintenance` marker:
  written by "Turn off" (core `_shutdown`) and `restart_and_update.ps1` (removed by `run.ps1`) so the
  supervisor never fights an intentional stop or update.
- **Ops**: single-instance guard (second core exits loudly on 8765 bind); atomic config writes
  (`config.save_json`, temp+`os.replace`); `projectxy.log` rotates at 20MB.
- **Ready signal**: WS `{type:"ready"}` + `tts.chime("ready")` after `_warm_all`; log `[core] warm complete — ready`.
- **Overlay**: orb goes grey/dim when core unreachable >5s; panel gets Attention setting + "heard" toast +
  "ready — models warmed" line.
- **`skills/help.md`**: curated "what can you do" answer with honest limits.

**Remaining deferrals / honest gaps:**
- **Acoustic wake model — ✅ WIRED 2026-07-07** (design.md §0): openWakeWord runs as a frame tap
  inside `mic.ContinuousListener` (no second input stream), acts only during TTS playback (the case
  the transcript gate can't hear), `config.WAKE_ACOUSTIC`. `core/audio/wakeword.py` was REMOVED
  2026-07-07 (its standalone class opened a second input stream — the mic tap is the live path).
  Threshold (`WAKE_THRESHOLD=0.5`) still needs live tuning; watch trace kind `wake_acoustic`.
- **GPU OCR**: still CPU (`onnxruntime` CUDA EP version conflicts with STT stack); the Speculative
  Perception Cache already removes most of the cost, so this remains deferred.
- **Log rotation keeps only one generation** (`projectxy.log` + `.1`): sufficient for now; a proper
  rotating handler can follow if logs grow unmanageable.
- **Barge-in without headphones — improved 2026-07-07** (`config.BARGE_ECHO_REF`, design §0):
  reference-informed — `tts.playback_level()` gives the mic the KNOWN speaker output, so it uses the
  normal speech threshold in playback gaps (between words/sentences) and the echo-scaled threshold only
  during loud playback. Works in gaps without headphones. **Full adaptive AEC (NLMS against the playback
  reference) remains deferred** — a mistuned filter corrupts STT for every turn and can't be validated
  headlessly.

## Task-reliability & memory upgrades — ✅ SHIPPED 2026-07-05 (Tiers 1–4; see design.md §0)

From a code + trace + SOTA review (evidence: `data/trace.jsonl` LinkedIn turns 6–13; survey vs
Mem0/Zep/Letta/Mastra/ReasoningBank/AWM). All 16 items across 4 tiers implemented, all local,
unit-tested + live-verified (`scripts/passk.py`: chat pass^5 = 1.0; live recall 3/3; reflect fired
27× in a test run). Shipped:

- **Tier 1 (loop wiring):** learn from failed/canceled/empty turns; cross-turn correction detection;
  summarize on shutdown; `ORDER BY rank` FTS recall; `showtrace.py` UTF-8 fix.
- **Tier 2 (consolidation/injection):** Mem0-style ADD/UPDATE(supersede)/SKIP + `keywords`/`valid_to`/
  `superseded_by` columns; retrieval-key enrichment; action-time lesson injection; periodic "dreaming"
  (idle summaries + synthesized editable profile).
- **Tier 3 (reliability):** enforced post-condition verify (+ `browser_type` value read-back);
  browser entry-routing + continuation lock + process-name detection; recitation; honest MAX_ROUNDS;
  skill lifecycle (auto-skills refine + embed proven tool sequence for replay-as-plan; description-based
  routing); STT-correction memory.
- **Tier 4:** `scripts/passk.py` pass^k consistency harness.

**Still deferred (only if evidence demands):** hybrid **sqlite-vec** recall — add lexical+dense fusion
only when traces show paraphrase misses (lexical stays a co-equal channel; every 2026 leader fuses).
True deterministic replay-**bypass** (execute a saved workflow without the LLM) — risky on a live
desktop; needs robust divergence detection; replay-**as-plan** ships now. Per-item memory
write-approval (today: global toggle + delete-from-panel). **Not worth it locally:** temporal knowledge
graphs, embeddings-first retrieval, multi-agent (~15× tokens), RL fine-tuning.

## Hermes-Agent brain — ⏳ PROTOTYPE 2026-07-05 (branch `hermes-prototype`; design §13)

Opt-in "Hermes brain" mode: ProjectXY as a thin voice/overlay client of a local **Hermes Agent** over
ACP, with our Windows actuators exposed to it via an MCP server and Hermes's approvals routed to our
visual+spoken confirm. Built + de-risked: persistent-session latency ~1.2s/turn (100% prompt cache),
actuator MCP called live (`mcp_projectxy_capture_screen`), approval dialog fired on a file edit,
memory/skills migration trivial (Hermes already richer — ~220 skills); native Hermes updated to latest.
Hardened 2026-07-05 after live actuation testing: **600s configurable per-turn budget** + **session
self-heal** (`_hard_reset()` respawns the ACP subprocess on a timeout/error/wedge — no more stuck queue,
no manual restart); actuator MCP driven live in Hermes mode (`capture_screen`/`press_keys`/`type_text`)
for real desktop tasks (screenshot-describe, open-app). Reversible; the local Brain remains the default.
**Deferred / next:**
- **Complex GUI-task reliability** — record+edit a video (ShadowPlay/Recordly) did NOT reliably complete:
  the budget model wanders in vision/click GUI navigation and ShadowPlay's manual capture must be enabled.
  Approaches: deterministic hotkeys (Game Bar `Win+Alt+R`) over GUI buttons, a higher-tier model for the
  edit step, or a CLI/ffmpeg edit path. (GUI video-editing is the least-reliable actuation.)
- Decide the **single source of truth for memory** (Hermes vs ProjectXY) — today Hermes owns it in Hermes mode.
- Optional **cua-driver** install for Hermes-native background desktop control (our MCP covers gaps meanwhile).
- Validate the actuator MCP for **write** actions end-to-end (read path validated; approvals gate writes).
- Optional **`api_server` (HTTP)** transport as an alternative to ACP.
- **Land the branch** (PR / merge) once the source-of-truth decision is made.

## Voice output — ✅ SHIPPED 2026-07-05 (design §7, FR-19)

Selectable **voice & accent** (22 Kokoro voices: 18 US/UK English m/f + **4 Hindi** m/f, added
2026-07-07), **speed**, and local numpy **effects** (deep, chipmunk, echo, reverb, robot, telephone,
drama, horror, radio, whisper) — panel pickers, persisted, live preview; applies in local and Hermes
mode. **Hindi shipped** with NO new deps (Kokoro lang `h`; verified offline synth of Devanagari +
accented English). **Still deferred:** more languages beyond Hindi (need `misaki` language extensions),
and optional cloud engines (Edge free / ElevenLabs) for hundreds more voices — declined to stay local-first.

## Pluggable speech engines + voice cloning — ❌ REMOVED 2026-07-06 (was FR-21/FR-22; design §0)

Shipped 2026-07-05, **reverted 2026-07-06**: the alternative STT/TTS engines + voice cloning ran in
isolated GPU worker venvs that **hung and hogged the GPU** (orphaned workers kept a device pinned). Now
**STT = faster-whisper only** (device-selectable: GPU large-v3-turbo via CTranslate2 / CPU distil-small.en)
and **TTS = Kokoro only** (voice/accent/speed/effect still configurable). Voice cloning went with the
removed TTS engine. **Hindi TTS — ✅ SHIPPED 2026-07-07** (Kokoro lang `h`, 4 voices, no new deps;
design §0). Other-language TTS beyond Hindi still needs `misaki` language extensions.

## Near-term

- **Email — Gmail in browser** *(deferred 2026-07-04 by request; foundation is ready).*
  A `skills/email-gmail.md` recipe on top of the shipped `browser_*` tools: open
  mail.google.com → Compose → fill To/Subject/body by element # → read back → `ask_user`
  to confirm → `Control+Enter` to send → verify "Message sent". Never send without the
  confirm. Requires the attached Chrome to be logged into Gmail. Outlook-desktop variant
  (`email-outlook.md`, via UIA `click_element`) can follow.
- **Grow the skill library from logs** — as sessions surface failures, add/repair
  `skills/*.md` (they hot-reload; no code change). Shipped: browser, windows11, files, system,
  media, web-research, vscode, clipboard. Next candidates: form-filling/logins, calendar,
  file-explorer power-use, screenshots-to-file, reminders/timers (needs a scheduler).

## Memory system — ✅ SHIPPED 2026-07-05 (design.md §12 / plan.md P3.3)

The four-store Hermes-inspired memory (facts / sessions / skills / **lessons**) is built:
M1 foundation, M2 learning loop, M3 procedural skills (agent writes `skills/auto-*.md`), and
M4 consolidation + Memory panel. Remaining refinement (deferred): **embeddings** for semantic
recall (today recall is keyword/FTS5), and a per-item **write-approval** flow (today it's a
single on/off toggle + delete-from-panel).

## Observability — ✅ SHIPPED 2026-07-06 (Langfuse tracing; design.md §0)

Optional LLM tracing via **Langfuse** (`core/telemetry.py`), off unless keys are set. OpenAI drop-in
captures every brain/memory/vision call (model, tokens, cost, latency); one trace per turn, rounds +
vision nested, grouped by session; memory-loop calls tagged separately. Installed skill at
`.claude/skills/langfuse/` (query traces via `npx langfuse-cli`). First-day payoff: the traces caught
reasoning tokens starving `_chat_json` to empty content (fixed — reasoning disabled on those calls).

**Same-day follow-up — LLM-as-judge evaluations ✅ (design §0):** four rules live in Langfuse, all scoped
to the `brain-turn` final answer (never internal generations), sampling=1: **Helpfulness**, **Answer
Relevance**, custom **Voice Conciseness** (is it speakable — short, direct, no markdown walls),
**Toxicity**. Hermes turns are traced (`brain-turn` span, tag `hermes`) so both brains get scored.

Deferred polish (nice-to-have, surfaced from the first traces):
- Set **`OTEL_SERVICE_NAME=projectxy`** — traces currently show `service.name: unknown_service`.
- Optional static **`user_id`** on traces for dashboard completeness (single-user app, low value today).
- **Tighter OpenAI connect timeout** — one dead-network turn hung ~12.5s on the first connect before the
  retry ladder kicked in; a ~3s connect timeout would fail faster (matters for a real-time voice loop).
- **Scores / user feedback** — capture thumbs/quality as Langfuse scores (skill has `user-feedback.md`);
  would complement the judge scores with ground truth from the actual user.
- **Judge calibration** — once enough scores accrue, sanity-check Voice Conciseness / Helpfulness against
  a few hand-labeled turns (skill has `judge-calibration.md`).

## Performance / quality

- **GPU STT** ✅ — faster-whisper runs on the GPU via CTranslate2 (`nvidia-cublas-cu12` +
  `nvidia-cudnn-cu12`), ~0.6s/utterance for large-v3-turbo; CPU falls back to distil-small.en.
- **Silero VAD** ✅ — shipped (bundled with faster-whisper, via onnxruntime); energy is the capture floor
  and Silero adds detections. Endpointing also got longer end-silence + semantic hold.
- **GPU OCR** — deferred: onnxruntime's CUDA EP needs a CUDA version that conflicts with the STT stack;
  OCR stays CPU (the Speculative Perception Cache already removes most of the cost).
- **Stronger / more reliable brain** — the local deepseek-v4-flash is a budget model; the Hermes brain has
  been flaky (empty `...` replies). If complex tasks stumble, route action turns to a stronger model (panel
  switches models) or land a more reliable Hermes.

## Browser setup notes

- Default: the agent launches Chrome on a **dedicated automation profile**
  (`data/chrome-automation`) with the debug port — logins persist there, your main Chrome
  is untouched. Log into sites once in that window.
- To drive your **real profile/logins** instead: run `scripts/start_chrome_debug.ps1`
  (opens the debug port on your default profile; closes any running Chrome first). Make it
  a shortcut if you want this every time.
