"""Skill loader — markdown how-to files in `skills/`. Each is a recipe the agent
follows for a class of task, written in terms of its actual tools. When the user's
request matches a skill's triggers, the skill body is injected into that turn (not
the cached system prompt, so caching holds). Files hot-reload on mtime change, so we
improve behavior by editing the .md from session logs — no code change, no restart.

Later these become the procedural-memory store (design §12, M3) where the agent
proposes its own edits.
"""
import re

from core import config

_DIR = config.ROOT / "skills"
_cache: dict = {}          # path -> (mtime, parsed)
_STOP = {"the", "a", "an", "to", "of", "and", "or", "for", "in", "on", "is", "it", "my",
         "me", "you", "i", "can", "do", "how", "what", "please", "with", "this", "that"}


def _parse(text: str, name: str) -> dict:
    """Front-matter convention: an optional '# Title', a 'triggers: a, b' line, and an
    optional 'description: ...' line, terminated by a '---' separator; everything after
    '---' is the body. Robust to a missing separator: we never inject a front-matter line
    as body."""
    lines = text.splitlines()
    triggers: list[str] = []
    description = ""
    trig_idx = desc_idx = sep_idx = None
    title = None
    for i, ln in enumerate(lines):
        s = ln.strip()
        if title is None and s.startswith("# "):
            title = s[2:].strip()
        if trig_idx is None and s.lower().startswith("triggers:"):
            triggers = [t.strip().lower() for t in ln.split(":", 1)[1].split(",") if t.strip()]
            trig_idx = i
        if desc_idx is None and s.lower().startswith("description:"):
            description = ln.split(":", 1)[1].strip()
            desc_idx = i
        if s == "---":
            sep_idx = i
            break
    if sep_idx is not None:
        body_lines = lines[sep_idx + 1:]
    else:                                   # no separator: keep everything except front-matter lines
        skip = {trig_idx, desc_idx}
        body_lines = [ln for i, ln in enumerate(lines) if i not in skip]
    return {"name": title or name, "triggers": triggers, "description": description,
            "body": "\n".join(body_lines).strip()}


def load() -> list[dict]:
    out = []
    if not _DIR.exists():
        return out
    for p in sorted(_DIR.glob("*.md")):
        try:
            mt = p.stat().st_mtime
            cached = _cache.get(p)
            if cached and cached[0] == mt:
                out.append(cached[1])
                continue
            parsed = _parse(p.read_text(encoding="utf-8"), p.stem)
            _cache[p] = (mt, parsed)
            out.append(parsed)
        except Exception:
            continue
    return out


def match(user_text: str, max_skills: int = 2) -> list[dict]:
    """Score skills by trigger-word hits AND token overlap with name/description/triggers.
    Trigger words alone are the worst matcher under paraphrase (research: −42.5% under vocab
    shift); adding description/name overlap makes routing far more robust at ~zero cost."""
    t = (user_text or "").lower()
    toks = {w for w in re.findall(r"\w+", t) if w not in _STOP and len(w) > 2}
    scored = []
    for s in load():
        hits = sum(1 for kw in s["triggers"] if kw and kw in t)
        vocab = set(re.findall(r"\w+", f"{s['name']} {s.get('description', '')} "
                                        f"{' '.join(s['triggers'])}".lower()))
        overlap = len(toks & (vocab - _STOP))
        score = hits * 3 + overlap
        if hits or overlap >= 2:          # require a real signal (not one incidental word)
            scored.append((score, s))
    scored.sort(key=lambda x: -x[0])
    return [s for _, s in scored[:max_skills]]


def block(skills: list[dict]) -> str:
    if not skills:
        return ""
    parts = [f"## {s['name']}\n{s['body']}" for s in skills]
    return ("Relevant how-to for this task — follow these steps and their tool choices:\n\n"
            + "\n\n".join(parts))
