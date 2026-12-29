"""Tests for the SQLite audit table, Store methods, retention, secrecy, and `audit` CLI."""

from __future__ import annotations

import io
import json
import sqlite3
import sys

import pytest

from kumanda_bridge import __main__ as cli
from kumanda_bridge import store as store_mod
from kumanda_bridge.store import AUDIT_MAX_ROWS, AUDIT_STARTED, Store
from kumanda_bridge.switches import read_terminal_key


class FakeTty(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_audit_table_added_to_older_database(tmp_path):
    path = tmp_path / "kumanda.db"
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE sessions (id TEXT PRIMARY KEY, agent TEXT NOT NULL, cwd TEXT NOT NULL, state TEXT NOT NULL,"
        " agent_session_id TEXT, created_at TEXT NOT NULL, closed_at TEXT, close_reason TEXT)"
    )
    db.commit()
    db.close()

    store = Store(path)
    try:
        cols = [row["name"] for row in store._db.execute("PRAGMA table_info(audit)")]
        assert cols == ["id", "ts", "connection", "action", "path", "detail", "result"]
        row_id = store.add_audit("files/read", "ok", connection="c1", path="C:\\proj\\a.txt", detail={"size": 12})
        row = store.get_audit(row_id)
        assert row is not None
        assert row["action"] == "files/read"
        assert row["detail"] == {"size": 12}
    finally:
        store.close()


def test_start_and_update_audit_lifecycle(tmp_path):
    store = Store(tmp_path / "kumanda.db")
    try:
        row_id = store.start_audit(
            "files/write",
            connection="conn1",
            path="C:\\proj\\note.txt",
            detail={"size": 42},
            ts="2026-12-30T00:00:00.000Z",
        )
        started = store.get_audit(row_id)
        assert started == {
            "id": row_id,
            "ts": "2026-12-30T00:00:00.000Z",
            "connection": "conn1",
            "action": "files/write",
            "path": "C:\\proj\\note.txt",
            "detail": {"size": 42},
            "result": AUDIT_STARTED,
        }

        # Updating result without detail preserves existing detail.
        assert store.update_audit(row_id, "ok") is True
        after = store.get_audit(row_id)
        assert after is not None and after["result"] == "ok" and after["detail"] == {"size": 42}

        # Updating detail and resolved path replaces them.
        assert store.update_audit(row_id, "error", detail={"size": 42, "reason": "in_use"}, path="C:\\proj\\real.txt")
        updated = store.get_audit(row_id)
        assert updated is not None
        assert updated["result"] == "error"
        assert updated["path"] == "C:\\proj\\real.txt"
        assert updated["detail"] == {"size": 42, "reason": "in_use"}

        assert store.update_audit(999999, "ok") is False
    finally:
        store.close()


def test_audit_retention_keeps_newest_rows(tmp_path, monkeypatch):
    assert AUDIT_MAX_ROWS == 10_000
    monkeypatch.setattr(store_mod, "AUDIT_MAX_ROWS", 5)
    store = Store(tmp_path / "kumanda.db")
    try:
        ids = [store.add_audit("files/read", "ok", detail={"count": i}) for i in range(12)]
        assert store.count_audit() == 5
        kept = store.list_audit(20)
        assert [r["id"] for r in kept] == list(reversed(ids[-5:]))
        assert [r["detail"]["count"] for r in kept] == [11, 10, 9, 8, 7]

        # Works cleanly even when id values have gaps.
        store._db.execute("DELETE FROM audit WHERE id = ?", (ids[-3],))
        new_id = store.add_audit("files/read", "ok", detail={"count": 99})
        assert store.count_audit() == 5
        assert store.get_audit(new_id) is not None
        new_id2 = store.add_audit("files/read", "ok", detail={"count": 100})
        assert store.count_audit() == 5
        assert store.get_audit(ids[-5]) is None
        assert store.get_audit(new_id2) is not None
    finally:
        store.close()


def test_audit_filtering_and_ordering(tmp_path):
    store = Store(tmp_path / "kumanda.db")
    try:
        store.add_audit("files/read", "ok", connection="c1", path="C:\\p\\a.py", detail={"size": 10})
        store.add_audit("files/write", "refused", connection="c1", path="C:\\p\\.env", detail={"reason": "secret_file"})
        store.add_audit("terminal/open", "ok", connection="c2", path="C:\\p", detail={"cols": 80, "rows": 24})
        store.add_audit("files/read", "ok", connection="c2", path="C:\\p\\b.py", detail={"size": 20})

        assert [r["action"] for r in store.list_audit(2)] == ["files/read", "terminal/open"]
        assert [r["path"] for r in store.list_audit(10, action="files/read")] == ["C:\\p\\b.py", "C:\\p\\a.py"]
        assert len(store.list_audit(10, result="refused")) == 1
        assert len(store.list_audit(10, connection="c1")) == 2
        assert store.list_audit(0) == []
    finally:
        store.close()


def test_no_content_in_audit_or_log(tmp_path, monkeypatch, capsys, caplog):
    """Forbidden content/secret keys are refused by Store, and real CLI switch/audit flows
    never leak marker secrets or keys into kumanda.db or logs."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    db_path = data_dir / "kumanda.db"
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(f"[storage]\ndata_dir = '{data_dir}'\n", encoding="utf-8")

    markers = {
        "text": "SECRET_FILE_TEXT_MARKER_991",
        "content": "SECRET_CONTENT_MARKER_992",
        "sha256": "deadbeef" * 8,
        "version": "h:" + "cafebabe" * 8,
        "query": "SECRET_SEARCH_QUERY_993",
        "input": "SECRET_TERM_INPUT_994",
        "output": "SECRET_TERM_OUTPUT_995",
        "key": "SECRET_TERM_KEY_996",
        "nonce": "SECRET_NONCE_997",
        "grant": "SECRET_GRANT_998",
        "token": "SECRET_ACCESS_TOKEN_999",
    }

    store = Store(db_path)
    try:
        for bad_key, marker in markers.items():
            with pytest.raises(ValueError, match="forbidden audit detail key"):
                store.add_audit("files/write", "ok", detail={bad_key: marker})
            with pytest.raises(ValueError, match="forbidden audit detail key"):
                store.add_audit("files/write", "ok", detail={"nested": {bad_key: marker}})
        # Safe metadata succeeds: query length instead of query text, sizes, counts, exit code, reason.
        store.add_audit("files/search", "ok", connection="c1", path="C:\\p", detail={"query_len": 12, "matches": 2})
        store.add_audit("terminal/close", "ok", connection="c1", detail={"exit_code": 0, "reason": "exited"})
    finally:
        store.close()

    # Exercise CLI switch terminal on + audit and verify the generated terminal key never hits DB or logs.
    monkeypatch.setattr(sys, "stdin", FakeTty("evet\n"))
    with caplog.at_level("DEBUG"):
        assert cli.main(["--config", str(cfg_path), "switch", "terminal", "on"]) == 0
        assert cli.main(["--config", str(cfg_path), "audit", "--json"]) == 0
    captured = capsys.readouterr()
    term_key = read_terminal_key(tmp_path / "data")
    assert term_key is not None

    # Force SQLite WAL checkpoint and scan raw database bytes plus logs and CLI output.
    check_db = sqlite3.connect(db_path)
    try:
        check_db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        check_db.close()
    raw_db = db_path.read_bytes().decode("latin1")
    haystack = raw_db + "\n" + caplog.text + "\n" + captured.out + "\n" + captured.err
    for marker in (*markers.values(), term_key):
        assert marker not in haystack


def test_change_refused_if_audit_fails(tmp_path):
    """If inserting the `started` audit row fails, a guarded mutating operation must not proceed."""
    db_path = tmp_path / "kumanda.db"
    store = Store(db_path)
    # Simulate an audit table write failure (e.g. disk full / read-only / trigger abort).
    store._db.execute(
        "CREATE TRIGGER block_audit_insert BEFORE INSERT ON audit "
        "BEGIN SELECT RAISE(ABORT, 'audit write failed'); END"
    )

    mutated = False

    def guarded_change() -> None:
        nonlocal mutated
        store.start_audit("files/write", connection="c1", path="C:\\proj\\a.txt", detail={"size": 5})
        mutated = True  # must never be reached when start_audit fails

    try:
        with pytest.raises(sqlite3.Error, match="audit write failed"):
            guarded_change()
        assert mutated is False
        assert store.count_audit() == 0
    finally:
        store.close()


def test_cli_audit_output_filters_and_missing_db(tmp_path, capsys):
    data = tmp_path / "data"
    cfg = tmp_path / "config.toml"
    cfg.write_text(f"[storage]\ndata_dir = '{data}'\n", encoding="utf-8")

    # Missing DB: prints empty message / JSON [] and must NOT create kumanda.db.
    assert cli.main(["--config", str(cfg), "audit"]) == 0
    assert "Henüz denetim kaydı yok" in capsys.readouterr().out
    assert cli.main(["--config", str(cfg), "audit", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == []
    assert not (data / "kumanda.db").exists()

    # Populate DB and inspect text and JSON outputs.
    data.mkdir(parents=True)
    store = Store(data / "kumanda.db")
    try:
        store.add_audit("files/read", "ok", connection="c1", path="C:\\proj\\a.py", detail={"size": 100},
                        ts="2026-12-30T00:00:01.000Z")
        store.add_audit("switch", "ok", connection="cli", detail={"switch": "files-write", "enabled": True},
                        ts="2026-12-30T00:00:02.000Z")
        store.add_audit("files/write", "refused", connection="c1", path="C:\\proj\\.env",
                        detail={"reason": "secret_file"}, ts="2026-12-30T00:00:03.000Z")
    finally:
        store.close()

    assert cli.main(["--config", str(cfg), "audit", "--limit", "2"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 2
    assert "switch" in lines[0] and "files/write" in lines[1]

    assert cli.main(["--config", str(cfg), "audit", "--action", "files/read", "--json"]) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert len(parsed) == 1
    assert parsed[0]["action"] == "files/read"
    assert parsed[0]["detail"] == {"size": 100}

    assert cli.main(["--config", str(cfg), "audit", "--limit", "0"]) == 2
