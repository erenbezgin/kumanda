"""The files/* methods over the socket (TASARIM.md §3.1, §6, §10)."""

import asyncio
import base64
import hashlib
import json
import logging
import os
import socket
import threading

import pytest
import uvicorn
import websockets

import kumanda_bridge.server_features as features_mod
from kumanda_bridge import files, textcodec
from kumanda_bridge import schema as s
from kumanda_bridge.__main__ import server_config

from server_harness import LAN, TOKEN, Harness, connected, wait_for

MAX_MESSAGE = 4 * 1024 * 1024


@pytest.fixture
def harness(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    yield h
    h.store.close()


def changes(root, upload_id="nope"):
    """Every method that changes the disk, with otherwise valid parameters."""
    data = base64.b64encode(b"abc").decode()
    return [
        ("files/write", {"path": f"{root}\\a.txt", "text": "x", "encoding": "utf-8", "eol": "lf",
                         "baseVersion": None}),
        ("files/create_folder", {"path": f"{root}\\new"}),
        ("files/delete", {"path": f"{root}\\a.txt", "version": "s:1:1"}),
        ("files/upload_begin", {"path": f"{root}\\up.bin", "size": 3, "baseVersion": None}),
        ("files/upload_chunk", {"uploadId": upload_id, "offset": 0, "data": data}),
        ("files/upload_commit", {"uploadId": upload_id, "sha256": "0" * 64}),
    ]


def assert_nothing_changed(h):
    assert h.writer.calls == []
    uploads = h.features._uploads
    assert uploads is None or not [c for c in uploads.calls if c[0] in ("begin", "chunk", "commit")]


def test_initialize_carries_the_features_and_reading_needs_no_switch(harness):
    (harness.root / "a.txt").write_text("merhaba\n", encoding="utf-8", newline="\n")
    with harness.client() as client, connected(client) as phone:
        assert phone.features == {
            "files": {"write": False, "maxEditBytes": 524288, "maxTransferBytes": 104857600, "chunkBytes": 262144},
            "terminal": {"enabled": False, "paired": False, "idleSeconds": 600, "maxTabs": 4},
        }
        root = phone.ok("files/list")["entries"][0]["path"]
        assert [e["name"] for e in phone.ok("files/list", path=root)["entries"]] == ["a.txt"]
        path = f"{root}\\a.txt"
        assert phone.ok("files/stat", path=path)["size"] == 8
        assert phone.ok("files/read", path=path)["text"] == "merhaba\n"
        found = phone.ok("files/search", path=root, query="merha", **{"in": "content"})
        assert found["matches"][0]["line"] == 1
        chunk = phone.ok("files/download", path=path, offset=0)
        assert base64.b64decode(chunk["data"]) == b"merhaba\n" and chunk["eof"]
    assert [r["action"] for r in reversed(harness.audit())] == ["files/read", "files/search", "files/download"]
    assert harness.audit("files/search")[0]["detail"] == {"length": 5, "matches": 1}


def test_errors_map_to_their_codes(harness, tmp_path):
    (harness.root / ".env").write_text("A=1", encoding="utf-8")
    (harness.root / "bin.dat").write_bytes(b"\x00\x01\x02")
    with harness.client() as client, connected(client) as phone:
        root = str(harness.root)
        assert phone.error("files/read", path=str(tmp_path / "kumanda.db"))["code"] == s.PATH_NOT_ALLOWED
        blocked = phone.error("files/read", path=f"{root}\\.env")
        assert blocked["code"] == s.FILE_BLOCKED and blocked["data"] == {"reason": "secret_file"}
        assert phone.error("files/read", path=f"{root}\\yok.txt")["code"] == s.FILE_NOT_FOUND
        assert phone.error("files/read", path=f"{root}\\bin.dat")["code"] == s.NOT_TEXT
        assert phone.error("files/search", path=root, query="", **{"in": "name"})["code"] == s.INVALID_PARAMS
    refused = [r for r in harness.audit() if r["result"] == "refused"]
    assert sorted(r["detail"]["code"] for r in refused) == [s.NOT_TEXT, s.FILE_BLOCKED, s.PATH_NOT_ALLOWED]
    assert len(harness.audit()) == 3  # "not found" and bad parameters are not logged


def test_all_changes_refused_when_switched_off(harness):
    with harness.client() as client, connected(client) as phone:
        for method, params in changes(harness.root):
            error = phone.error(method, **params)
            assert error["code"] == s.FEATURE_DISABLED, method
            assert error["data"] == {"feature": "files_write", "reason": "switched_off"}
    assert_nothing_changed(harness)
    assert [r["result"] for r in harness.audit()] == ["refused"] * 6


def test_changes_run_when_switched_on_and_are_audited(harness):
    harness.switch(write=True)
    with harness.client() as client, connected(client) as phone:
        root = harness.root
        for method, params in changes(root)[:3]:
            phone.ok(method, **params)
        upload = phone.ok("files/upload_begin", path=f"{root}\\up.bin", size=3, baseVersion=None)["uploadId"]
        assert phone.ok("files/upload_chunk", uploadId=upload, offset=0, data="YWJj") == {"received": 3}
        assert phone.ok("files/upload_commit", uploadId=upload, sha256="0" * 64)["size"] == 3
        assert phone.ok("files/upload_abort", uploadId=upload) == {}
    assert [c[0] for c in harness.writer.calls] == ["write_text", "create_folder", "delete"]
    assert harness.features._uploads.staging_dir == harness.data / "uploads"
    rows = list(reversed(harness.audit()))
    assert [(r["action"], r["result"]) for r in rows] == [
        ("files/write", "ok"), ("files/create_folder", "ok"), ("files/delete", "ok"),
        ("files/upload_begin", "ok"), ("files/upload_commit", "ok")]


def test_base_version_must_be_present(harness):
    harness.switch(write=True)
    with harness.client() as client, connected(client) as phone:
        error = phone.error("files/write", path=f"{harness.root}\\a", text="", encoding="utf-8", eol="lf")
        assert error["code"] == s.INVALID_PARAMS
    assert harness.writer.calls == []


def test_writer_exceptions_become_rpc_errors(harness, monkeypatch):
    harness.switch(write=True)
    raised = []

    def fail(*_args):
        raise raised[0]

    monkeypatch.setattr(files, "create_folder", fail, raising=False)
    cases = [
        (files.FileChanged("exists"), s.FILE_CHANGED, "exists"),
        (textcodec.EncodingError("ş"), s.FILE_FAILED, "encoding"),
        (ValueError("kötü değer"), s.INVALID_PARAMS, None),
        (OSError("disk"), s.FILE_FAILED, "io"),
    ]
    with harness.client() as client, connected(client) as phone:
        for error, code, reason in cases:
            raised[:] = [error]
            answer = phone.error("files/create_folder", path=f"{harness.root}\\x")
            assert answer["code"] == code
            assert (answer.get("data") or {}).get("reason") == reason
    assert all(r["result"] in ("refused", "failed") for r in harness.audit())  # no row is left "started"


def test_switch_off_is_seen_after_waiting_for_a_thread(harness):
    harness.switch(write=True)
    with harness.client() as client, connected(client) as phone:
        features = harness.features
        original = features.disk

        async def switched_off_meanwhile(work):
            harness.switch()
            return await original(work)

        features.disk = switched_off_meanwhile
        error = phone.error("files/create_folder", path=f"{harness.root}\\x")
        assert error["code"] == s.FEATURE_DISABLED
    assert harness.writer.calls == []
    assert [r["result"] for r in harness.audit()] == ["refused"]


def test_lan_client_refused(harness):
    harness.switch(write=True, terminal=True)
    harness.key()
    with harness.client(LAN) as client, connected(client) as phone:
        for method, params in changes(harness.root):
            error = phone.error(method, **params)
            assert error["data"] == {"feature": "files_write", "reason": "insecure_transport"}, method
        error = phone.error("terminal/challenge")
        assert error["data"] == {"feature": "terminal", "reason": "insecure_transport"}
        phone.ok("files/list")  # reading is not tied to the transport
    assert_nothing_changed(harness)


def test_elevated_bridge_refuses_changes_and_the_terminal(tmp_path, monkeypatch):
    harness = Harness(tmp_path, monkeypatch, elevated=True)
    harness.switch(write=True, terminal=True)
    with harness.client() as client, connected(client) as phone:
        assert phone.error("files/create_folder", path=f"{harness.root}\\x")["data"]["reason"] == "elevated"
        assert phone.error("terminal/challenge")["data"]["reason"] == "elevated"
    assert harness.writer.calls == []
    harness.store.close()


def test_change_refused_if_audit_fails(harness, monkeypatch):
    harness.switch(write=True, terminal=True)
    key = harness.key()

    def broken(*_args, **_kwargs):
        raise OSError("database is read-only")

    with harness.client() as client, connected(client) as phone:
        phone.unlock(key)
        monkeypatch.setattr(harness.store, "start_audit", broken)
        for method, params in changes(harness.root)[:4]:
            error = phone.error(method, **params)
            assert error["code"] == s.FILE_FAILED and error["data"] == {"reason": "io"}, method
        assert phone.error("terminal/open", cwd=str(harness.root), cols=80, rows=24)["code"] == s.FILE_FAILED
    assert_nothing_changed(harness)
    assert harness.ptys == []


def test_switch_off_aborts_uploads_and_tells_the_clients(harness, monkeypatch):
    monkeypatch.setattr(features_mod, "SWITCH_WATCH_SECONDS", 0.05)
    harness.switch(write=True)
    with harness.client() as client, connected(client) as phone:
        upload = phone.ok("files/upload_begin", path=f"{harness.root}\\u", size=3, baseVersion=None)["uploadId"]
        harness.switch()
        assert phone.notified("features/changed")["features"]["files"]["write"] is False
        wait_for(lambda: ("drop_all",) in harness.features._uploads.calls)
        error = phone.error("files/upload_commit", uploadId=upload, sha256="0" * 64)
        assert error["code"] == s.FEATURE_DISABLED


def test_disconnect_drops_that_connections_uploads_only(harness):
    harness.switch(write=True)
    with harness.client() as client, connected(client) as keeper:
        keeper.ok("files/upload_begin", path=f"{harness.root}\\k", size=1, baseVersion=None)
        with connected(client) as leaver:
            upload = leaver.ok("files/upload_begin", path=f"{harness.root}\\l", size=1, baseVersion=None)["uploadId"]
            # Another connection's upload cannot be fed.
            assert keeper.error("files/upload_chunk", uploadId=upload, offset=0, data="")["code"] == s.FILE_NOT_FOUND
        uploads = harness.features._uploads
        wait_for(lambda: any(c[0] == "drop_connection" for c in uploads.calls))
        assert len(uploads.open) == 1 and len(harness.features.connections) == 1
        keeper.ok("files/list")


@pytest.mark.parametrize("ending", ["new search", "disconnect"])
def test_search_is_cancelled(harness, monkeypatch, ending):
    cancels: list[threading.Event] = []

    def slow_search(ctx, path, query, where, case_sensitive, cancel):
        cancels.append(cancel)
        if query == "slow":
            cancel.wait(10)
        return {"matches": [], "truncated": cancel.is_set()}

    monkeypatch.setattr(files, "search", slow_search)
    root = str(harness.root)
    with harness.client() as client, connected(client) as phone:
        phone.rpc("first", "files/search", path=root, query="slow", **{"in": "name"})
        wait_for(lambda: cancels)
        if ending == "new search":
            phone.rpc("second", "files/search", path=root, query="fast", **{"in": "name"})
            assert phone.response("first")["result"]["truncated"] is True
    assert cancels[0].wait(5)


def test_largest_edit_fits_message_limit(harness):
    """Worst-case escaping through the real server settings, read and written back."""
    harness.switch(write=True)
    text = "\x1b" * 524288  # accepted as text, six bytes each in JSON
    (harness.root / "big.txt").write_text(text, encoding="ascii", newline="\n")
    path = f"{harness.root}\\big.txt"
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(server_config(harness.app, "127.0.0.1", port, "warning"))
    seen = {}

    async def scenario():
        serving = asyncio.create_task(server.serve(sockets=[sock]))
        while not server.started:
            await asyncio.sleep(0.02)
        # A forged X-Forwarded-For must not replace the real TCP peer.
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws", max_size=MAX_MESSAGE,
                                      additional_headers={"X-Forwarded-For": "203.0.113.9"}) as ws:
            async def call(request_id, method, params):
                raw = json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
                                 ensure_ascii=False)
                assert len(raw.encode()) < MAX_MESSAGE
                await ws.send(raw)
                while True:
                    answer = await ws.recv()
                    if json.loads(answer).get("id") == request_id:
                        return len(answer.encode()), json.loads(answer)

            await call(0, "initialize", {"token": TOKEN})
            seen["peers"] = list(harness.features.terminals._peers.values())
            size, read = await call(1, "files/read", {"path": path})
            assert 3_000_000 < size < MAX_MESSAGE
            _, written = await call(2, "files/write", {
                "path": path, "text": read["result"]["text"], "encoding": "utf-8", "eol": "lf",
                "baseVersion": read["result"]["version"]})
            assert written["result"]["size"] == len(text)
        server.should_exit = True
        await serving

    try:
        asyncio.run(asyncio.wait_for(scenario(), 30))
    finally:
        sock.close()
    assert seen["peers"] == ["127.0.0.1"]
    assert harness.writer.calls[0][2] == text


@pytest.mark.skipif(os.name != "nt", reason="Windows paths")
def test_no_content_in_audit_or_log(harness, caplog):
    harness.switch(write=True, terminal=True)
    key = harness.key()
    (harness.root / "s.txt").write_text("MARKER-FILE\n", encoding="utf-8")
    caplog.set_level(logging.DEBUG, logger="kumanda_bridge")
    secrets_seen = ["MARKER", key.hex(), base64.urlsafe_b64encode(key).decode().rstrip("=")]
    with harness.client() as client, connected(client) as phone:
        root = str(harness.root)
        read = phone.ok("files/read", path=f"{root}\\s.txt")
        secrets_seen.append(read["version"].removeprefix("h:"))
        phone.ok("files/search", path=root, query="MARKER-QUERY", **{"in": "content"})
        phone.ok("files/write", path=f"{root}\\w.txt", text="MARKER-WRITE", encoding="utf-8", eol="lf",
                 baseVersion=None)
        nonce = phone.ok("terminal/challenge")["nonce"]
        phone.error("terminal/unlock", nonce=nonce, mac="MARKER-MAC")
        grant = phone.unlock(key)
        tid = phone.ok("terminal/open", cwd=root, cols=80, rows=24)["terminalId"]
        harness.ptys[0].feed("MARKER-OUTPUT")
        assert "MARKER-OUTPUT" in phone.notified("terminal/output")["data"]
        phone.ok("terminal/input", terminalId=tid, data="MARKER-INPUT\r")
        phone.ok("terminal/close", terminalId=tid)
        secrets_seen += [nonce, grant]
    dump = json.dumps(harness.audit(), ensure_ascii=False) + caplog.text
    for secret in secrets_seen:
        assert secret not in dump
    actions = {r["action"] for r in harness.audit()}
    assert {"terminal/unlock", "terminal/open", "terminal/close", "terminal/exit", "files/write"} <= actions


def test_real_changes_over_the_socket(tmp_path, monkeypatch):
    """Nothing faked but the Recycle Bin: what the phone sends is what lands on the disk."""
    recycled = []
    monkeypatch.setattr(files.winfs, "recycle", lambda path, size: recycled.append(path))
    harness = Harness(tmp_path, monkeypatch, fake_writer=False)
    harness.switch(write=True)
    folder, note, blob = harness.root / "yeni", harness.root / "yeni" / "not.txt", harness.root / "yeni" / "a.bin"
    with harness.client() as client, connected(client) as phone:
        phone.ok("files/create_folder", path=str(folder))
        made = phone.ok("files/write", path=str(note), text="bir\nçiçek\n", encoding="utf-8", eol="crlf",
                        baseVersion=None)
        assert note.read_bytes() == "bir\r\nçiçek\r\n".encode()

        opened = phone.ok("files/read", path=str(note))
        assert (opened["text"], opened["eol"], opened["version"]) == ("bir\nçiçek\n", "crlf", made["version"])
        note.write_bytes(b"bilgisayarda\r\n")  # changed on the PC meanwhile
        refused = phone.error("files/write", path=str(note), text="x", encoding="utf-8", eol="crlf",
                              baseVersion=opened["version"])
        assert (refused["code"], refused["data"]["reason"]) == (s.FILE_CHANGED, "changed")
        assert note.read_bytes() == b"bilgisayarda\r\n"

        data = bytes(range(256)) * 1100  # two chunks
        upload = phone.ok("files/upload_begin", path=str(blob), size=len(data), baseVersion=None)
        for start in range(0, len(data), upload["chunkBytes"]):
            part = data[start : start + upload["chunkBytes"]]
            phone.ok("files/upload_chunk", uploadId=upload["uploadId"], offset=start,
                     data=base64.b64encode(part).decode())
        assert not blob.exists()
        phone.ok("files/upload_commit", uploadId=upload["uploadId"], sha256=hashlib.sha256(data).hexdigest())
        assert blob.read_bytes() == data

        secret = phone.error("files/write", path=str(harness.root / ".env"), text="x", encoding="utf-8", eol="lf",
                             baseVersion=None)
        outside = phone.error("files/write", path=str(harness.root / ".." / "disari.txt"), text="x",
                              encoding="utf-8", eol="lf", baseVersion=None)
        assert (secret["code"], outside["code"]) == (s.FILE_BLOCKED, s.PATH_NOT_ALLOWED)
        assert not (harness.root / ".env").exists() and not (tmp_path / "disari.txt").exists()

        stat = phone.ok("files/stat", path=str(blob))
        phone.ok("files/delete", path=str(blob), version=stat["version"])
        assert recycled == [str(blob)]
    assert sorted(p.name for p in folder.iterdir()) == ["a.bin", "not.txt"]  # no temporary files left
