# Roadmap — deferred / next

Living list of things intentionally punted. Newest intent at top. See `design.md`
§0 (as-built) and `plan.md` §4 (phases) for what's already shipped.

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

## Performance / quality

- **CUDA torch build** — GPU is present but the current torch is CPU-only. A CUDA build
  would cut STT to ~0.2s and speed Kokoro; ~2.5GB reinstall, do when convenient.
- **Stronger model for action turns** — deepseek-v4-flash is a budget model; if complex
  tasks still stumble after skills, route action turns to a stronger model (panel already
  lets you switch models manually).
- **silero-vad** — replace energy-VAD endpointing for robustness in noisy rooms. (The energy VAD
  was hardened in the 2026-07-05 review — no longer latches on a blip — but silero would be sturdier.)

## Browser setup notes

- Default: the agent launches Chrome on a **dedicated automation profile**
  (`data/chrome-automation`) with the debug port — logins persist there, your main Chrome
  is untouched. Log into sites once in that window.
- To drive your **real profile/logins** instead: run `scripts/start_chrome_debug.ps1`
  (opens the debug port on your default profile; closes any running Chrome first). Make it
  a shortcut if you want this every time.
