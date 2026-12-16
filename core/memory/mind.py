"""The agent's 'mind' over the memory stores (design §12):

  • recall_block()     — M1: build the memory context injected into a turn (facts + lessons)
  • recall_query()     — M1: the `recall` tool — search facts + past sessions on demand
  • summarize_session()— M1: LLM one-line episodic summary of a finished session
  • reflect()          — M2: after a turn, extract durable facts + lessons (the learning loop)
  • propose_skill()    — M3: after a successful multi-step task, write a reusable skills/*.md

All LLM calls are cheap, non-streaming, JSON-returning, and run OFF the event loop
(callers use asyncio.to_thread), so they never block a turn. Everything is best-effort:
a failed/garbled model response just yields nothing.
"""
from __future__ import annotations

import json
import re
import time

from core import config, trace

_client = None


def _c():
    global _client
    if _client is None:
        from core.brain.client import make_client
        _client = make_client()
    return _client


def _tokens(s: str) -> set:
    return set(re.findall(r"\w+", (s or "").lower()))


def _overlap(query_toks: set, text: str) -> int:
    return len(query_toks & _tokens(text))


def _balanced_object(txt: str) -> str | None:
    """First brace-balanced {...} substring, respecting string literals + escapes. More robust
    than a greedy `\\{.*\\}` regex, which over-grabs when the model appends prose or a 2nd object."""
    start = txt.find("{")
    if start < 0:
        return None
    depth = 0
    in_str = esc = False
    for i in range(start, len(txt)):
        ch = txt[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return txt[start:i + 1]
    return None  # unbalanced (e.g. truncated by max_tokens)


def _repair_json(s: str) -> str:
    """Best-effort fixes for the malformations this budget model actually emits (seen in the
    trace as `Expecting ',' delimiter`): trailing commas, and a missing comma between adjacent
    values/objects. Runs blindly over the text, so it's a last resort after a strict parse."""
    s = re.sub(r",\s*([}\]])", r"\1", s)             # trailing comma before } or ]
    s = re.sub(r"(})\s*({)", r"\1,\2", s)            # }{   -> },{
    s = re.sub(r"(])\s*(\[)", r"\1,\2", s)           # ][   -> ],[
    s = re.sub(r'("[ \t]*)\n([ \t]*")', r'\1,\n\2', s)  # "..."<nl>"..."  (missing comma between them)
    return s


def _loose_loads(txt: str) -> dict:
    """Parse a JSON object from a model reply, tolerating the budget model's common malformations
    (code fences, over-grabbing, trailing/missing commas). Returns {} if nothing usable — memory
    extraction is best-effort, so a garbled reply just yields nothing."""
    if not txt:
        return {}
    txt = re.sub(r"```(?:json)?", "", txt)           # strip markdown fences if present
    candidate = _balanced_object(txt) or txt
    for attempt in (candidate, _repair_json(candidate)):
        try:
            obj = json.loads(attempt)
            return obj if isinstance(obj, dict) else {}
        except Exception:
            continue
    return {}


def _chat_json(system: str, user: str, max_tokens: int = 400, name: str = "memory-llm") -> dict:
    """One cheap non-streaming call that must return a JSON object; parsed defensively.
    `name` labels the Langfuse trace (these run in background tasks, off any turn span)."""
    try:
        from core import telemetry
        kwargs = dict(
            model=config.MODEL, temperature=0, max_tokens=max_tokens,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            # DeepSeek v4 flash reasons by default, and reasoning tokens count toward
            # max_tokens — on these hard-capped calls the hidden reasoning sometimes ate
            # the ENTIRE budget and starved content to None (seen live via Langfuse:
            # usage 455in/401out with max_tokens=400, content=None → the learning loop
            # silently extracted nothing). These are cheap JSON extractions; no reasoning.
            extra_body={"reasoning": {"enabled": False}},
        )
        if telemetry.enabled():
            kwargs["name"] = name
            kwargs["metadata"] = {"langfuse_tags": ["memory"]}
        try:
            r = _c().chat.completions.create(**kwargs)
        except Exception as e:
            if getattr(e, "status_code", None) in (400, 404) and "extra_body" in kwargs:
                kwargs.pop("extra_body", None)
                r = _c().chat.completions.create(**kwargs)
            else:
                raise
    except Exception as e:
        trace.event("memory_error", where="chat_json", error=str(e))
        return {}
    txt = (r.choices[0].message.content or "").strip()
    if not txt:
        # Starvation guard: reasoning:{enabled:false} above should prevent this; if a
        # future model ignores/rejects the knob, surface it distinctly — never silently.
        fin = getattr(r.choices[0], "finish_reason", None)
        trace.event("memory_error", where="chat_json",
                    error=f"empty content (finish_reason={fin})")
        return {}
    obj = _loose_loads(txt)
    if not obj:
        trace.event("memory_error", where="chat_json", error="unparseable json", raw=txt[:160])
    return obj


# --- M1: recall -------------------------------------------------------------

def recall_block(store, user_text: str) -> str:
    """Memory context for THIS turn: the synthesized user profile (always, if present) +
    facts and lessons matching the request (text + keywords). Injected after the system
    prompt (kept small)."""
    toks = _tokens(user_text)
    facts = store.get_facts()
    lessons = store.get_lessons()
    profile = store.kv_get("profile")

    def fkey(f):                                   # keyword-augmented overlap (paraphrase-robust)
        return _overlap(toks, f"{f['text']} {f.get('keywords') or ''}")
    # If a synthesized profile exists it stands in for the raw user facts; otherwise inject
    # the raw user facts. Either way, add facts (any kind) topically matching this request.
    chosen = [] if profile else [f for f in facts if f["kind"] == "user"][:config.MEM_INJECT_FACTS]
    for f in sorted(facts, key=fkey, reverse=True):
        if len(chosen) >= config.MEM_INJECT_FACTS:
            break
        if f not in chosen and fkey(f) > 0:
            chosen.append(f)

    def lkey(l):
        return _overlap(toks, f"{l['mistake']} {l['correction']} {l.get('tool') or ''} {l.get('keywords') or ''}")
    ls = sorted(lessons, key=lambda l: (lkey(l), l.get("hits", 0)), reverse=True)
    chosen_l = [l for l in ls if lkey(l) > 0][:config.MEM_INJECT_LESSONS]

    if not profile and not chosen and not chosen_l:
        return ""
    parts = ["What you remember from past sessions (use it):"]
    if profile:
        parts.append("About the user: " + profile)
    if chosen:
        parts.append("Facts:\n" + "\n".join(f"- {f['text']}" for f in chosen))
    if chosen_l:
        parts.append("Lessons — avoid repeating these mistakes:\n"
                     + "\n".join(f"- When {l['mistake']} → {l['correction']}" for l in chosen_l))
    return "\n\n".join(parts)


def recall_query(store, query: str) -> str:
    """The `recall` tool: search remembered facts + past conversations."""
    toks = _tokens(query)
    facts = [f["text"] for f in store.get_facts()
             if _overlap(toks, f"{f['text']} {f.get('keywords') or ''}") > 0][:6]
    eps = store.search_turns(query, 6)
    if not facts and not eps:
        return "(nothing relevant in memory)"
    out = []
    if facts:
        out.append("Remembered facts:\n" + "\n".join(f"- {t}" for t in facts))
    if eps:
        out.append("From past conversations:\n" + "\n".join(f"- {e['text'][:200]}" for e in eps))
    return "\n\n".join(out)


# --- M1: episodic summary ---------------------------------------------------

def summarize_session(store, session_id: int) -> None:
    turns = store.session_turns(session_id)
    if len(turns) < 3:
        return
    convo = "\n".join(f"{t['role']}: {t['text']}" for t in turns[:50])[:4000]
    out = _chat_json(
        'Summarize this voice-assistant conversation in ONE sentence: what the user wanted and '
        'what was done. Return JSON {"summary":"..."}.', convo, max_tokens=120,
        name="memory-summarize")
    if out.get("summary"):
        store.set_session_summary(session_id, out["summary"])
        trace.event("memory_summary", session=session_id)


# --- M2: reflect (facts + lessons) ------------------------------------------

_REFLECT_SYS = (
    "You maintain an AI assistant's long-term memory. From the exchange, extract ONLY durable, "
    "reusable items. Return STRICT JSON: "
    '{"facts":[{"kind":"user|env","text":"...","keywords":"comma,separated,synonyms"}],'
    '"lessons":[{"mistake":"...","correction":"...","tool":"...","keywords":"..."}],'
    '"stt_terms":"word,word"}. '
    "keywords = a few alternative words someone might use to recall this item later (synonyms, the "
    "topic, related tool) — for keyword search; keep them short. "
    "stt_terms = ONLY if speech recognition misheard a word this turn (e.g. 'agentic' heard as "
    "'authentic'): the CORRECT spellings, so decoding biases toward them next time; else omit. "
    "facts = stable truths about the user or their machine (preferences, setup, names) — NOT this "
    "task's ephemeral details, NOT things you did. "
    "lessons = when the user corrected you, a tool failed/was denied/was canceled, or the user is "
    "REPHRASING the previous turn because you misunderstood it: capture what went wrong and what to "
    "do instead next time. If a 'Previous ...' block is shown and this turn corrects it (e.g. 'I "
    "said X, not Y', a repeated/rephrased request), record BOTH the corrected fact and a lesson "
    "about the misunderstanding (including any speech-recognition mishear, phrased as heard→meant). "
    "Outcomes marked BLOCKED-BY-SAFETY-GUARD are the app's own guardrails intervening (desktop "
    "tools disabled in a browser context, focus protection, etc.); the guard is working as designed. "
    "The only valid lesson from one is that the agent chose a tool outside the current task context "
    "— NEVER a workaround that routes around the guard (e.g. never suggest web/cloud file managers "
    "for local file operations, never advise avoiding the shell for local file tasks). "
    "Use empty arrays if nothing durable. Be terse; max 3 of each."
)


_CORRECTION_CUES = ("no,", "no.", "not ", "i said", "i meant", "wrong", "actually")


def reflect(store, session_id, user_text, answer, outcomes, prior=None) -> None:
    """Learning loop: write facts + lessons from the just-finished turn. `outcomes` is a
    list of {tool, ok, result} for the turn (failures are the strongest lesson signal);
    `prior` is {"user","answer"} of the PREVIOUS turn so a correction of it is learnable."""
    outcomes = outcomes or []
    fails = [o for o in outcomes if not o.get("ok")]
    if len(user_text) < 12 and not fails:
        # Trivial turn ("Okay.") → skip the LLM call — UNLESS it reads like a short
        # correction of the previous turn ("no, X", "I said Y"), which is worth learning.
        t = user_text.lower()
        if not (prior and any(c in t for c in _CORRECTION_CUES)):
            return
    ctx = ""
    if prior and prior.get("user"):
        ctx += (f"Previous user turn: {prior['user']}\n"
                f"Previous assistant reply: {(prior.get('answer') or '')[:300]}\n---\n")
    ctx += f"User said: {user_text}\nAssistant replied: {answer[:500]}\n"
    if outcomes:
        def _status(o):
            if o.get("ok"):
                return "ok"
            # Distinguish our own guardrails from real failures — reflect once codified a
            # guard block as technique ("use a web file manager to delete local files").
            # [DENIED is NOT a guard: that's the USER saying no, a legitimate lesson signal.
            return ("BLOCKED-BY-SAFETY-GUARD"
                    if str(o.get("result", "")).startswith("[blocked") else "FAILED")
        ctx += "Tool outcomes:\n" + "\n".join(
            f"- {o['tool']}: {_status(o)}: {str(o.get('result',''))[:160]}"
            for o in outcomes)
    out = _chat_json(_REFLECT_SYS, ctx, max_tokens=400, name="memory-reflect")
    nf = nl = 0
    for f in (out.get("facts") or [])[:3]:
        if isinstance(f, dict) and f.get("text"):
            if _upsert_fact(store, f.get("kind", "user"), f["text"],
                            f.get("keywords", ""), session_id):
                nf += 1
    for l in (out.get("lessons") or [])[:3]:
        if isinstance(l, dict) and l.get("mistake") and l.get("correction"):
            if store.add_lesson(l["mistake"], l["correction"], tool=l.get("tool", ""),
                                source_session=session_id, keywords=l.get("keywords", "")) > 0:
                nl += 1
    if out.get("stt_terms"):
        _learn_stt_terms(store, out["stt_terms"])
    trace.event("memory_reflect", facts_written=nf, lessons_written=nl)


def _learn_stt_terms(store, terms) -> None:
    """Persist mishear corrections and bias the live STT decoder toward them (item 15)."""
    words = terms if isinstance(terms, list) else re.split(r"[,\n]+", str(terms))
    words = [w.strip() for w in words if w and len(w.strip()) > 1]
    if not words:
        return
    existing = [w.strip() for w in store.kv_get("stt_terms").split(",") if w.strip()]
    seen = {w.lower() for w in existing}
    added = []
    for w in words:
        if w.lower() not in seen:
            existing.append(w); seen.add(w.lower()); added.append(w)
    if not added:
        return
    store.kv_set("stt_terms", ", ".join(existing[-40:]))
    try:
        from core.audio import stt
        stt.append_terms(", ".join(added))
    except Exception:
        pass
    trace.event("stt_terms_learned", added=added[:10])


# --- consolidation (Mem0-style ADD/UPDATE/SKIP) -----------------------------

_CONSOLIDATE_SYS = (
    "You reconcile a NEW candidate fact against EXISTING stored facts for an assistant's long-term "
    "memory. Decide ONE operation: ADD (genuinely new), UPDATE (it refines, corrects, or contradicts "
    "exactly one existing fact — give that fact's id and a single merged/corrected text), or SKIP "
    "(already covered, adds nothing). Prefer UPDATE over storing a near-duplicate or a contradiction. "
    'Return STRICT JSON {"op":"ADD|UPDATE|SKIP","id":<existing id or null>,"text":"final text",'
    '"keywords":"comma,separated"}.'
)


def _upsert_fact(store, kind, text, keywords, session_id) -> bool:
    """Add a fact with consolidation: if similar current facts exist, let the LLM decide
    ADD / UPDATE(supersede) / SKIP so duplicates and contradictions don't accumulate.
    Falls back to a plain add when there are no neighbors or the LLM is unhelpful."""
    text = (text or "").strip()
    if not text:
        return False
    neighbors = store.facts_like(kind, text, limit=6)
    if not neighbors:
        return store.add_fact(kind, text, source_session=session_id, keywords=keywords) > 0
    listing = "\n".join(f"[{n['id']}] ({n['kind']}) {n['text']}" for n in neighbors)
    op = _chat_json(_CONSOLIDATE_SYS,
                    f"Existing facts:\n{listing}\n\nNew candidate ({kind}): {text}", max_tokens=200,
                    name="memory-consolidate")
    action = str(op.get("op", "ADD")).upper()
    final = (op.get("text") or text).strip()
    kw = op.get("keywords") or keywords
    valid_ids = {n["id"] for n in neighbors}
    if action == "SKIP":
        return False
    if action == "UPDATE" and op.get("id") in valid_ids:
        return store.supersede_fact(int(op["id"]), kind, final, keywords=kw,
                                    source_session=session_id) > 0
    return store.add_fact(kind, final, source_session=session_id, keywords=kw) > 0


# --- lessons at action time (design §12: 'lesson before a matching action') --

def lessons_for_action(store, tool, context_text: str = "", limit: int = 2,
                       lessons=None) -> str:
    """A short reminder from stored lessons matching THIS tool (+ context), injected when
    the agent is about to act with that tool. Returns '' if nothing relevant. Pass
    `lessons` (a per-turn snapshot) to avoid re-reading the table on every tool call."""
    toks = _tokens(f"{tool} {context_text}")
    scored = []
    for l in (lessons if lessons is not None else store.get_lessons()):
        lt = _tokens(f"{l['mistake']} {l['correction']} {l.get('tool') or ''} {l.get('keywords') or ''}")
        score = len(toks & lt) + (3 if (l.get("tool") or "") == tool else 0)
        if score > 0:
            scored.append((score, l.get("hits", 0), l))
    if not scored:
        return ""
    scored.sort(key=lambda x: (-x[0], -x[1]))
    top = [l for _, _, l in scored[:limit]]
    return ("Reminder from past mistakes (apply it):\n"
            + "\n".join(f"- When {l['mistake']} → {l['correction']}" for l in top))


# --- periodic re-synthesis ('dreaming', design §12 M4 refinement) -----------

_PROFILE_SYS = (
    "Condense these stored facts about a user into a compact profile the assistant should always "
    "know: 1-3 short sentences, no preamble, only durable high-signal items (name, preferences, "
    'setup, ongoing work). Return JSON {"profile":"..."}.'
)


def synthesize_profile(store) -> None:
    facts = [f for f in store.get_facts() if f["kind"] == "user"]
    if len(facts) < 2:
        return                                   # nothing worth condensing yet
    listing = "\n".join(f"- {f['text']}" for f in facts[:40])
    out = _chat_json(_PROFILE_SYS, listing, max_tokens=200, name="memory-profile")
    prof = (out.get("profile") or "").strip()
    if prof:
        store.kv_set("profile", prof[:600])
        trace.event("memory_profile", chars=len(prof))


def daily_maintenance(store) -> None:
    """Once-a-day memory upkeep (2026-07-06): re-synthesize the profile from CURRENT facts —
    so a deleted/superseded fact drops out of the always-injected profile instead of living
    on stale (a deny-test artifact once stuck in it as "no arbitrary shell commands") — and
    prune what no longer earns its space: facts superseded more than MEM_PRUNE_DAYS ago and
    never-hit lessons older than that. Gated by mem_kv so dream ticks/restarts can't double-run."""
    try:
        last = float(store.kv_get("last_daily_maintenance") or 0)
    except (TypeError, ValueError):
        last = 0.0
    if time.time() - last < 24 * 3600:
        return
    store.kv_set("last_daily_maintenance", str(time.time()))
    counts = store.prune_memory(config.MEM_PRUNE_DAYS) if config.MEM_PRUNE_DAYS > 0 else {}
    synthesize_profile(store)
    trace.event("memory_daily", **counts)


def dream(store) -> None:
    """Periodic consolidation ('sleep-time'): summarize any unsummarized sessions and
    re-synthesize the user profile. Cheap JSON LLM calls; the caller runs it off the loop."""
    for s in store.list_sessions(limit=50):
        if not (s.get("summary") or "").strip() and s.get("count", 0) >= 3:
            summarize_session(store, s["id"])
    synthesize_profile(store)
    daily_maintenance(store)   # once per 24h inside the regular dream cadence


# --- M3: procedural skill proposal ------------------------------------------

_AUTO_MARK = "auto-generated by the agent's memory"

_SKILL_SYS = (
    "You curate an AI desktop agent's reusable skills. Given a multi-step task the agent COMPLETED, "
    "decide if it is a generalizable, repeatable procedure worth saving as a how-to. Be a strict "
    "critic: save=false for one-off, trivial, or purely conversational tasks, or anything that looks "
    "like it didn't actually succeed. Return STRICT JSON "
    '{"save":true|false,"name":"Short Title","description":"one line: when to use this skill",'
    '"triggers":"comma,separated,trigger,words",'
    '"steps":"a numbered how-to written in terms of the agent\'s tools"}.'
)


def propose_skill(store, user_text: str, tool_sequence: list, answer: str, outcomes=None) -> None:
    """After a successful multi-step task, save/refine a reusable skill (M3). The concrete
    tool sequence is embedded so a future match replays the proven order (item 10)."""
    if len(tool_sequence) < 2:
        return
    if outcomes and not outcomes[-1].get("ok"):
        return                               # last action failed — not a clean success to memorize
    out = _chat_json(_SKILL_SYS,
                     f"Task: {user_text}\nTools used in order: {', '.join(tool_sequence)}\n"
                     f"Result: {answer[:300]}", max_tokens=400, name="memory-propose-skill")
    if not out.get("save") or not out.get("name") or not out.get("steps"):
        return
    _write_skill(out["name"], out.get("triggers", ""), out["steps"],
                 description=out.get("description", ""), tool_sequence=tool_sequence)


def _write_skill(name: str, triggers: str, steps: str, description: str = "",
                 tool_sequence=None) -> None:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "skill"
    path = config.ROOT / "skills" / f"auto-{slug}.md"
    # Allow refinement of auto-skills over time (item 14), but never clobber one the user
    # has adopted/edited (detected by the removal of the auto-generated marker).
    if path.exists():
        try:
            if _AUTO_MARK not in path.read_text(encoding="utf-8"):
                return
        except Exception:
            return
    seq = ""
    if tool_sequence:
        seq = "\nTool sequence that worked (follow this order, verifying each step): " \
              + " → ".join(tool_sequence) + "\n"
    body = (f"# {name}\ntriggers: {triggers}\n"
            + (f"description: {description}\n" if description else "")
            + f"---\n<!-- {_AUTO_MARK}; edit or delete freely -->\n{steps}\n{seq}")
    try:
        path.write_text(body, encoding="utf-8")
        trace.event("memory_skill", name=name, path=path.name)
    except Exception as e:
        trace.event("memory_error", where="write_skill", error=str(e))
