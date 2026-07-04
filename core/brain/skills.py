"""Skill loader — markdown how-to files in `skills/`. Each is a recipe the agent
follows for a class of task, written in terms of its actual tools. When the user's
request matches a skill's triggers, the skill body is injected into that turn (not
the cached system prompt, so caching holds). Files hot-reload on mtime change, so we
improve behavior by editing the .md from session logs — no code change, no restart.

Later these become the procedural-memory store (design §12, M3) where the agent
proposes its own edits.
"""
from __future__ import annotations

from core import config

_DIR = config.ROOT / "skills"
_cache: dict = {}          # path -> (mtime, parsed)


def _parse(text: str, name: str) -> dict:
    """Front-matter convention: an optional '# Title' and a 'triggers: a, b' line,
    terminated by a '---' separator; everything after '---' is the body. Robust to a
    missing separator: we still never inject the raw 'triggers:' line as body."""
    lines = text.splitlines()
    triggers: list[str] = []
    trig_idx = sep_idx = None
    title = None
    for i, ln in enumerate(lines):
        s = ln.strip()
        if title is None and s.startswith("# "):
            title = s[2:].strip()
        if trig_idx is None and s.lower().startswith("triggers:"):
            triggers = [t.strip().lower() for t in ln.split(":", 1)[1].split(",") if t.strip()]
            trig_idx = i
        if s == "---":
            sep_idx = i
            break
    if sep_idx is not None:
        body_lines = lines[sep_idx + 1:]
    else:                                   # no separator: keep everything except the triggers line
        body_lines = [ln for i, ln in enumerate(lines) if i != trig_idx]
    return {"name": title or name, "triggers": triggers, "body": "\n".join(body_lines).strip()}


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
    t = (user_text or "").lower()
    scored = []
    for s in load():
        hits = sum(1 for kw in s["triggers"] if kw and kw in t)
        if hits:
            scored.append((hits, s))
    scored.sort(key=lambda x: -x[0])
    return [s for _, s in scored[:max_skills]]


def block(skills: list[dict]) -> str:
    if not skills:
        return ""
    parts = [f"## {s['name']}\n{s['body']}" for s in skills]
    return ("Relevant how-to for this task — follow these steps and their tool choices:\n\n"
            + "\n\n".join(parts))
