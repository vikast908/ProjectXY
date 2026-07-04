"""sqlite-backed persistence: sessions, conversation turns, and an action log (design §11).

A conversation is a **session** (ChatGPT-style). Turns belong to a session; the
overlay lists past sessions in a sidebar and can view/resume any of them.

One connection is shared across threads (check_same_thread=False), so a single
`_lock` serializes every access — otherwise concurrent execute()+commit() on the
same connection (e.g. a tool result logged from a worker thread while a turn writes)
can raise 'recursive use of cursors' or corrupt a transaction.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from typing import Optional

from core import config


class Store:
    def __init__(self, path: Optional[str] = None):
        self._lock = threading.Lock()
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
                title TEXT
            );
            CREATE TABLE IF NOT EXISTS turns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                session_id INTEGER,          -- NULL only in legacy DBs (see _migrate_orphans)
                role TEXT NOT NULL,          -- user | assistant
                text TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                tool TEXT NOT NULL,
                args TEXT,
                status TEXT,                 -- done | denied | canceled | error
                result TEXT
            );
            """
        )
        # Migration for pre-sessions DBs whose `turns` predates the session_id column.
        cols = [r["name"] for r in self.conn.execute("PRAGMA table_info(turns)")]
        if "session_id" not in cols:
            self.conn.execute("ALTER TABLE turns ADD COLUMN session_id INTEGER")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_turns_session ON turns(session_id, id)")
        self.conn.commit()
        self._migrate_orphans()

    def _migrate_orphans(self) -> None:
        """Fold any pre-sessions turns (session_id IS NULL) into one legacy session
        so nothing you said before this upgrade is lost. Idempotent: no-op once done."""
        row = self.conn.execute(
            "SELECT COUNT(*) AS n, MIN(ts) AS t FROM turns WHERE session_id IS NULL"
        ).fetchone()
        if not row or not row["n"]:
            return
        cur = self.conn.execute(
            "INSERT INTO sessions(started_at, title) VALUES (?,?)",
            (row["t"] or time.time(), "Earlier conversation"),
        )
        sid = cur.lastrowid
        first = self.conn.execute(
            "SELECT text FROM turns WHERE session_id IS NULL AND role='user' ORDER BY id LIMIT 1"
        ).fetchone()
        if first and first["text"]:
            self.conn.execute("UPDATE sessions SET title=? WHERE id=?", (first["text"][:80], sid))
        self.conn.execute("UPDATE turns SET session_id=? WHERE session_id IS NULL", (sid,))
        self.conn.commit()

    # --- sessions -------------------------------------------------------
    def start_session(self, title: str = "") -> int:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO sessions(started_at, title) VALUES (?,?)",
                (time.time(), (title or "").strip()[:80]),
            )
            self.conn.commit()
            return cur.lastrowid

    def list_sessions(self, limit: int = 200) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT s.id, s.started_at, s.title,
                       (SELECT COUNT(*) FROM turns t WHERE t.session_id = s.id) AS count,
                       (SELECT MAX(ts) FROM turns t WHERE t.session_id = s.id) AS last_ts
                FROM sessions s
                ORDER BY COALESCE(last_ts, s.started_at) DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [{
            "id": r["id"],
            "title": (r["title"] or "").strip() or "New conversation",
            "started_at": r["started_at"],
            "last_ts": r["last_ts"] or r["started_at"],
            "count": r["count"],
        } for r in rows]

    def delete_session(self, session_id: int) -> None:
        with self._lock:
            self.conn.execute("DELETE FROM turns WHERE session_id=?", (session_id,))
            self.conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))
            self.conn.commit()

    # --- turns ----------------------------------------------------------
    def add_turn(self, session_id: int, role: str, text: str) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO turns(ts, session_id, role, text) VALUES (?,?,?,?)",
                (time.time(), session_id, role, text),
            )
            self.conn.commit()

    def session_turns(self, session_id: int) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT role, text FROM turns WHERE session_id=? ORDER BY id", (session_id,)
            ).fetchall()
        return [{"role": r["role"], "text": r["text"]} for r in rows]

    def recent_turns(self, session_id: Optional[int], limit: int = 40) -> list[dict]:
        if session_id is None:
            return []
        with self._lock:
            rows = self.conn.execute(
                "SELECT role, text FROM turns WHERE session_id=? ORDER BY id DESC LIMIT ?",
                (session_id, limit),
            ).fetchall()
        return [{"role": r["role"], "text": r["text"]} for r in reversed(rows)]

    # --- actions --------------------------------------------------------
    def log_action(self, tool: str, args: str, status: str, result: str = "") -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO actions(ts, tool, args, status, result) VALUES (?,?,?,?,?)",
                (time.time(), tool, args, status, result[:2000]),
            )
            self.conn.commit()

    def close(self) -> None:
        with self._lock:
            self.conn.close()
