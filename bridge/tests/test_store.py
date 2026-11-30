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
