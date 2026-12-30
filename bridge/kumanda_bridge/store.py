"""SQLite persistence: sessions, the event log (for replay/history), permissions and audit.

All calls happen on the event loop thread and are short, so plain sqlite3 is used.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from datetime import datetime, timezone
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
CREATE TABLE IF NOT EXISTS audit (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         TEXT NOT NULL,
    connection TEXT,
    action     TEXT NOT NULL,
    path       TEXT,
    detail     TEXT,
    result     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_by_ts ON audit(ts);
"""
_MAX_SEQ = 2**63 - 1  # SQLite's largest integer
AUDIT_MAX_ROWS = 10_000
TITLE_MAX_CHARS = 120
_CHANGING_KINDS = frozenset({"edit", "delete", "move"})
AUDIT_STARTED = "started"
# Keys that could carry file content, hashes, search text, terminal I/O or secrets (TASARIM §6).
_FORBIDDEN_AUDIT_KEYS = frozenset({
    "text", "content", "data", "body", "patch", "preview",
    "hash", "sha256", "md5", "digest", "version", "base_version", "baseversion",
    "query", "search",
    "input", "output",
    "key", "terminal_key", "terminalkey", "token", "secret", "password",
    "nonce", "grant", "mac", "hmac", "proof",
})
# Columns added after the first release; created on open when missing.
_SESSION_COLUMNS = {"backend": "TEXT", "model": "TEXT", "effort": "TEXT", "approval_mode": "TEXT",
                    "approval_duration": "TEXT", "approval_expires_at": "TEXT"}
_SESSION_FIELDS = {"state", "agent_session_id", "closed_at", "close_reason", *_SESSION_COLUMNS}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _check_audit_detail(value: Any) -> Any:
    """Validate that an audit detail object holds only safe metadata, never content or secrets."""
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key = str(k)
            if key.lower() in _FORBIDDEN_AUDIT_KEYS:
                raise ValueError(f"forbidden audit detail key: {key!r}")
            cleaned[key] = _check_audit_detail(v)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [_check_audit_detail(item) for item in value]
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    raise ValueError(f"unsupported audit detail value type: {type(value).__name__}")


class Store:
    def __init__(self, path: Path | str, *, audit_max_rows: int | None = None):
        self.path = str(path)
        self._audit_max_rows = audit_max_rows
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

    def session_digest(self, session_id: str) -> dict[str, Any]:
        """What a session list shows without opening the session: the first request and the last finished turn."""

        def one(sql: str, *args: Any) -> tuple[int, str, dict[str, Any]] | None:
            row = self._db.execute(
                f"SELECT seq, ts, payload FROM events WHERE session_id = ? AND {sql} LIMIT 1", (session_id, *args)
            ).fetchone()
            return None if row is None else (row["seq"], row["ts"], json.loads(row["payload"])["params"]["update"])

        first = one("kind = 'user_message_chunk' ORDER BY seq")
        end = one("kind = 'turn_end' ORDER BY seq DESC")
        title = None
        if first is not None:
            title = " ".join(str((first[2].get("content") or {}).get("text") or "").split())[:TITLE_MAX_CHARS] or None
        if end is None:
            return {"title": title, "lastTurn": None}
        seq, ts, update = end
        asked = one("kind = 'user_message_chunk' AND seq < ? ORDER BY seq DESC", seq)
        rows = self._db.execute(
            "SELECT payload FROM events WHERE session_id = ? AND kind = 'tool_call' AND seq > ? AND seq < ?",
            (session_id, asked[0] if asked else 0, seq),
        ).fetchall()
        changed: set[str] = set()
        for row in rows:
            call = json.loads(row["payload"])["params"]["update"]
            if call.get("kind") in _CHANGING_KINDS:
                changed.update(
                    str(place["path"]).replace("\\", "/").lower()
                    for place in call.get("locations") or []
                    if isinstance(place, Mapping) and place.get("path")
                )
        check = one("kind = 'verification' AND seq > ? ORDER BY seq DESC", seq)
        return {
            "title": title,
            "lastTurn": {
                "status": update.get("status"),
                "endedAt": ts,
                "durationMs": update.get("durationMs"),
                "changedFiles": len(changed),
                "verification": None if check is None else check[2].get("state"),
            },
        }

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

    # ---------------------------------------------------------------- audit

    @staticmethod
    def _audit(row: sqlite3.Row) -> dict[str, Any]:
        record = dict(row)
        if record["detail"] is not None:
            record["detail"] = json.loads(record["detail"])
        return record

    def _prune_audit(self) -> None:
        limit = AUDIT_MAX_ROWS if self._audit_max_rows is None else self._audit_max_rows
        if limit <= 0:
            return
        bounds = self._db.execute("SELECT MIN(id), MAX(id) FROM audit").fetchone()
        if bounds is not None and bounds[0] is not None and (bounds[1] - bounds[0] + 1) > limit:
            self._db.execute(
                "DELETE FROM audit WHERE id <= (SELECT id FROM audit ORDER BY id DESC LIMIT 1 OFFSET ?)",
                (limit,),
            )

    def add_audit(
        self,
        action: str,
        result: str,
        *,
        connection: str | None = None,
        path: str | None = None,
        detail: Mapping[str, Any] | None = None,
        ts: str | None = None,
    ) -> int:
        """Insert one audit row and trim the table to the newest ``AUDIT_MAX_ROWS`` entries."""
        detail_json = (
            None if detail is None else json.dumps(_check_audit_detail(detail), ensure_ascii=False)
        )
        cur = self._db.execute(
            "INSERT INTO audit (ts, connection, action, path, detail, result) VALUES (?, ?, ?, ?, ?, ?)",
            (ts or _utc_now(), connection, action, path, detail_json, result),
        )
        row_id = int(cur.lastrowid)
        self._prune_audit()
        return row_id

    def start_audit(
        self,
        action: str,
        *,
        connection: str | None = None,
        path: str | None = None,
        detail: Mapping[str, Any] | None = None,
        ts: str | None = None,
    ) -> int:
        """Insert a ``started`` audit row before a mutating action; raises on DB failure."""
        return self.add_audit(
            action,
            AUDIT_STARTED,
            connection=connection,
            path=path,
            detail=detail,
            ts=ts,
        )

    def update_audit(
        self,
        audit_id: int,
        result: str,
        *,
        detail: Mapping[str, Any] | None = None,
        path: str | None = None,
    ) -> bool:
        """Update an existing audit row after an action completes or fails."""
        sets = ["result = ?"]
        params: list[Any] = [result]
        if detail is not None:
            sets.append("detail = ?")
            params.append(json.dumps(_check_audit_detail(detail), ensure_ascii=False))
        if path is not None:
            sets.append("path = ?")
            params.append(path)
        params.append(audit_id)
        cur = self._db.execute(f"UPDATE audit SET {', '.join(sets)} WHERE id = ?", params)
        return cur.rowcount == 1

    def get_audit(self, audit_id: int) -> dict[str, Any] | None:
        row = self._db.execute("SELECT * FROM audit WHERE id = ?", (audit_id,)).fetchone()
        return self._audit(row) if row else None

    def list_audit(
        self,
        limit: int = 100,
        *,
        action: str | None = None,
        result: str | None = None,
        connection: str | None = None,
    ) -> list[dict[str, Any]]:
        """Newest ``limit`` audit rows, newest first."""
        if limit <= 0:
            return []
        clauses: list[str] = []
        params: list[Any] = []
        if action is not None:
            clauses.append("action = ?")
            params.append(action)
        if result is not None:
            clauses.append("result = ?")
            params.append(result)
        if connection is not None:
            clauses.append("connection = ?")
            params.append(connection)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        rows = self._db.execute(
            f"SELECT * FROM audit{where} ORDER BY id DESC LIMIT ?",
            params,
        ).fetchall()
        return [self._audit(r) for r in rows]

    def count_audit(self) -> int:
        return int(self._db.execute("SELECT COUNT(*) FROM audit").fetchone()[0])
