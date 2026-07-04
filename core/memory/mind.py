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


def _chat_json(system: str, user: str, max_tokens: int = 400) -> dict:
    """One cheap non-streaming call that must return a JSON object; parsed defensively."""
    try:
        r = _c().chat.completions.create(
            model=config.MODEL, temperature=0, max_tokens=max_tokens,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        )
        txt = (r.choices[0].message.content or "").strip()
        m = re.search(r"\{.*\}", txt, re.S)
        return json.loads(m.group()) if m else {}
    except Exception as e:
        trace.event("memory_error", where="chat_json", error=str(e))
        return {}


# --- M1: recall -------------------------------------------------------------

def recall_block(store, user_text: str) -> str:
    """Memory context for THIS turn: the user profile (always) + facts and lessons that
    match the request. Injected after the system prompt (kept small)."""
    toks = _tokens(user_text)
    facts = store.get_facts()
    lessons = store.get_lessons()

    chosen = [f for f in facts if f["kind"] == "user"][:config.MEM_INJECT_FACTS]
    others = sorted((f for f in facts if f["kind"] != "user"),
                    key=lambda f: _overlap(toks, f["text"]), reverse=True)
    for f in others:
        if len(chosen) >= config.MEM_INJECT_FACTS:
            break
        if _overlap(toks, f["text"]) > 0:
            chosen.append(f)

    ls = sorted(lessons,
                key=lambda l: (_overlap(toks, f"{l['mistake']} {l['correction']} {l.get('tool') or ''}"),
                               l.get("hits", 0)), reverse=True)
    chosen_l = [l for l in ls
                if _overlap(toks, f"{l['mistake']} {l.get('tool') or ''}") > 0][:config.MEM_INJECT_LESSONS]

    if not chosen and not chosen_l:
        return ""
    parts = ["What you remember from past sessions (use it):"]
    if chosen:
        parts.append("Facts:\n" + "\n".join(f"- {f['text']}" for f in chosen))
    if chosen_l:
        parts.append("Lessons — avoid repeating these mistakes:\n"
                     + "\n".join(f"- When {l['mistake']} → {l['correction']}" for l in chosen_l))
    return "\n\n".join(parts)


def recall_query(store, query: str) -> str:
    """The `recall` tool: search remembered facts + past conversations."""
    toks = _tokens(query)
    facts = [f["text"] for f in store.get_facts() if _overlap(toks, f["text"]) > 0][:6]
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
        'what was done. Return JSON {"summary":"..."}.', convo, max_tokens=120)
    if out.get("summary"):
        store.set_session_summary(session_id, out["summary"])
        trace.event("memory_summary", session=session_id)


# --- M2: reflect (facts + lessons) ------------------------------------------

_REFLECT_SYS = (
    "You maintain an AI assistant's long-term memory. From the exchange, extract ONLY durable, "
    "reusable items. Return STRICT JSON: "
    '{"facts":[{"kind":"user|env","text":"..."}],"lessons":[{"mistake":"...","correction":"...","tool":"..."}]}. '
    "facts = stable truths about the user or their machine (preferences, setup, names) — NOT this "
    "task's ephemeral details, NOT things you did. "
    "lessons = ONLY if the user corrected you or a tool failed/was denied: what went wrong and what "
    "to do instead next time. Use empty arrays if nothing durable. Be terse; max 3 of each."
)


def reflect(store, session_id, user_text: str, answer: str, outcomes: list) -> None:
    """Learning loop: write facts + lessons from the just-finished turn. `outcomes` is a
    list of {tool, ok, result} for the turn (failures are the strongest lesson signal)."""
    fails = [o for o in outcomes if not o.get("ok")]
    if len(user_text) < 12 and not fails:
        return                                     # trivial turn, nothing to learn
    ctx = f"User said: {user_text}\nAssistant replied: {answer[:500]}\n"
    if outcomes:
        ctx += "Tool outcomes:\n" + "\n".join(
            f"- {o['tool']}: {'ok' if o.get('ok') else 'FAILED'}: {str(o.get('result',''))[:160]}"
            for o in outcomes)
    out = _chat_json(_REFLECT_SYS, ctx, max_tokens=400)
    nf = nl = 0
    for f in (out.get("facts") or [])[:3]:
        if isinstance(f, dict) and f.get("text"):
            if store.add_fact(f.get("kind", "user"), f["text"], source_session=session_id) > 0:
                nf += 1
    for l in (out.get("lessons") or [])[:3]:
        if isinstance(l, dict) and l.get("mistake") and l.get("correction"):
            if store.add_lesson(l["mistake"], l["correction"], tool=l.get("tool", ""),
                                source_session=session_id) > 0:
                nl += 1
    trace.event("memory_reflect", facts_written=nf, lessons_written=nl)


# --- M3: procedural skill proposal ------------------------------------------

_SKILL_SYS = (
    "You curate an AI desktop agent's reusable skills. Given a SUCCESSFUL multi-step task, decide if "
    "it is a generalizable, repeatable procedure worth saving as a how-to. Return STRICT JSON "
    '{"save":true|false,"name":"Short Title","triggers":"comma,separated,trigger,words",'
    '"steps":"a numbered how-to written in terms of the agent\'s tools"}. '
    "save=false for one-off, trivial, or purely conversational tasks."
)


def propose_skill(store, user_text: str, tool_sequence: list, answer: str) -> None:
    if len(tool_sequence) < 2:
        return
    out = _chat_json(_SKILL_SYS,
                     f"Task: {user_text}\nTools used in order: {', '.join(tool_sequence)}\n"
                     f"Result: {answer[:300]}", max_tokens=400)
    if not out.get("save") or not out.get("name") or not out.get("steps"):
        return
    _write_skill(out["name"], out.get("triggers", ""), out["steps"])


def _write_skill(name: str, triggers: str, steps: str) -> None:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "skill"
    path = config.ROOT / "skills" / f"auto-{slug}.md"
    if path.exists():                    # don't clobber an existing (possibly hand-edited) skill
        return
    body = (f"# {name}\ntriggers: {triggers}\n---\n"
            f"<!-- auto-generated by the agent's memory; edit or delete freely -->\n{steps}\n")
    try:
        path.write_text(body, encoding="utf-8")
        trace.event("memory_skill", name=name, path=path.name)
    except Exception as e:
        trace.event("memory_error", where="write_skill", error=str(e))
