import sqlite3

from kumanda_bridge.store import Store


def test_an_older_database_gets_the_new_session_columns(tmp_path):
    path = tmp_path / "kumanda.db"
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE sessions (id TEXT PRIMARY KEY, agent TEXT NOT NULL, cwd TEXT NOT NULL, state TEXT NOT NULL,"
        " agent_session_id TEXT, created_at TEXT NOT NULL, closed_at TEXT, close_reason TEXT)"
    )
    db.execute("INSERT INTO sessions (id, agent, cwd, state, created_at) VALUES ('s1', 'claude', 'C:/p', 'closed', 't')")
    db.commit()
    db.close()

    store = Store(path)
    old = store.get_session("s1")
    assert (old["backend"], old["model"], old["effort"]) == (None, None, None)
    store.create_session("s2", "gemini", "C:/p", "t2", backend="antigravity", model="gemini-4-neon", effort="high")
    store.update_session("s2", model="gemini-3.8-flash")
    new = store.get_session("s2")
    assert (new["backend"], new["model"], new["effort"]) == ("antigravity", "gemini-3.8-flash", "high")
    store.close()


def _event(store, session_id, event_kind, **update):
    message = {"params": {"sessionId": session_id, "update": {"sessionUpdate": event_kind, **update}}}
    return store.append_event(session_id, event_kind, "2026-12-30T10:00:00.000Z", message)


def test_a_session_digest_names_the_request_and_sums_up_the_last_turn():
    store = Store(":memory:")
    store.create_session("s1", "claude", "C:/p", "t")
    assert store.session_digest("s1") == {"title": None, "lastTurn": None}

    _event(store, "s1", "user_message_chunk", content={"type": "text", "text": "Testleri\n düzelt " + "x" * 200})
    _event(store, "s1", "tool_call", kind="edit", locations=[{"path": "C:\\p\\old.py"}])
    assert store.session_digest("s1")["lastTurn"] is None  # still running
    _event(store, "s1", "turn_end", status="completed", durationMs=5)
    _event(store, "s1", "verification", state="failed")

    _event(store, "s1", "user_message_chunk", content={"type": "text", "text": "devam"})
    _event(store, "s1", "tool_call", kind="edit", locations=[{"path": "C:\\p\\a.py"}])
    _event(store, "s1", "tool_call", kind="edit", locations=[{"path": "C:/P/a.py"}, {"path": "C:/p/b.py"}])
    _event(store, "s1", "tool_call", kind="read", locations=[{"path": "C:/p/c.py"}])
    _event(store, "s1", "turn_end", status="completed", durationMs=1200)

    digest = store.session_digest("s1")
    assert digest["title"].startswith("Testleri düzelt xxx") and len(digest["title"]) == 120
    assert digest["lastTurn"] == {
        "status": "completed",
        "endedAt": "2026-12-30T10:00:00.000Z",
        "durationMs": 1200,
        "changedFiles": 2,
        "verification": None,  # the earlier turn's result does not count for this one
    }
    _event(store, "s1", "verification", state="passed")
    assert store.session_digest("s1")["lastTurn"]["verification"] == "passed"
    store.close()
