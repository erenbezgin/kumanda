"""The terminal/* methods over the socket (TASARIM.md §3.2, §5, §10)."""

import asyncio
import io
import json
import logging
import os
import re
import socket

import pytest
import uvicorn
import websockets
from starlette.websockets import WebSocketDisconnect

import kumanda_bridge.server as server_mod
import kumanda_bridge.server_features as features_mod
from kumanda_bridge import schema as s
from kumanda_bridge.__main__ import server_config
from kumanda_bridge.security import TOKEN_FILE_NAME, load_or_create_token
from kumanda_bridge.switches import delete_terminal_key
from kumanda_bridge.terminal import WINDOW_BYTES

from server_harness import TOKEN, Harness, connected, wait_for


@pytest.fixture
def harness(tmp_path, monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    h.switch(terminal=True)
    yield h
    h.store.close()


def open_tab(harness, phone, key):
    grant = phone.unlock(key)
    tab = phone.ok("terminal/open", cwd=str(harness.root), cols=80, rows=24)
    return grant, tab["terminalId"]


def test_open_type_read_and_resume_after_reconnect(harness):
    key = harness.key()
    with harness.client() as client:
        with connected(client) as phone:
            assert phone.features["terminal"]["enabled"] and phone.features["terminal"]["paired"]
            grant, tid = open_tab(harness, phone, key)
            phone.ok("terminal/input", terminalId=tid, data="dir\r")
            wait_for(lambda: harness.ptys[0].written == ["dir\r"])
            harness.ptys[0].feed("merhaba")
            out = phone.notified("terminal/output")
            assert (out["data"], out["offset"], out["end"]) == ("merhaba", 0, 7)
            phone.rpc(None, "terminal/ack", terminalId=tid, offset=7)
            assert phone.ok("terminal/resize", terminalId=tid, cols=100, rows=30) == {}
        wait_for(lambda: not harness.features.connections)
        assert harness.trees[0].kills == 0  # a lost connection only detaches
        with connected(client) as phone:
            phone.ok("terminal/unlock", grant=grant)
            assert phone.ok("terminal/list")["terminals"][0]["end"] == 7
            assert phone.ok("terminal/attach", terminalId=tid, fromOffset=3)["end"] == 7
            assert phone.notified("terminal/output")["data"] == "haba"
            assert phone.ok("terminal/detach", terminalId=tid) == {}
            assert phone.ok("terminal/close", terminalId=tid) == {}
            assert harness.trees[0].kills == 1
    assert {"terminal/unlock", "terminal/open", "terminal/attach", "terminal/close"} <= {
        r["action"] for r in harness.audit()}


def test_every_terminal_method_needs_a_live_grant(harness):
    key = harness.key()
    with harness.client() as client, connected(client) as owner:
        _, tid = open_tab(harness, owner, key)
        with connected(client) as stranger:  # has the token, not the terminal key
            for method, params in [
                ("terminal/open", {"cwd": str(harness.root), "cols": 80, "rows": 24}),
                ("terminal/list", {}),
                ("terminal/attach", {"terminalId": tid}),
                ("terminal/detach", {"terminalId": tid}),
                ("terminal/input", {"terminalId": tid, "data": "x"}),
                ("terminal/resize", {"terminalId": tid, "cols": 80, "rows": 24}),
                ("terminal/close", {"terminalId": tid}),
                ("terminal/unlock", {"grant": "not-a-grant"}),
            ]:
                error = stranger.error(method, **params)
                assert error["code"] == s.TERMINAL_LOCKED, method
                assert error["data"] == {"reason": "unlock_required"}
            stranger.rpc(None, "terminal/ack", terminalId=tid, offset=0)
            stranger.ok("files/list")
        assert len(harness.ptys) == 1 and harness.ptys[0].written == []
        assert harness.trees[0].kills == 0


def test_bad_proof_and_unknown_terminal(harness):
    key = harness.key()
    with harness.client() as client, connected(client) as phone:
        nonce = phone.ok("terminal/challenge")["nonce"]
        error = phone.error("terminal/unlock", nonce=nonce, mac="AAAA")
        assert error["code"] == s.TERMINAL_LOCKED and error["data"] == {"reason": "bad_proof"}
        phone.unlock(key)
        assert phone.error("terminal/attach", terminalId="term_nope")["code"] == s.TERMINAL_NOT_FOUND
        outside = phone.error("terminal/open", cwd=str(harness.data), cols=80, rows=24)
        assert outside["code"] == s.PATH_NOT_ALLOWED
        assert phone.error("terminal/open", cwd=str(harness.root), cols=1, rows=24)["code"] == s.INVALID_PARAMS
    results = [r["result"] for r in harness.audit("terminal/unlock")]
    assert sorted(results) == ["ok", "refused"]


def test_switch_off_closes_an_open_terminal_within_2s(harness):
    key = harness.key()
    with harness.client() as client, connected(client) as phone:
        _, tid = open_tab(harness, phone, key)
        harness.switch()
        wait_for(lambda: harness.trees[0].kills == 1, seconds=2.0)
        assert phone.notified("terminal/locked") == {"reason": "switched_off"}
        assert phone.notified("terminal/exited")["reason"] == "switched_off"
        assert phone.notified("features/changed")["features"]["terminal"]["enabled"] is False
        assert phone.error("terminal/input", terminalId=tid, data="x")["code"] == s.FEATURE_DISABLED
    assert harness.audit("terminal/exit")[0]["detail"]["reason"] == "switched_off"
    assert harness.audit("terminal/lock")[0]["detail"] == {"reason": "switched_off"}


def test_new_pairing_key_is_announced(harness, monkeypatch):
    monkeypatch.setattr(features_mod, "SWITCH_WATCH_SECONDS", 0.05)
    with harness.client() as client, connected(client) as phone:
        assert phone.features["terminal"]["paired"] is False
        harness.key()
        assert phone.notified("features/changed")["features"]["terminal"]["paired"] is True


def test_slow_client_does_not_block_approvals(harness):
    """A flood that is never acknowledged stops at the window: no 1013, approvals still pass."""
    key = harness.key()
    with harness.client() as client, connected(client) as phone:
        open_tab(harness, phone, key)
        for _ in range(300):
            harness.ptys[0].feed("x" * 4096)
        sent = 0
        while sent < WINDOW_BYTES - 16 * 1024:  # the window fills up and stays full
            sent += len(phone.notified("terminal/output")["data"])
            phone.notifications.clear()

        async def ask():
            harness.bridge.hub.broadcast(s.request("perm_x", s.M_REQUEST_PERMISSION, {"sessionId": "s"}))

        client.portal.call(ask)
        approval = phone.recv_until(lambda m: m.get("id") == "perm_x")
        assert approval["method"] == s.M_REQUEST_PERMISSION
        phone.ok("files/list")
        sent += sum(len(m["params"]["data"]) for m in phone.notifications if m.get("method") == "terminal/output")
        assert sent <= WINDOW_BYTES


def test_token_rotation_ends_terminals_and_uploads_before_the_clients_are_cut(harness, monkeypatch, tmp_path):
    monkeypatch.setattr(server_mod, "TOKEN_WATCH_SECONDS", 0.05)
    token_dir = tmp_path / "tokens"
    token_dir.mkdir()
    (token_dir / TOKEN_FILE_NAME).write_text(TOKEN, encoding="utf-8")
    harness.bridge.token_dir = token_dir
    harness.switch(write=True, terminal=True)
    key = harness.key()
    order = []
    original = harness.bridge.hub.close_all

    async def close_all(code, reason):
        uploads = harness.features._uploads
        order.append((harness.trees[0].kills, ("drop_all",) in uploads.calls))
        return await original(code, reason)

    monkeypatch.setattr(harness.bridge.hub, "close_all", close_all)
    with harness.client() as client:
        with connected(client) as phone:
            grant, _ = open_tab(harness, phone, key)
            phone.ok("files/upload_begin", path=f"{harness.root}\\u", size=1, baseVersion=None)
            delete_terminal_key(harness.data)
            load_or_create_token(token_dir, rotate=True)
            with pytest.raises(WebSocketDisconnect):
                while True:
                    phone.ws.receive_json()
        assert order == [(1, True)]
        assert harness.features.auth._grants == {}


def test_nothing_more_is_accepted_from_a_client_of_the_old_token(harness):
    with harness.client() as client, connected(client) as phone:
        harness.bridge.token = "another-token"
        phone.rpc("late", "files/list")
        harness.bridge.token = TOKEN
        phone.rpc("after", "files/list")
        first = json.loads(phone.ws.receive_text())
        assert first["id"] == "after"


def test_shutdown_ends_terminals_before_the_sessions(harness, monkeypatch):
    key = harness.key()
    order = []

    async def close_all(reason):
        order.append(harness.trees[0].kills)

    monkeypatch.setattr(harness.bridge.manager, "close_all", close_all)
    with harness.client() as client:
        with connected(client) as phone:
            open_tab(harness, phone, key)
    assert order == [1]


def test_debug_logging_never_shows_frames(harness):
    """uvicorn at --log-level debug would otherwise log terminal input and output."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(server_config(harness.app, "127.0.0.1", port, "debug"))
    logged = io.StringIO()
    handler = logging.StreamHandler(logged)
    logger = logging.getLogger("uvicorn.error")
    logger.addHandler(handler)

    async def scenario():
        serving = asyncio.create_task(server.serve(sockets=[sock]))
        while not server.started:
            await asyncio.sleep(0.02)
        async with websockets.connect(f"ws://127.0.0.1:{port}/ws") as ws:
            await ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                      "params": {"token": TOKEN, "clientInfo": {"name": "x"}}}))
            await ws.recv()
        server.should_exit = True
        await serving

    try:
        asyncio.run(asyncio.wait_for(scenario(), 30))
    finally:
        logger.removeHandler(handler)
        logger.setLevel(logging.NOTSET)
        sock.close()
    assert logged.getvalue() and TOKEN not in logged.getvalue()


@pytest.mark.skipif(os.name != "nt", reason="Windows ConPTY")
def test_real_terminal_over_the_websocket(tmp_path, monkeypatch):
    harness = Harness(tmp_path, monkeypatch, fake_pty=False)
    harness.switch(terminal=True)
    key = harness.key()
    seen = []
    try:
        with harness.client() as client, connected(client) as phone:
            phone.unlock(key)
            tid = phone.ok("terminal/open", cwd=str(harness.root), cols=100, rows=30)["terminalId"]
            phone.ok("terminal/input", terminalId=tid,
                     data="Set-PSReadLineOption -HistorySaveStyle SaveNothing; 'kum' + 'anda-ok'\r")
            while True:
                out = phone.recv_until(lambda m: m.get("method") == "terminal/output")["params"]
                seen.append(out["data"])
                phone.rpc(None, "terminal/ack", terminalId=tid, offset=out["end"])
                if re.search("kumanda-ok", "".join(seen)):
                    break
                if "\x1b[6n" in out["data"]:  # an emulator would answer the cursor query
                    phone.rpc(None, "terminal/input", terminalId=tid, data="\x1b[1;1R")
            phone.ok("terminal/close", terminalId=tid)
            assert phone.notified("terminal/exited")["reason"] == "client"
    finally:
        harness.store.close()
