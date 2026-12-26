"""sqlite-backed persistence (design §11 + §12 memory).

Stores: sessions + turns + action log, and the four memory stores —
  • facts   (mem_facts)   — semantic: durable user/env/world facts
  • sessions (+ summary)  — episodic: full turns, LLM-summarized, FTS5-searchable
  • skills                — procedural: live as skills/*.md (see core.brain.skills), not here
  • lessons (mem_lessons) — task/action corrections so mistakes aren't repeated

One connection is shared across threads (check_same_thread=False), so a single
`_lock` serializes every access — otherwise concurrent execute()+commit() on the
same connection can raise 'recursive use of cursors' or corrupt a transaction.
"""
from __future__ import annotations

import difflib
import re
import sqlite3
import threading
import time
from typing import Optional

from core import config

_DEDUP_RATIO = 0.82   # facts/lessons this similar to an existing one are treated as duplicates


def _tokens(s: str) -> list[str]:
    return re.findall(r"\w+", (s or "").lower())


class Store:
    def __init__(self, path: Optional[str] = None):
        self._lock = threading.Lock()
        self._fts = False
        self.conn = sqlite3.connect(str(path or config.DB_PATH), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self._init()   # construction is single-threaded → no lock needed here

    def _init(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at REAL NOT NULL,
                title TEXT,
                summary TEXT
            );
            CREATE TABLE IF NOT EXISTS turns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                session_id INTEGER,          -- NULL only in legacy DBs (see _migrate_orphans)
                role TEXT NOT NULL,          -- user | assistant
                text TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS requests (
                request_id TEXT PRIMARY KEY,
                created REAL NOT NULL,
                accepted INTEGER
            );
            CREATE TABLE IF NOT EXISTS actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL, tool TEXT NOT NULL, args TEXT, status TEXT, result TEXT
            );
            CREATE TABLE IF NOT EXISTS mem_facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                kind TEXT NOT NULL,          -- user | env | world
                text TEXT NOT NULL,
                weight REAL DEFAULT 1.0,
                source_session INTEGER
            );
            CREATE TABLE IF NOT EXISTS mem_lessons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                context TEXT,
                mistake TEXT NOT NULL,
                correction TEXT NOT NULL,
                tool TEXT,
                hits INTEGER DEFAULT 0,
                source_session INTEGER
            );
            """
        )
        # Migrations for older DBs.
        tcols = [r["name"] for r in self.conn.execute("PRAGMA table_info(turns)")]
        if "session_id" not in tcols:
            self.conn.execute("ALTER TABLE turns ADD COLUMN session_id INTEGER")
        scols = [r["name"] for r in self.conn.execute("PRAGMA table_info(sessions)")]
        if "summary" not in scols:
            self.conn.execute("ALTER TABLE sessions ADD COLUMN summary TEXT")
        # M-plus: retrieval-key enrichment (keywords) + validity columns for
        # UPDATE/supersede consolidation (Mem0/Graphiti-lite), all additive.
        self._ensure_col("mem_facts", "keywords", "TEXT")
        self._ensure_col("mem_facts", "valid_to", "REAL")          # NULL = current fact
        self._ensure_col("mem_facts", "superseded_by", "INTEGER")  # id that replaced it
        self._ensure_col("mem_lessons", "keywords", "TEXT")
        self.conn.execute(                                          # small key/value store (profile, etc.)
            "CREATE TABLE IF NOT EXISTS mem_kv (key TEXT PRIMARY KEY, value TEXT, ts REAL)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_turns_session ON turns(session_id, id)")
        try:                                # FTS5 for episodic recall (graceful if unavailable)
            self.conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS turns_fts USING fts5(text, session_id UNINDEXED)")
            self._fts = True
        except sqlite3.OperationalError:
            self._fts = False
        self.conn.commit()
        self._migrate_orphans()
        self._backfill_fts()

    def _ensure_col(self, table: str, col: str, decl: str) -> None:
        cols = [r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")]
        if col not in cols:
            self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")

    # --- key/value (synthesized profile, etc.) --------------------------
    def kv_get(self, key: str) -> str:
        with self._lock:
            row = self.conn.execute("SELECT value FROM mem_kv WHERE key=?", (key,)).fetchone()
        return (row["value"] or "") if row else ""

    def kv_set(self, key: str, value: str) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO mem_kv(key, value, ts) VALUES (?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, ts=excluded.ts",
                (key, value, time.time()))
            self.conn.commit()

    def _migrate_orphans(self) -> None:
        """Fold any pre-sessions turns (session_id IS NULL) into one legacy session. Idempotent."""
        row = self.conn.execute(
            "SELECT COUNT(*) AS n, MIN(ts) AS t FROM turns WHERE session_id IS NULL"
        ).fetchone()
        if not row or not row["n"]:
            return
        cur = self.conn.execute("INSERT INTO sessions(started_at, title) VALUES (?,?)",
                                (row["t"] or time.time(), "Earlier conversation"))
        sid = cur.lastrowid
        first = self.conn.execute(
            "SELECT text FROM turns WHERE session_id IS NULL AND role='user' ORDER BY id LIMIT 1"
        ).fetchone()
        if first and first["text"]:
            self.conn.execute("UPDATE sessions SET title=? WHERE id=?", (first["text"][:80], sid))
        self.conn.execute("UPDATE turns SET session_id=? WHERE session_id IS NULL", (sid,))
        self.conn.commit()

    def _backfill_fts(self) -> None:
        if not self._fts:
            return
        if self.conn.execute("SELECT COUNT(*) AS n FROM turns_fts").fetchone()["n"]:
            return
        rows = self.conn.execute("SELECT id, session_id, text FROM turns").fetchall()
        if rows:
            self.conn.executemany(
                "INSERT INTO turns_fts(rowid, text, session_id) VALUES (?,?,?)",
                [(r["id"], r["text"], r["session_id"]) for r in rows])
            self.conn.commit()

    # --- sessions -------------------------------------------------------
    def start_session(self, title: str = "") -> int:
        with self._lock:
            cur = self.conn.execute("INSERT INTO sessions(started_at, title) VALUES (?,?)",
                                    (time.time(), (title or "").strip()[:80]))
            self.conn.commit()
            return cur.lastrowid

    def set_session_summary(self, session_id: int, summary: str) -> None:
        with self._lock:
            self.conn.execute("UPDATE sessions SET summary=? WHERE id=?",
                              (summary.strip()[:600], session_id))
            self.conn.commit()

    def session_summary(self, session_id: int) -> str:
        with self._lock:
            row = self.conn.execute("SELECT summary FROM sessions WHERE id=?", (session_id,)).fetchone()
        return (row["summary"] or "") if row else ""

    def list_sessions(self, limit: int = 200) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT s.id, s.started_at, s.title, s.summary,
                       (SELECT COUNT(*) FROM turns t WHERE t.session_id = s.id) AS count,
                       (SELECT MAX(ts) FROM turns t WHERE t.session_id = s.id) AS last_ts
                FROM sessions s
                ORDER BY COALESCE(last_ts, s.started_at) DESC
                LIMIT ?
                """, (limit,)).fetchall()
        return [{
            "id": r["id"], "title": (r["title"] or "").strip() or "New conversation",
            "summary": r["summary"] or "", "started_at": r["started_at"],
            "last_ts": r["last_ts"] or r["started_at"], "count": r["count"],
        } for r in rows]

    def has_session(self, session_id: int) -> bool:
        with self._lock:
            return self.conn.execute("SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone() is not None

    def delete_session(self, session_id: int) -> None:
        with self._lock:
            if self._fts:
                ids = [r["id"] for r in self.conn.execute(
                    "SELECT id FROM turns WHERE session_id=?", (session_id,))]
                if ids:
                    self.conn.executemany("DELETE FROM turns_fts WHERE rowid=?", [(i,) for i in ids])
            self.conn.execute("DELETE FROM turns WHERE session_id=?", (session_id,))
            self.conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))
            self.conn.commit()

    # --- turns ----------------------------------------------------------
    def add_turn(self, session_id: int, role: str, text: str) -> None:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO turns(ts, session_id, role, text) VALUES (?,?,?,?)",
                (time.time(), session_id, role, text))
            if self._fts:
                self.conn.execute("INSERT INTO turns_fts(rowid, text, session_id) VALUES (?,?,?)",
                                  (cur.lastrowid, text, session_id))
            self.conn.commit()

    def session_turns(self, session_id: int) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, role, text, ts FROM turns WHERE session_id=? ORDER BY id", (session_id,)).fetchall()
        return [{"id": r["id"], "role": r["role"], "text": r["text"], "ts": r["ts"]} for r in rows]

    def recent_turns(self, session_id: Optional[int], limit: int = 40) -> list[dict]:
        if session_id is None:
            return []
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, role, text, ts FROM turns WHERE session_id=? ORDER BY id DESC LIMIT ?",
                (session_id, limit)).fetchall()
        return [{"id": r["id"], "role": r["role"], "text": r["text"], "ts": r["ts"]} for r in reversed(rows)]

    def search_turns(self, query: str, limit: int = 6) -> list[dict]:
        """Episodic recall over ALL past turns. FTS5 when available, else LIKE."""
        toks = _tokens(query)
        if not toks:
            return []
        with self._lock:
            try:
                if self._fts:
                    # ORDER BY rank => FTS5 bm25 relevance (best matches first), not
                    # arbitrary rowid order. OR across tokens keeps recall broad.
                    rows = self.conn.execute(
                        "SELECT rowid AS id, session_id, text FROM turns_fts WHERE turns_fts MATCH ? "
                        "ORDER BY rank LIMIT ?",
                        (" OR ".join(f'"{t}"' for t in toks), limit)).fetchall()
                else:
                    like = "%" + max(toks, key=len) + "%"
                    rows = self.conn.execute(
                        "SELECT id, session_id, text FROM turns WHERE text LIKE ? ORDER BY id DESC LIMIT ?",
                        (like, limit)).fetchall()
            except sqlite3.OperationalError:
                return []
        return [{"id": r["id"], "session_id": r["session_id"], "text": r["text"]} for r in rows]

    # --- facts (semantic) ----------------------------------------------
    def add_fact(self, kind: str, text: str, weight: float = 1.0,
                 source_session: Optional[int] = None, keywords: str = "") -> int:
        text = (text or "").strip()
        if not text:
            return -1
        with self._lock:
            existing = self.conn.execute(
                "SELECT id, text FROM mem_facts WHERE kind=? AND valid_to IS NULL", (kind,)).fetchall()
            for r in existing:                       # cheap near-identical dedup; semantic
                if difflib.SequenceMatcher(None, text.lower(), r["text"].lower()).ratio() >= _DEDUP_RATIO:
                    return r["id"]                   # merge/contradiction handled by mind.reflect (LLM)
            cur = self.conn.execute(
                "INSERT INTO mem_facts(ts, kind, text, weight, source_session, keywords) VALUES (?,?,?,?,?,?)",
                (time.time(), kind, text[:400], weight, source_session, (keywords or "")[:300]))
            self.conn.execute(                       # cap: keep current facts preferentially
                "DELETE FROM mem_facts WHERE id NOT IN "
                "(SELECT id FROM mem_facts ORDER BY (valid_to IS NULL) DESC, weight DESC, id DESC LIMIT ?)",
                (config.MEM_FACTS_MAX,))
            self.conn.commit()
            return cur.lastrowid

    def get_facts(self, limit: int = 500, include_superseded: bool = False) -> list[dict]:
        where = "" if include_superseded else "WHERE valid_to IS NULL"
        with self._lock:
            rows = self.conn.execute(
                f"SELECT id, ts, kind, text, weight, keywords, source_session FROM mem_facts {where} "
                "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def facts_like(self, kind: str, text: str, limit: int = 6) -> list[dict]:
        """Current facts sharing tokens with `text` — the consolidation prefilter, so
        the LLM only reconciles a candidate against its plausible neighbors (cheap)."""
        toks = set(_tokens(text))
        if not toks:
            return []
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, kind, text, keywords FROM mem_facts WHERE valid_to IS NULL").fetchall()
        scored = []
        for r in rows:
            ov = len(toks & set(_tokens(f"{r['text']} {r['keywords'] or ''}")))
            if ov:
                scored.append((ov + (1 if r["kind"] == kind else 0), dict(r)))
        scored.sort(key=lambda x: -x[0])
        return [d for _, d in scored[:limit]]

    def update_fact(self, fact_id: int, text: Optional[str] = None,
                    keywords: Optional[str] = None) -> None:
        sets, vals = [], []
        if text is not None:
            sets.append("text=?"); vals.append(text.strip()[:400])
        if keywords is not None:
            sets.append("keywords=?"); vals.append((keywords or "")[:300])
        if not sets:
            return
        sets.append("ts=?"); vals.append(time.time())
        vals.append(fact_id)
        with self._lock:
            self.conn.execute(f"UPDATE mem_facts SET {', '.join(sets)} WHERE id=?", vals)
            self.conn.commit()

    def supersede_fact(self, old_id: int, kind: str, text: str, keywords: str = "",
                       source_session: Optional[int] = None) -> int:
        """Insert `text` as the current fact and mark `old_id` superseded (kept as history
        for 'what changed'). Returns the new fact id."""
        text = (text or "").strip()
        if not text:
            return -1
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO mem_facts(ts, kind, text, weight, source_session, keywords) VALUES (?,?,?,?,?,?)",
                (time.time(), kind, text[:400], 1.0, source_session, (keywords or "")[:300]))
            new_id = cur.lastrowid
            self.conn.execute("UPDATE mem_facts SET valid_to=?, superseded_by=? WHERE id=?",
                              (time.time(), new_id, old_id))
            self.conn.commit()
            return new_id

    def delete_fact(self, fact_id: int) -> None:
        with self._lock:
            self.conn.execute("DELETE FROM mem_facts WHERE id=?", (fact_id,))
            self.conn.commit()

    # --- lessons (task/action corrections) -----------------------------
    def add_lesson(self, mistake: str, correction: str, context: str = "", tool: str = "",
                   source_session: Optional[int] = None, keywords: str = "") -> int:
        mistake, correction = (mistake or "").strip(), (correction or "").strip()
        if not mistake or not correction:
            return -1
        with self._lock:
            existing = self.conn.execute("SELECT id, mistake, correction FROM mem_lessons").fetchall()
            for r in existing:
                a = difflib.SequenceMatcher(None, mistake.lower(), r["mistake"].lower()).ratio()
                b = difflib.SequenceMatcher(None, correction.lower(), r["correction"].lower()).ratio()
                if (a + b) / 2 >= _DEDUP_RATIO:
                    self.conn.execute("UPDATE mem_lessons SET hits=hits+1 WHERE id=?", (r["id"],))
                    self.conn.commit()
                    return r["id"]
            cur = self.conn.execute(
                "INSERT INTO mem_lessons(ts, context, mistake, correction, tool, source_session, keywords)"
                " VALUES (?,?,?,?,?,?,?)",
                (time.time(), context[:300], mistake[:400], correction[:400], tool, source_session,
                 (keywords or "")[:300]))
            self.conn.execute(
                "DELETE FROM mem_lessons WHERE id NOT IN "
                "(SELECT id FROM mem_lessons ORDER BY hits DESC, id DESC LIMIT ?)",
                (config.MEM_LESSONS_MAX,))
            self.conn.commit()
            return cur.lastrowid

    def get_lessons(self, limit: int = 500) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, ts, context, mistake, correction, tool, hits, keywords, source_session FROM mem_lessons "
                "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def bump_lesson_hits(self, lesson_id: int) -> None:
        with self._lock:
            self.conn.execute("UPDATE mem_lessons SET hits=hits+1 WHERE id=?", (lesson_id,))
            self.conn.commit()

    # --- daily maintenance (design §12 refinement, 2026-07-06) ----------
    def prune_memory(self, days: int) -> dict:
        """Drop memory that no longer earns its space: facts superseded more than `days` ago
        (supersede history is kept that long for 'what changed') and never-hit lessons older
        than `days`. Returns counts for the trace."""
        cutoff = time.time() - days * 86400
        with self._lock:
            nf = self.conn.execute(
                "DELETE FROM mem_facts WHERE valid_to IS NOT NULL AND valid_to < ?",
                (cutoff,)).rowcount
            nl = self.conn.execute(
                "DELETE FROM mem_lessons WHERE hits = 0 AND ts < ?", (cutoff,)).rowcount
            self.conn.commit()
        return {"facts_pruned": nf, "lessons_pruned": nl}

    def delete_lesson(self, lesson_id: int) -> None:
        with self._lock:
            self.conn.execute("DELETE FROM mem_lessons WHERE id=?", (lesson_id,))
            self.conn.commit()

    def mem_counts(self) -> dict:
        with self._lock:
            f = self.conn.execute("SELECT COUNT(*) AS n FROM mem_facts").fetchone()["n"]
            l = self.conn.execute("SELECT COUNT(*) AS n FROM mem_lessons").fetchone()["n"]
            s = self.conn.execute("SELECT COUNT(*) AS n FROM sessions").fetchone()["n"]
        return {"facts": f, "lessons": l, "sessions": s}

    # --- actions --------------------------------------------------------
    def reserve_request(self, request_id: str) -> bool:
        """Record intent before dispatch. No text, parameters or credentials."""
        with self._lock, self.conn:
            row = self.conn.execute(
                "INSERT OR IGNORE INTO requests(request_id,created) VALUES (?,?)",
                (request_id, time.time()))
            return row.rowcount == 1

    def finish_request(self, request_id: str, accepted: bool):
        with self._lock, self.conn:
            self.conn.execute("UPDATE requests SET accepted=? WHERE request_id=?",
                              (int(accepted), request_id))
            self.conn.execute("DELETE FROM requests WHERE created < ?", (time.time() - 86400 * 30,))

    def log_action(self, tool: str, args: str, status: str, result: str = "") -> None:
        if not config.VERBOSE_DIAGNOSTICS:
            args, result = "{}", ""
        with self._lock:
            self.conn.execute(
                "INSERT INTO actions(ts, tool, args, status, result) VALUES (?,?,?,?,?)",
                (time.time(), tool, args, status, result[:2000]))
            self.conn.commit()

    def close(self) -> None:
        with self._lock:
            self.conn.close()
