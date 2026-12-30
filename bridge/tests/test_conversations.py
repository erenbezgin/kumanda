import json

import pytest

from kumanda_bridge import conversations as c
from kumanda_bridge import schema as s

from test_server import Peer, env  # noqa: F401 - env is a fixture

ID = "ec996ab2-4505-4842-8774-fa34603db6bf"
FAKE_KEY = "sk-" + "a1" * 12


def person(text, **extra):
    return {"type": "user", "origin": {"kind": "human"}, "message": {"role": "user", "content": text}, **extra}


def agent(*blocks):
    return {"type": "assistant", "message": {"role": "assistant", "content": list(blocks)}}


def say(text):
    return agent({"type": "text", "text": text})


def write(base, rows, cwd, name=ID, end="\n"):
    folder = base / "proje"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.jsonl"
    lines = [json.dumps({"timestamp": "2026-12-30T10:00:00Z", "cwd": str(cwd), **r}, ensure_ascii=False) for r in rows]
    path.write_bytes(("\n".join(lines) + end).encode("utf-8"))
    return path


@pytest.fixture
def places(tmp_path):
    project = tmp_path / "projeler" / "app"
    project.mkdir(parents=True)
    return tmp_path / "claude", project, [str(tmp_path / "projeler")]


def shown(items):
    return [(i["role"], i["text"]) for i in items]


def test_only_what_people_said_and_short_steps_are_sent(places):
    base, project, roots = places
    write(base, [
        {"type": "attachment", "attachment": {"type": "environment", "content": "gizli ortam"}},
        person("<system-reminder>\nmakine metni\n</system-reminder>\nTestleri düzelt"),
        person("meta", isMeta=True),
        person("This session is being continued", isCompactSummary=True),
        {"type": "user", "origin": {"kind": "task-notification"}, "message": {"content": "<task-notification>x"}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "content": "ÇIKTI"}]}},
        agent({"type": "thinking", "thinking": "DÜŞÜNCE"}, {"type": "text", "text": "Bakıyorum."}),
        agent({"type": "tool_use", "name": "Bash", "input": {"command": "KOMUT", "description": "Testleri çalıştır"}}),
        agent({"type": "tool_use", "name": "Edit", "input": {"file_path": "C:\\p\\a.py", "new_string": "İÇERİK"}}),
        agent({"type": "tool_use", "name": "Read", "input": {"file_path": "C:\\p\\.env"}}),
        {"type": "attachment", "attachment": {
            "type": "queued_command", "origin": {"kind": "human"}, "prompt": "adım adım commit at"}},
        {"type": "attachment", "attachment": {
            "type": "queued_command", "origin": {"kind": "task-notification"}, "prompt": "bitti"}},
        say("Bitti."),
    ], project)
    page = c.read(base, ID, roots)
    assert shown(page["items"]) == [
        ("user", "Testleri düzelt"), ("agent", "Bakıyorum."), ("tool", "Testleri çalıştır"), ("tool", "a.py"),
        ("tool", "gizli dosya"), ("user", "adım adım commit at"), ("agent", "Bitti.")]
    assert page["hasMore"] is False and page["title"] == "Testleri düzelt" and page["active"] is True
    sent = json.dumps(page, ensure_ascii=False)
    assert not any(word in sent for word in ("KOMUT", "İÇERİK", "ÇIKTI", "DÜŞÜNCE", "makine", ".env"))


def test_a_voice_call_is_shown_once(places):
    base, project, roots = places
    write(base, [
        {"type": "system", "subtype": "voice_call_talk", "isMeta": True, "content": "User (voice): Son halini yükle."},
        {"type": "attachment", "attachment": {
            "type": "queued_command", "origin": {"kind": "human"}, "prompt": "Spoken on a voice call, by a caller: Son halini yükle."}},
        {"type": "system", "subtype": "voice_call_talk", "isMeta": True, "content": "Claude (voice): Tamam."},
    ], project)
    items = c.read(base, ID, roots)["items"]
    assert shown(items) == [("user", "Son halini yükle."), ("agent", "Tamam.")] and items[0]["voice"] is True


def test_secrets_are_masked(places):
    base, project, roots = places
    write(base, [person(f"anahtar {FAKE_KEY} ve password=cokgizli99"),
                 say("Authorization: Bearer abcdefgh12345 kumanda-terminal:1:QUJD")], project)
    text = json.dumps(c.read(base, ID, roots), ensure_ascii=False)
    assert not any(x in text for x in (FAKE_KEY, "cokgizli99", "abcdefgh12345", "QUJD"))
    assert text.count("[GİZLİ]") >= 4


def test_conversations_outside_allowed_folders_do_not_exist(places, tmp_path):
    base, project, roots = places
    outside = tmp_path / "baska"
    outside.mkdir()
    write(base, [person("özel")], outside)
    assert c.list_conversations(base, roots) == []
    for wanted in (ID, "../proje/" + ID, "..", "", None, 5):
        with pytest.raises(c.ConversationNotFound):
            c.read(base, wanted, roots)
    write(base, [person("açık")], project, name="11111111-2222")
    assert [i["title"] for i in c.list_conversations(base, roots)] == ["açık"]
    assert c.list_conversations(base, []) == []
    assert c.list_conversations(base, roots, skip=frozenset({"11111111-2222"})) == []


def test_pages_cover_everything_once(places, monkeypatch):
    base, project, roots = places
    monkeypatch.setattr(c, "MAX_ITEMS", 7)
    monkeypatch.setattr(c, "CHUNK_BYTES", 300)
    write(base, [say(f"satır {n} " + "ü" * (n % 90)) for n in range(60)] + [person("son")], project)
    pages, before = [], None
    while True:
        page = c.read(base, ID, roots, before=before)
        pages.insert(0, page["items"])
        if not page["hasMore"]:
            break
        before = page["start"]
    texts = [i["text"].split(" ü")[0] for page in pages for i in page]
    assert [t.strip() for t in texts] == [f"satır {n}" for n in range(60)] + ["son"]
    assert len({i["id"] for page in pages for i in page}) == 61


def test_following_a_conversation_that_is_being_written(places):
    base, project, roots = places
    path = write(base, [person("başla")], project)
    first = c.read(base, ID, roots)
    assert c.read(base, ID, roots, after=first["end"])["items"] == []
    line = json.dumps(say("Merhaba"), ensure_ascii=False).encode()
    with path.open("ab") as f:
        f.write(line[:20])
    half = c.read(base, ID, roots, after=first["end"])
    assert (half["items"], half["end"]) == ([], first["end"])
    assert c.read(base, ID, roots)["end"] == first["end"]
    with path.open("ab") as f:
        f.write(line[20:] + b"\n")
    done = c.read(base, ID, roots, after=half["end"])
    assert shown(done["items"]) == [("agent", "Merhaba")] and done["end"] == path.stat().st_size


def test_the_title_given_on_the_pc_wins(places):
    base, project, roots = places
    write(base, [person("ilk istek"), {"type": "custom-title", "customTitle": "Yeni arayüz"}], project)
    assert c.list_conversations(base, roots)[0]["title"] == "Yeni arayüz"


def test_over_the_wire(env, tmp_path, monkeypatch):  # noqa: F811
    make, projects, _ = env
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    write(tmp_path / "claude" / "projects", [person("merhaba"), say("selam")], projects)
    with make() as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        peer.initialize()
        peer.rpc(1, "conversations/list")
        [info] = peer.response(1)["result"]["conversations"]
        peer.rpc(2, "conversations/read", conversationId=info["conversationId"])
        assert shown(peer.response(2)["result"]["items"]) == [("user", "merhaba"), ("agent", "selam")]
        peer.rpc(3, "conversations/read", conversationId="0" * 8)
        assert peer.response(3)["error"]["code"] == s.SESSION_NOT_FOUND
        peer.rpc(4, "conversations/read", conversationId=ID, after=-1)
        assert peer.response(4)["error"]["code"] == s.INVALID_PARAMS

        # Continuing uses the conversation's own folder, whatever the client says.
        peer.rpc(5, "session/new", cwd="C:\\Windows", resume=ID)
        assert "sessionId" in peer.response(5)["result"]
        started = next(m for m in peer.updates if m["params"]["update"].get("resumedFrom"))
        assert started["params"]["update"]["resumedFrom"] == ID
        peer.rpc(6, "session/new", cwd=str(projects), resume="0" * 8)
        assert peer.response(6)["error"]["code"] == s.SESSION_NOT_FOUND
        peer.rpc(7, "session/new", cwd=str(projects), agent="codex", resume=ID)
        assert peer.response(7)["error"]["code"] == s.INVALID_PARAMS
