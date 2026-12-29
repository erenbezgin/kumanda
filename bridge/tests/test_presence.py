"""Tests for Dynamic Island PC presence (presence.py and WebSocket presence/set)."""

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from kumanda_bridge import schema as s
from kumanda_bridge import server as server_mod
from kumanda_bridge.agents import AVAILABLE, AgentRegistry, AgentStatus
from kumanda_bridge.catalog import ModelCatalog
from kumanda_bridge.config import Config
from kumanda_bridge.errors import SessionBusy
from kumanda_bridge.hub import Hub
from kumanda_bridge.identity import TailscaleGuard
from kumanda_bridge.presence import Presence, is_loopback_peer
from kumanda_bridge.server import Bridge, create_app
from kumanda_bridge.sessions import SessionManager
from kumanda_bridge.store import Store

TOKEN = "test-token-0123456789-abcdefghijklmnopqrstuv"


class FakeClock:
    def __init__(self, start: float = 100.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakePeerMiddleware:
    """Test-only ASGI wrapper that injects TCP peer, server port and proxy headers."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            headers = []
            peer_host = "127.0.0.1"
            server_port: int | None = 8765
            drop_server = False
            for key, value in scope.get("headers") or ():
                low = key.lower()
                if low == b"x-test-peer":
                    peer_host = value.decode("ascii")
                elif low == b"x-test-port":
                    raw = value.decode("ascii")
                    if raw == "none":
                        drop_server = True
                    else:
                        server_port = int(raw)
                else:
                    headers.append((key, value))
            scope = dict(scope)
            scope["headers"] = headers
            scope["client"] = (peer_host, 50000)
            if drop_server:
                scope.pop("server", None)
            elif server_port is not None:
                scope["server"] = ("127.0.0.1", server_port)
        await self.app(scope, receive, send)


class ApprovalFakeSession:
    def __init__(self, manager, session_id, cwd, launch=None):
        self.manager, self.session_id, self.cwd = manager, session_id, cwd
        self.task = None
        self.busy = self.closing = self.closed = False

    async def start(self):
        import asyncio

        self.task = asyncio.get_running_loop().create_future()

    def submit_prompt(self, text):
        import asyncio

        if self.busy:
            raise SessionBusy(self.session_id)
        self.busy = True
        future = asyncio.get_running_loop().create_future()

        async def turn():
            await self.manager.broker.request(
                self.session_id,
                {"toolCallId": "tool1", "toolName": "Write", "title": "Write a.txt", "kind": "edit", "rawInput": {}},
            )
            end = {"sessionUpdate": s.TURN_END, "status": s.STATUS_COMPLETED, "stopReason": "end_turn", "isError": False}
            self.manager.emit(self.session_id, end)
            self.busy = False
            future.set_result(end)

        self._turn = asyncio.create_task(turn())
        return future

    async def cancel(self):
        return False

    async def close(self):
        self.closed = True
        if self.task and not self.task.done():
            self.task.cancel()


class Peer:
    def __init__(self, ws):
        self.ws = ws

    def rpc(self, request_id, method, **params):
        self.ws.send_json({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})

    def recv_until(self, predicate, limit=100):
        for _ in range(limit):
            message = self.ws.receive_json()
            if predicate(message):
                return message
        raise AssertionError("expected message never arrived")

    def response(self, request_id):
        return self.recv_until(lambda m: m.get("id") == request_id and "method" not in m)

    def initialize(self, **params):
        self.rpc("init", "initialize", token=TOKEN, **params)
        return self.response("init")["result"]


def is_presence(at_pc: bool):
    return lambda m: m.get("method") == s.N_PRESENCE_CHANGED and m.get("params") == {"atPc": at_pc}


@pytest.fixture(autouse=True)
def no_auth_delay(monkeypatch):
    monkeypatch.setattr(server_mod, "FAILED_AUTH_DELAY_SECONDS", 0)


# ------------------------------------------------------------ unit tests


def test_loopback_peer_check():
    for addr in ("127.0.0.1", "127.0.0.2", "::1", "::ffff:127.0.0.1"):
        assert is_loopback_peer(addr), addr
    for addr in ("192.168.1.10", "10.0.0.5", "fe80::1", "testclient", "", None):
        assert not is_loopback_peer(addr), addr


def test_presence_expiry_refresh_and_owner_drop_with_injected_clock():
    clock = FakeClock()
    events: list[bool] = []
    presence = Presence(events.append, ttl_seconds=60.0, clock=clock)

    assert presence.state() == {"atPc": False}
    assert presence.set("island1", True) == {"atPc": True}
    assert events == [True]

    # Refresh at 40 s extends expiry without emitting a duplicate notification.
    clock.advance(40.0)
    assert presence.set("island1", True) == {"atPc": True}
    assert events == [True]

    # Still live 59 s after refresh.
    clock.advance(59.0)
    assert presence.at_pc is True
    assert not presence.expire()

    # Another connection dropping does not clear island1's presence.
    presence.drop_connection("phone1")
    assert presence.at_pc is True

    # Reaches 60 s since last refresh -> expires to False and notifies once.
    clock.advance(1.0)
    assert presence.expire() is True
    assert presence.state() == {"atPc": False}
    assert events == [True, False]

    # Re-setting True then dropping the owner clears immediately.
    presence.set("island2", True)
    presence.drop_connection("island2")
    assert presence.state() == {"atPc": False}
    assert events == [True, False, True, False]

    # Explicit False from non-owner is ignored; owner clears immediately.
    presence.set("island3", True)
    assert presence.set("other", False) == {"atPc": True}
    assert presence.set("island3", False) == {"atPc": False}
    assert events == [True, False, True, False, True, False]


# ------------------------------------------------------------ WebSocket tests


def _make_app(tmp_path, *, clock=None, tailscale=None):
    proj = tmp_path / "proj"
    proj.mkdir(exist_ok=True)
    config = Config(allowed_roots=(str(proj),), data_dir=tmp_path / ".data", permission_timeout_seconds=5)
    store = Store(tmp_path / "kumanda.db")
    hub = Hub()
    registry = AgentRegistry(
        config,
        lambda _c: [AgentStatus("claude", "Claude Code", AVAILABLE, "Hazır", ("claude.exe",))],
    )
    manager = SessionManager(
        config=config,
        store=store,
        hub=hub,
        cli_path=None,
        session_factory=ApprovalFakeSession,
        registry=registry,
    )
    presence_options = {"clock": clock} if clock is not None else {}
    bridge = Bridge(
        config=config,
        token=TOKEN,
        store=store,
        hub=hub,
        manager=manager,
        catalog=ModelCatalog(loaders={}),
        presence_options=presence_options,
    )
    return FakePeerMiddleware(create_app(bridge, tailscale=tailscale)), bridge, store, proj


def test_presence_broadcast_disconnect_and_expiry(tmp_path):
    clock = FakeClock()
    app, bridge, store, _proj = _make_app(tmp_path, clock=clock)
    try:
        with TestClient(app) as client:
            with client.websocket_connect("/ws", headers={"X-Test-Peer": "127.0.0.1", "X-Test-Port": "8765"}) as phone_ws:
                phone = Peer(phone_ws)
                assert phone.initialize(clientInfo={"name": "phone", "kind": "android"})["presence"] == {"atPc": False}

                with client.websocket_connect(
                    "/ws", headers={"X-Test-Peer": "127.0.0.1", "X-Test-Port": "8765"}
                ) as island_ws:
                    island = Peer(island_ws)
                    assert island.initialize(clientInfo={"name": "ada", "kind": "island"})["presence"] == {"atPc": False}

                    island.rpc(1, s.M_PRESENCE_SET, atPc=True)
                    assert island.response(1)["result"] == {"atPc": True}
                    assert phone.recv_until(is_presence(True))["params"] == {"atPc": True}

                    # Non-bool parameter refused.
                    island.rpc(2, s.M_PRESENCE_SET, atPc="yes")
                    assert island.response(2)["error"]["code"] == s.INVALID_PARAMS

                # Island disconnect clears presence immediately for the phone.
                assert phone.recv_until(is_presence(False))["params"] == {"atPc": False}

                # IPv6 loopback and IPv4-mapped loopback also qualify.
                for peer_addr in ("::1", "::ffff:127.0.0.1"):
                    with client.websocket_connect(
                        "/ws", headers={"X-Test-Peer": peer_addr, "X-Test-Port": "8765"}
                    ) as island_ws:
                        island = Peer(island_ws)
                        island.initialize(clientInfo={"name": "ada", "kind": "island"})
                        island.rpc(3, s.M_PRESENCE_SET, atPc=True)
                        assert island.response(3)["result"] == {"atPc": True}
                        assert phone.recv_until(is_presence(True))["params"] == {"atPc": True}
                    assert phone.recv_until(is_presence(False))["params"] == {"atPc": False}

                # Expiry via injected clock updates initialize and broadcasts False on the event loop.
                with client.websocket_connect(
                    "/ws", headers={"X-Test-Peer": "127.0.0.1", "X-Test-Port": "8765"}
                ) as island_ws:
                    island = Peer(island_ws)
                    island.initialize(clientInfo={"name": "ada", "kind": "island"})
                    island.rpc(4, s.M_PRESENCE_SET, atPc=True)
                    assert island.response(4)["result"] == {"atPc": True}
                    assert phone.recv_until(is_presence(True))["params"] == {"atPc": True}
                    clock.advance(60.0)
                    with client.websocket_connect(
                        "/ws", headers={"X-Test-Peer": "127.0.0.1", "X-Test-Port": "8765"}
                    ) as phone2_ws:
                        phone2 = Peer(phone2_ws)
                        assert phone2.initialize(clientInfo={"name": "phone2", "kind": "android"})["presence"] == {
                            "atPc": False
                        }
                    assert phone.recv_until(is_presence(False))["params"] == {"atPc": False}
    finally:
        store.close()


@pytest.mark.parametrize(
    ("client_info", "headers"),
    [
        # Non-island clients on loopback.
        (None, {"X-Test-Peer": "127.0.0.1", "X-Test-Port": "8765"}),
        ({"name": "phone", "kind": "android"}, {"X-Test-Peer": "127.0.0.1", "X-Test-Port": "8765"}),
        ({"name": "bad", "kind": 123}, {"X-Test-Peer": "127.0.0.1", "X-Test-Port": "8765"}),
        # LAN peers claiming to be island.
        ({"name": "ada", "kind": "island"}, {"X-Test-Peer": "192.168.1.25", "X-Test-Port": "8765"}),
        ({"name": "ada", "kind": "island"}, {"X-Test-Peer": "10.0.0.5", "X-Test-Port": "8765"}),
        # Tailscale listener port with valid Tailscale login.
        (
            {"name": "ada", "kind": "island"},
            {"X-Test-Peer": "127.0.0.1", "X-Test-Port": "8766", "Tailscale-User-Login": "user@example.invalid"},
        ),
        # Proxy headers on the normal port (manual tailscale serve misconfiguration).
        (
            {"name": "ada", "kind": "island"},
            {"X-Test-Peer": "127.0.0.1", "X-Test-Port": "8765", "Tailscale-User-Login": "user@example.invalid"},
        ),
        (
            {"name": "ada", "kind": "island"},
            {"X-Test-Peer": "127.0.0.1", "X-Test-Port": "8765", "X-Forwarded-For": "100.64.0.1"},
        ),
        # Missing server port info when TailscaleGuard is attached fails closed.
        ({"name": "ada", "kind": "island"}, {"X-Test-Peer": "127.0.0.1", "X-Test-Port": "none"}),
    ],
)
def test_presence_set_refused_for_untrusted_clients(tmp_path, client_info, headers):
    guard = TailscaleGuard.create(8766, ("user@example.invalid",), peer_check=None)
    app, bridge, store, _proj = _make_app(tmp_path, tailscale=guard)
    try:
        with TestClient(app) as client, client.websocket_connect("/ws", headers=headers) as ws:
            peer = Peer(ws)
            init_params = {} if client_info is None else {"clientInfo": client_info}
            peer.initialize(**init_params)
            peer.rpc(1, s.M_PRESENCE_SET, atPc=True)
            assert peer.response(1)["error"]["code"] == s.INVALID_REQUEST
            assert bridge.features.presence.state() == {"atPc": False}
    finally:
        store.close()


def test_presence_never_hides_or_decides_approvals(tmp_path):
    app, _bridge, store, proj = _make_app(tmp_path)
    try:
        with TestClient(app) as client:
            with (
                client.websocket_connect("/ws", headers={"X-Test-Peer": "127.0.0.1", "X-Test-Port": "8765"}) as phone_ws,
                client.websocket_connect("/ws", headers={"X-Test-Peer": "127.0.0.1", "X-Test-Port": "8765"}) as island_ws,
            ):
                phone, island = Peer(phone_ws), Peer(island_ws)
                phone.initialize(clientInfo={"name": "phone", "kind": "android"})
                island.initialize(clientInfo={"name": "ada", "kind": "island"})

                island.rpc(1, s.M_PRESENCE_SET, atPc=True)
                assert island.response(1)["result"] == {"atPc": True}
                phone.recv_until(is_presence(True))

                # Start a prompt that requests approval; both phone and island must receive it.
                phone.rpc(2, "session/new", cwd=str(proj))
                sid = phone.response(2)["result"]["sessionId"]
                phone.rpc(3, "session/prompt", sessionId=sid, prompt=[{"type": "text", "text": "go"}])
                phone_perm = phone.recv_until(lambda m: m.get("method") == s.M_REQUEST_PERMISSION)
                island_perm = island.recv_until(lambda m: m.get("method") == s.M_REQUEST_PERMISSION)
                assert phone_perm["id"] == island_perm["id"]

                # Answering from the phone still completes the turn normally.
                phone_ws.send_json({
                    "jsonrpc": "2.0",
                    "id": phone_perm["id"],
                    "result": {"outcome": {"outcome": "selected", "optionId": s.OPTION_ALLOW}},
                })
                assert phone.response(3)["result"]["status"] == s.STATUS_COMPLETED
    finally:
        store.close()
