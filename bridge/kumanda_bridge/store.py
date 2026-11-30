"""SQLite persistence: sessions, the event log (for replay/history) and permissions.

All calls happen on the event loop thread and are short, so plain sqlite3 is used.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id               TEXT PRIMARY KEY,
    agent            TEXT NOT NULL,
    cwd              TEXT NOT NULL,
    state            TEXT NOT NULL,
    agent_session_id TEXT,
    created_at       TEXT NOT NULL,
    closed_at        TEXT,
    close_reason     TEXT
);
CREATE TABLE IF NOT EXISTS events (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT,
    ts         TEXT NOT NULL,
    kind       TEXT NOT NULL,
    payload    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_by_session ON events(session_id, seq);
CREATE TABLE IF NOT EXISTS permissions (
    id           TEXT PRIMARY KEY,
    session_id   TEXT NOT NULL,
    tool_call_id TEXT,
    request      TEXT NOT NULL,
    status       TEXT NOT NULL,
    option_id    TEXT,
    decided_by   TEXT,
    note         TEXT,
    created_at   TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    resolved_at  TEXT
);
CREATE INDEX IF NOT EXISTS permissions_by_status ON permissions(status, created_at);
"""
_MAX_SEQ = 2**63 - 1  # SQLite's largest integer
# Columns added after the first release; created on open when missing.
_SESSION_COLUMNS = {"backend": "TEXT", "model": "TEXT", "effort": "TEXT", "approval_mode": "TEXT",
                    "approval_duration": "TEXT", "approval_expires_at": "TEXT"}
_SESSION_FIELDS = {"state", "agent_session_id", "closed_at", "close_reason", *_SESSION_COLUMNS}


class Store:
    def __init__(self, path: Path | str):
        self.path = str(path)
        self._db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        if self.path != ":memory:":
            self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)
        existing = {row["name"] for row in self._db.execute("PRAGMA table_info(sessions)")}
        for column, kind in _SESSION_COLUMNS.items():
            if column not in existing:
                self._db.execute(f"ALTER TABLE sessions ADD COLUMN {column} {kind}")

    def close(self) -> None:
        self._db.close()

    # ------------------------------------------------------------- sessions

    def create_session(
        self,
        session_id: str,
        agent: str,
        cwd: str,
        created_at: str,
        *,
        backend: str | None = None,
        model: str | None = None,
        effort: str | None = None,
    ) -> None:
        self._db.execute(
            "INSERT INTO sessions (id, agent, cwd, state, created_at, backend, model, effort)"
            " VALUES (?, ?, ?, 'starting', ?, ?, ?, ?)",
            (session_id, agent, cwd, created_at, backend, model, effort),
        )

    def update_session(self, session_id: str, **fields: Any) -> None:
        unknown = set(fields) - _SESSION_FIELDS
        if unknown:
            raise ValueError(f"unknown session fields: {unknown}")
        if not fields:
            return
        assignments = ", ".join(f"{k} = ?" for k in fields)
        self._db.execute(f"UPDATE sessions SET {assignments} WHERE id = ?", (*fields.values(), session_id))

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        row = self._db.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return dict(row) if row else None

    def list_sessions(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT * FROM sessions ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    def open_sessions(self) -> list[dict[str, Any]]:
        rows = self._db.execute("SELECT * FROM sessions WHERE state != 'closed'").fetchall()
        return [dict(r) for r in rows]

    # --------------------------------------------------------------- events

    def append_event(self, session_id: str | None, kind: str, ts: str, message: dict[str, Any]) -> int:
        """Store a server->client message; returns its seq (stored without seq)."""
        cur = self._db.execute(
            "INSERT INTO events (session_id, ts, kind, payload) VALUES (?, ?, ?, ?)",
            (session_id, ts, kind, json.dumps(message, ensure_ascii=False)),
        )
        return int(cur.lastrowid)

    @staticmethod
    def _event(row: sqlite3.Row) -> dict[str, Any]:
        message = json.loads(row["payload"])
        message["params"]["seq"] = row["seq"]
        return message

    def events_after(self, after_seq: int | None, limit: int) -> list[dict[str, Any]]:
        """The newest `limit` events with seq > after_seq (all events if None), oldest first."""
        if limit <= 0:
            return []
        rows = self._db.execute(
            "SELECT seq, payload FROM events WHERE seq > ? ORDER BY seq DESC LIMIT ?",
            (after_seq or 0, limit),
        ).fetchall()
        return [self._event(r) for r in reversed(rows)]

    def count_events_after(self, after_seq: int | None) -> int:
        return int(self._db.execute("SELECT COUNT(*) FROM events WHERE seq > ?", (after_seq or 0,)).fetchone()[0])

    def session_events(self, session_id: str) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT seq, payload FROM events WHERE session_id = ? ORDER BY seq", (session_id,)
        ).fetchall()
        return [self._event(r) for r in rows]

    def session_events_page(
        self, session_id: str, before_seq: int | None, limit: int
    ) -> tuple[list[dict[str, Any]], bool]:
        """The session's newest `limit` events with seq < before_seq (no bound if None),
        oldest first, and whether older events remain."""
        rows = self._db.execute(
            "SELECT seq, payload FROM events WHERE session_id = ? AND seq < ? ORDER BY seq DESC LIMIT ?",
            (session_id, before_seq if before_seq is not None else _MAX_SEQ, limit + 1),
        ).fetchall()
        return [self._event(r) for r in reversed(rows[:limit])], len(rows) > limit

    def latest_seq(self) -> int:
        return int(self._db.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()[0])

    # ---------------------------------------------------------- permissions

    def create_permission(
        self,
        permission_id: str,
        session_id: str,
        tool_call_id: str | None,
        request_params: dict[str, Any],
        created_at: str,
        expires_at: str,
    ) -> None:
        self._db.execute(
            "INSERT INTO permissions (id, session_id, tool_call_id, request, status, created_at, expires_at)"
            " VALUES (?, ?, ?, ?, 'pending', ?, ?)",
            (permission_id, session_id, tool_call_id, json.dumps(request_params, ensure_ascii=False), created_at, expires_at),
        )

    def get_permission(self, permission_id: str) -> dict[str, Any] | None:
        row = self._db.execute("SELECT * FROM permissions WHERE id = ?", (permission_id,)).fetchone()
        return self._permission(row) if row else None

    @staticmethod
    def _permission(row: sqlite3.Row) -> dict[str, Any]:
        record = dict(row)
        record["request"] = json.loads(record["request"])
        return record

    def resolve_permission(
        self, permission_id: str, option_id: str, decided_by: str, note: str | None, resolved_at: str
    ) -> bool:
        """Atomically move pending -> resolved. False if it was already resolved."""
        cur = self._db.execute(
            "UPDATE permissions SET status = 'resolved', option_id = ?, decided_by = ?, note = ?, resolved_at = ?"
            " WHERE id = ? AND status = 'pending'",
            (option_id, decided_by, note, resolved_at, permission_id),
        )
        return cur.rowcount == 1

    def pending_permissions(self, session_id: str | None = None) -> list[dict[str, Any]]:
        if session_id is None:
            rows = self._db.execute(
                "SELECT * FROM permissions WHERE status = 'pending' ORDER BY created_at"
            ).fetchall()
        else:
            rows = self._db.execute(
                "SELECT * FROM permissions WHERE status = 'pending' AND session_id = ? ORDER BY created_at",
                (session_id,),
            ).fetchall()
        return [self._permission(r) for r in rows]
