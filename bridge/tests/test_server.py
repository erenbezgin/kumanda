"""WebSocket protocol tests with a fake agent (no Claude process involved)."""

import asyncio
import contextlib

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import kumanda_bridge.server as server_mod
from kumanda_bridge import schema as s
from kumanda_bridge.agents import AVAILABLE, NOT_LOGGED_IN, AgentRegistry, AgentStatus, Backend, agent_from_backends
from kumanda_bridge.config import Config
from kumanda_bridge.errors import SessionBusy
from kumanda_bridge.hub import Hub
from kumanda_bridge.identity import TailscaleGuard
from kumanda_bridge.server import CLOSE_UNAUTHORIZED, Bridge, create_app
from kumanda_bridge.sessions import SessionManager
from kumanda_bridge.store import Store

TOKEN = "test-token-0123456789-abcdefghijklmnopqrstuv"


class FakeSession:
    """Echo agent: a prompt containing 'write' asks for a Write approval first."""

    def __init__(self, manager, session_id, cwd, launch=None):
        self.manager, self.session_id, self.cwd = manager, session_id, cwd
        self.launch = launch
        self.agent = launch.agent if launch else "claude"
        self.task = None
        self.busy = self.closing = self.closed = False

    async def start(self):
        self.task = asyncio.get_running_loop().create_future()

    def submit_prompt(self, text):
        if self.busy:
            raise SessionBusy(self.session_id)
        self.busy = True
        future = asyncio.get_running_loop().create_future()

        async def turn():
            status = s.STATUS_COMPLETED
            if "write" in text:
                name = ".env" if "secret" in text else "hello.txt"
                decision = await self.manager.broker.request(
                    self.session_id,
                    {"toolCallId": "toolu_w", "toolName": "Write", "title": f"Write {name}", "kind": "edit",
                     "rawInput": {"file_path": f"{self.cwd}\{name}", "content": "selam"}},
                )
                if decision.option_id == s.OPTION_DENY_AND_STOP:
                    status = s.STATUS_CANCELLED_BY_USER
                text_out = f"decision={decision.option_id}"
            else:
                text_out = f"echo: {text}"
            self.manager.emit(self.session_id, {"sessionUpdate": "agent_message_chunk", "content": s.text_content(text_out)})
            end = {
                "sessionUpdate": "turn_end",
                "status": status,
                "stopReason": "end_turn" if status == s.STATUS_COMPLETED else "cancelled",
                "isError": False,
            }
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


@pytest.fixture(autouse=True)
def no_auth_delay(monkeypatch):
    monkeypatch.setattr(server_mod, "FAILED_AUTH_DELAY_SECONDS", 0)


@pytest.fixture
def env(tmp_path):
    projects = tmp_path / "projects"
    (projects / "app").mkdir(parents=True)
    (tmp_path / "outside").mkdir()

    manager_ref = []

    @contextlib.contextmanager
    def make(roots=(str(projects),), agy=False, max_mode="all", tailscale=None, token_dir=None):
        config = Config(allowed_roots=tuple(roots), data_dir=tmp_path / ".data", permission_timeout_seconds=5,
                        max_approval_mode=max_mode)
        store = Store(tmp_path / "kumanda.db")
        hub = Hub()
        registry = AgentRegistry(config, lambda c: [
            AgentStatus("claude", "Claude Code", AVAILABLE, "Hazır", ("claude.exe",)),
            AgentStatus("codex", "Codex", AVAILABLE, "Hazır", ("codex.exe",)),
            AgentStatus("gemini", "Gemini CLI", NOT_LOGGED_IN, "GEMINI_API_KEY ayarlanmamış."),
        ] if not agy else [
            AgentStatus("claude", "Claude Code", AVAILABLE, "Hazır", ("claude.exe",)),
            agent_from_backends("gemini", [
                Backend("gemini-cli", "Gemini CLI", NOT_LOGGED_IN, "GEMINI_API_KEY ayarlanmamış."),
                Backend("antigravity", "Antigravity (agy)", AVAILABLE, "Hazır", ("agy.exe",)),
            ]),
        ])
        manager = SessionManager(config=config, store=store, hub=hub, cli_path=None, session_factory=FakeSession,
                                 registry=registry)
        manager_ref.append(manager)
        app = create_app(Bridge(config=config, token=TOKEN, store=store, hub=hub, manager=manager,
                                token_dir=token_dir), tailscale)
        try:
            with TestClient(app) as client:
                yield client
        finally:
            store.close()

    return make, projects, tmp_path


class Peer:
    def __init__(self, ws):
        self.ws = ws
        self.updates = []

    def rpc(self, request_id, method, **params):
        self.ws.send_json({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})

    def recv_until(self, predicate, limit=200):
        for _ in range(limit):
            message = self.ws.receive_json()
            if message.get("method") == "session/update":
                self.updates.append(message)
            if predicate(message):
                return message
        raise AssertionError("expected message never arrived")

    def response(self, request_id):
        return self.recv_until(lambda m: m.get("id") == request_id and "method" not in m)

    def initialize(self, **params):
        self.rpc("init", "initialize", token=TOKEN, **params)
        return self.response("init")["result"]

    def kinds(self):
        return [m["params"]["update"]["sessionUpdate"] for m in self.updates]


def is_update(kind):
    return lambda m: m.get("method") == "session/update" and m["params"]["update"]["sessionUpdate"] == kind


def is_permission_request(m):
    return m.get("method") == "session/request_permission"


# ----------------------------------------------------------------- HTTP side


def test_test_page_and_health(env):
    make, _, _ = env
    with make() as client:
        page = client.get("/")
        assert page.status_code == 200 and "kumanda" in page.text
        assert "default-src 'none'" in page.headers["content-security-policy"]
        assert TOKEN not in page.text
        assert client.get("/healthz").json()["ok"] is True
        assert client.get("/docs").status_code == 404


# --------------------------------------------------------------- token check


@pytest.mark.parametrize(
    "first",
    [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"token": "wrong"}},
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"token": TOKEN[:-1]}},
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        {"jsonrpc": "2.0", "id": 1, "method": "session/new", "params": {"cwd": "C:/", "token": TOKEN}},
        "not json",
    ],
)
def test_websocket_rejects_clients_without_a_valid_token(env, first):
    make, _, _ = env
    with make() as client, client.websocket_connect("/ws") as ws:
        if isinstance(first, str):
            ws.send_text(first)
        else:
            ws.send_json(first)
        assert ws.receive_json()["error"]["code"] == s.AUTH_REQUIRED
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == CLOSE_UNAUTHORIZED


def test_valid_token_is_accepted(env):
    make, _, _ = env
    with make() as client, client.websocket_connect("/ws") as ws:
        result = Peer(ws).initialize()
        assert result["protocolVersion"] == 1
        assert result["sessions"] == [] and result["latestSeq"] == 0


def test_garbage_after_initialize_gets_json_rpc_errors(env):
    make, _, _ = env
    with make() as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        peer.initialize()
        ws.send_text("{oops")
        assert peer.recv_until(lambda m: "error" in m)["error"]["code"] == s.PARSE_ERROR
        peer.rpc(7, "no/such/method")
        assert peer.response(7)["error"]["code"] == s.METHOD_NOT_FOUND
        peer.rpc(8, "initialize", token=TOKEN)
        assert peer.response(8)["error"]["code"] == s.INVALID_REQUEST


# ------------------------------------------------------------- allowed_roots


def test_session_outside_allowed_roots_is_refused(env):
    make, projects, tmp = env
    with make() as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        peer.initialize()
        for i, cwd in enumerate([str(tmp / "outside"), str(projects / ".." / "outside"), "relative/dir", str(tmp)]):
            peer.rpc(i, "session/new", cwd=cwd)
            assert peer.response(i)["error"]["code"] == s.PATH_NOT_ALLOWED


def test_folders_list_browses_only_inside_allowed_roots(env):
    make, projects, tmp = env
    with make() as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        peer.initialize()
        peer.rpc(1, "folders/list")
        assert [f["path"] for f in peer.response(1)["result"]["folders"]] == [str(projects)]
        peer.rpc(2, "folders/list", path=str(projects))
        listing = peer.response(2)["result"]
        assert [f["name"] for f in listing["folders"]] == ["app"]
        assert listing["parent"] is None
        peer.rpc(3, "folders/list", path=str(tmp / "outside"))
        assert peer.response(3)["error"]["code"] == s.PATH_NOT_ALLOWED


def test_agents_report_their_status_and_only_available_ones_start(env):
    make, projects, _ = env
    with make() as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        agents = peer.initialize()["agents"]
        assert [(a["id"], a["status"]) for a in agents] == [
            ("claude", "available"), ("codex", "available"), ("gemini", "not_logged_in")]
        assert {k: agents[2][k] for k in ("id", "title", "status", "message", "defaultBackend")} == {
            "id": "gemini", "title": "Gemini CLI", "status": "not_logged_in",
            "message": "GEMINI_API_KEY ayarlanmamış.", "defaultBackend": "gemini-cli"}
        peer.rpc(1, "session/new", cwd=str(projects), agent="codex")
        sid = peer.response(1)["result"]["sessionId"]
        peer.rpc(2, "session/list")
        [info] = peer.response(2)["result"]["sessions"]
        assert (info["sessionId"], info["agent"]) == (sid, "codex")
        started = next(m for m in peer.updates if m["params"]["update"].get("cwd"))
        assert started["params"]["update"]["agent"] == "codex"
        peer.rpc(3, "session/new", cwd=str(projects), agent="gemini")
        error = peer.response(3)["error"]
        assert error["code"] == s.AGENT_START_FAILED and "GEMINI_API_KEY" in error["message"]
        peer.rpc(4, "session/new", cwd=str(projects), agent="copilot")
        assert peer.response(4)["error"]["code"] == s.INVALID_PARAMS


def test_several_agents_can_work_in_the_same_folder(env):
    make, projects, _ = env
    with make() as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        peer.initialize()
        for request_id, agent in enumerate(["claude", "codex", "claude"], 1):
            peer.rpc(request_id, "session/new", cwd=str(projects / "app"), agent=agent)
            assert "sessionId" in peer.response(request_id)["result"]
        peer.rpc(9, "session/list")
        sessions = peer.response(9)["result"]["sessions"]
        assert sorted(s_["agent"] for s_ in sessions if s_["state"] == "idle") == ["claude", "claude", "codex"]


def test_empty_allowed_roots_refuses_every_session(env):
    make, projects, _ = env
    with make(roots=()) as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        peer.initialize()
        peer.rpc(1, "session/new", cwd=str(projects))
        error = peer.response(1)["error"]
        assert error["code"] == s.PATH_NOT_ALLOWED and "allowed_roots" in error["message"]


# ------------------------------------------------- prompts, approvals, replay


def open_session(peer, cwd):
    peer.rpc("new", "session/new", cwd=str(cwd))
    return peer.response("new")["result"]["sessionId"]


def prompt(peer, request_id, session_id, text):
    peer.rpc(request_id, "session/prompt", sessionId=session_id, prompt=[{"type": "text", "text": text}])


def test_deny_flow_and_incremental_replay(env):
    make, projects, _ = env
    with make() as client:
        with client.websocket_connect("/ws") as ws:
            peer = Peer(ws)
            peer.initialize()
            sid = open_session(peer, projects / "app")
            prompt(peer, 1, sid, "hello")
            assert peer.response(1)["result"] == {"stopReason": "end_turn", "status": "completed"}
            checkpoint = peer.updates[-1]["params"]["seq"]

            prompt(peer, 2, sid, "please write")
            request = peer.recv_until(is_permission_request)
            assert request["params"]["toolCall"]["toolName"] == "Write"
            ws.send_json({"jsonrpc": "2.0", "id": request["id"],
                          "result": {"outcome": {"outcome": "selected", "optionId": "deny"}, "message": "hayır"}})
            assert peer.response(2)["result"]["status"] == "completed"
            resolved = next(m for m in peer.updates if m["params"]["update"]["sessionUpdate"] == "permission_resolved")
            assert resolved["params"]["update"]["optionId"] == "deny"
            assert resolved["params"]["update"]["note"] == "hayır"
            seen_after = [m["params"]["seq"] for m in peer.updates if m["params"]["seq"] > checkpoint]

        # Reconnect from the checkpoint: exactly the newer events, oldest first.
        with client.websocket_connect("/ws") as ws:
            peer2 = Peer(ws)
            result = peer2.initialize(lastSeq=checkpoint)
            assert result["replay"] == {"count": len(seen_after), "truncated": False}
            replayed = [ws.receive_json()["params"]["seq"] for _ in range(len(seen_after))]
            assert replayed == seen_after


def test_session_history_pages_through_one_sessions_stored_events(env):
    make, projects, _ = env
    with make() as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        peer.initialize()
        sid = open_session(peer, projects)
        other = open_session(peer, projects / "app")
        for request_id, session_id, text in ((1, sid, "one"), (2, other, "elsewhere"), (3, sid, "two")):
            prompt(peer, request_id, session_id, text)
            peer.response(request_id)
        own = [m["params"] for m in peer.updates if m["params"]["sessionId"] == sid]

        peer.rpc(4, "session/history", sessionId=sid)
        assert peer.response(4)["result"] == {"events": own, "hasMore": False}

        peer.rpc(5, "session/history", sessionId=sid, limit=3)
        newest = peer.response(5)["result"]
        assert newest == {"events": own[-3:], "hasMore": True}
        peer.rpc(6, "session/history", sessionId=sid, beforeSeq=newest["events"][0]["seq"], limit=1000)
        assert peer.response(6)["result"] == {"events": own[:-3], "hasMore": False}

        # Closed sessions keep their history.
        peer.rpc(7, "session/close", sessionId=sid)
        peer.response(7)
        peer.rpc(8, "session/history", sessionId=sid, limit=1)
        [last] = peer.response(8)["result"]["events"]
        assert last["update"] == {"sessionUpdate": "session_state", "state": "closed", "reason": "client"}

        peer.rpc(9, "session/history", sessionId="sess_unknown")
        assert peer.response(9)["error"]["code"] == s.SESSION_NOT_FOUND
        for request_id, bad in enumerate(({"limit": 0}, {"limit": 1001}, {"limit": True}, {"beforeSeq": "7"}), 10):
            peer.rpc(request_id, "session/history", sessionId=sid, **bad)
            assert peer.response(request_id)["error"]["code"] == s.INVALID_PARAMS


def test_pending_approval_survives_reconnect_and_busy_session_is_refused(env):
    make, projects, _ = env
    with make() as client:
        with client.websocket_connect("/ws") as ws:
            peer = Peer(ws)
            peer.initialize()
            sid = open_session(peer, projects)
            prompt(peer, 1, sid, "write something")
            request = peer.recv_until(is_permission_request)
            prompt(peer, 2, sid, "second prompt")
            assert peer.response(2)["error"]["code"] == s.SESSION_BUSY
        # The phone dropped off without answering.
        with client.websocket_connect("/ws") as ws:
            peer2 = Peer(ws)
            assert peer2.initialize()["pendingPermissions"] == 1
            again = peer2.recv_until(is_permission_request)
            assert again["id"] == request["id"] and again["params"] == request["params"]
            ws.send_json({"jsonrpc": "2.0", "id": again["id"],
                          "result": {"outcome": {"outcome": "selected", "optionId": "allow"}}})
            end = peer2.recv_until(is_update("turn_end"))
            assert end["params"]["update"]["status"] == "completed"
            assert peer2.recv_until(is_update("session_state"))["params"]["update"]["state"] == "idle"


def test_deny_and_stop_and_close(env):
    make, projects, _ = env
    with make() as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        peer.initialize()
        sid = open_session(peer, projects)
        prompt(peer, 1, sid, "write")
        request = peer.recv_until(is_permission_request)
        ws.send_json({"jsonrpc": "2.0", "id": request["id"],
                      "result": {"outcome": {"outcome": "selected", "optionId": "deny_and_stop"}}})
        assert peer.response(1)["result"] == {"stopReason": "cancelled", "status": "cancelled_by_user"}

        peer.rpc(2, "session/close", sessionId=sid)
        assert peer.response(2)["result"] == {}
        # The closed state is emitted before the close response.
        states = [m["params"]["update"] for m in peer.updates if m["params"]["update"]["sessionUpdate"] == "session_state"]
        assert states[-1] == {"sessionUpdate": "session_state", "state": "closed", "reason": "client"}
        peer.rpc(3, "session/list")
        [info] = peer.response(3)["result"]["sessions"]
        assert (info["state"], info["closeReason"]) == ("closed", "client")
        prompt(peer, 4, sid, "after close")
        assert peer.response(4)["error"]["code"] == s.SESSION_NOT_FOUND


def test_session_options_pick_a_backend_and_are_recorded(env):
    make, projects, _ = env
    with make(agy=True) as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        gemini = peer.initialize()["agents"][1]
        assert gemini["status"] == "available" and gemini["defaultBackend"] == "antigravity"
        assert [b["id"] for b in gemini["backends"]] == ["gemini-cli", "antigravity"]
        peer.rpc(1, "session/new", cwd=str(projects), agent="gemini", model="gemini-4-neon", effort="high")
        result = peer.response(1)["result"]
        assert (result["backend"], result["model"], result["effort"]) == ("antigravity", "gemini-4-neon", "high")
        started = next(m for m in peer.updates if m["params"]["update"].get("cwd"))["params"]["update"]
        assert (started["backend"], started["model"], started["effort"]) == ("antigravity", "gemini-4-neon", "high")
        peer.rpc(2, "session/list")
        [info] = peer.response(2)["result"]["sessions"]
        assert (info["backend"], info["model"], info["effort"]) == ("antigravity", "gemini-4-neon", "high")
        # The named backend is used even when another one is the default; it must be able to run.
        peer.rpc(3, "session/new", cwd=str(projects), agent="gemini", backend="gemini-cli")
        error = peer.response(3)["error"]
        assert error["code"] == s.AGENT_START_FAILED and "GEMINI_API_KEY" in error["message"]
        peer.rpc(4, "session/new", cwd=str(projects), agent="gemini", backend="copilot")
        assert peer.response(4)["error"]["code"] == s.INVALID_PARAMS
        # A single-backend agent without options records its default backend.
        peer.rpc(5, "session/new", cwd=str(projects), agent="claude")
        result = peer.response(5)["result"]
        assert (result["backend"], result["model"], result["effort"]) == ("claude-code", None, None)


@pytest.mark.parametrize("params", [
    {"model": "--dangerously-skip-permissions"},
    {"model": "opus; calc"},
    {"model": 5},
    {"effort": "turbo"},
    {"backend": ["antigravity"]},
])
def test_bad_session_options_are_invalid_params(env, params):
    make, projects, _ = env
    with make(agy=True) as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        peer.initialize()
        peer.rpc(1, "session/new", cwd=str(projects), agent="gemini", **params)
        assert peer.response(1)["error"]["code"] == s.INVALID_PARAMS


def test_gemini_cli_takes_no_effort(env):
    make, projects, _ = env
    with make() as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        peer.initialize()
        peer.rpc(1, "session/new", cwd=str(projects), agent="gemini", backend="gemini-cli", effort="high")
        assert peer.response(1)["error"]["code"] == s.INVALID_PARAMS


def test_ide_open_only_with_found_ides_and_allowed_folders(env):
    make, projects, tmp = env
    with make() as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        assert peer.initialize()["ides"] == []
        peer.rpc(1, "ide/open", path=str(projects), ide="vscode")
        assert peer.response(1)["error"]["code"] == s.IDE_NOT_AVAILABLE
        peer.rpc(2, "ide/open", path=str(tmp / "outside"), ide="vscode")
        assert peer.response(2)["error"]["code"] == s.PATH_NOT_ALLOWED
        peer.rpc(3, "agents/list")
        result = peer.response(3)["result"]
        assert [a["id"] for a in result["agents"]] == ["claude", "codex", "gemini"] and result["ides"] == []
        assert result["agents"][0]["backends"][0]["models"]


def test_git_methods_over_the_socket(env):
    import subprocess

    from kumanda_bridge import gitview

    git = gitview.find_git()
    if git is None:
        pytest.skip("git is not installed")
    make, projects, tmp = env
    app = projects / "app"
    run = lambda *a: subprocess.run([git, "-c", "user.name=T", "-c", "user.email=t@example.invalid", *a],  # noqa: E731
                                    cwd=app, check=True, capture_output=True)
    run("init", "-q")
    (app / "a.txt").write_text("a\n", encoding="utf-8")
    with make() as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        peer.initialize()
        peer.rpc(1, "session/new", cwd=str(app), agent="codex")
        sid = peer.response(1)["result"]["sessionId"]
        run("add", ".")
        run("commit", "-q", "-m", "agent commit")
        peer.rpc(2, "git/log", path=str(app))
        [commit] = peer.response(2)["result"]["commits"]
        assert commit["subject"] == "agent commit"
        assert commit["sessions"] == [{"sessionId": sid, "agent": "codex"}]
        peer.rpc(3, "git/status", path=str(app))
        assert peer.response(3)["result"]["clean"] is True
        peer.rpc(4, "git/diff", path=str(app), commit=commit["hash"])
        diff = peer.response(4)["result"]
        assert diff["files"][0]["path"] == "a.txt" and diff["commit"]["sessions"][0]["agent"] == "codex"
        peer.rpc(5, "git/diff", path=str(app), commit="--help")
        assert peer.response(5)["error"]["code"] == s.INVALID_PARAMS
        peer.rpc(6, "git/status", path=str(tmp / "outside"))
        assert peer.response(6)["error"]["code"] == s.PATH_NOT_ALLOWED
        peer.rpc(7, "git/log", path=str(app), limit=0)
        assert peer.response(7)["error"]["code"] == s.INVALID_PARAMS


# ------------------------------------------------------------ approval modes


def _resolved(peer):
    return [m["params"]["update"] for m in peer.updates if m["params"]["update"]["sessionUpdate"] == "permission_resolved"]


def test_modes_are_offered_per_agent_and_capped_by_config(env):
    make, projects, _ = env
    with make() as client, client.websocket_connect("/ws") as ws:
        result = Peer(ws).initialize()
        assert result["maxApprovalMode"] == "all"
        modes = {a["id"]: a["approvalModes"] for a in result["agents"]}
        assert modes == {"claude": ["ask", "edits", "all"], "codex": ["ask", "edits"], "gemini": ["ask", "edits", "all"]}
    with make(max_mode="edits") as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        assert peer.initialize()["agents"][0]["approvalModes"] == ["ask", "edits"]
        peer.rpc(1, "session/new", cwd=str(projects))
        sid = peer.response(1)["result"]["sessionId"]
        peer.rpc(2, "session/set_approval_mode", sessionId=sid, mode="all")
        assert peer.response(2)["error"]["code"] == s.INVALID_PARAMS


def test_edits_mode_approves_a_write_in_the_folder_without_asking(env):
    make, projects, _ = env
    with make() as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        peer.initialize()
        peer.rpc(1, "session/new", cwd=str(projects))
        sid = peer.response(1)["result"]["sessionId"]
        peer.rpc(2, "session/set_approval_mode", sessionId=sid, mode="edits", duration="session")
        assert peer.response(2)["result"] == {"mode": "edits", "duration": "session", "expiresAt": None}
        changed = next(m for m in peer.updates if m["params"]["update"]["sessionUpdate"] == "approval_mode")
        assert changed["params"]["update"]["mode"] == "edits"
        peer.rpc(3, "session/prompt", sessionId=sid, prompt=[{"type": "text", "text": "write it"}])
        response = peer.response(3)  # no session/request_permission came first: recv_until would have returned it
        assert response["result"]["status"] == "completed"
        [resolved] = _resolved(peer)
        assert resolved["decidedBy"] == "auto:edits_in_folder" and resolved["optionId"] == "allow"
        assert "reason" in resolved
        assert not any(m.get("method") == "session/request_permission" for m in peer.updates)
        peer.rpc(4, "session/list")
        [info] = peer.response(4)["result"]["sessions"]
        assert info["approvalMode"] == {"mode": "edits", "duration": "session", "expiresAt": None}


def test_never_rules_still_ask_and_say_why(env):
    make, projects, _ = env
    with make() as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        peer.initialize()
        peer.rpc(1, "session/new", cwd=str(projects))
        sid = peer.response(1)["result"]["sessionId"]
        peer.rpc(2, "session/set_approval_mode", sessionId=sid, mode="all")
        peer.response(2)
        peer.rpc(3, "session/prompt", sessionId=sid, prompt=[{"type": "text", "text": "write the secret"}])
        request = peer.recv_until(lambda m: m.get("method") == "session/request_permission")
        assert request["params"]["autoApproval"]["rule"] == "secret_file"
        ws.send_json({"jsonrpc": "2.0", "id": request["id"],
                      "result": {"outcome": {"outcome": "selected", "optionId": "deny"}}})
        assert peer.response(3)["result"]["status"] == "completed"
        assert _resolved(peer)[-1]["decidedBy"] == "client"


def test_turning_a_mode_on_approves_what_is_waiting(env):
    make, projects, _ = env
    with make() as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        peer.initialize()
        peer.rpc(1, "session/new", cwd=str(projects))
        sid = peer.response(1)["result"]["sessionId"]
        peer.rpc(2, "session/prompt", sessionId=sid, prompt=[{"type": "text", "text": "write it"}])
        request = peer.recv_until(lambda m: m.get("method") == "session/request_permission")
        assert "autoApproval" not in request["params"]  # ask mode: nothing to explain
        peer.rpc(3, "session/set_approval_mode", sessionId=sid, mode="edits", duration="turn")
        peer.response(3)
        assert peer.response(2)["result"]["status"] == "completed"
        assert _resolved(peer)[-1]["decidedBy"] == "auto:edits_in_folder"
        # "turn": back to ask when the turn ends.
        modes = [m["params"]["update"] for m in peer.updates
                 if m["params"]["update"]["sessionUpdate"] == "approval_mode"]
        assert [(m["mode"], m["reason"]) for m in modes] == [("edits", "client"), ("ask", "turn_end")]


def test_codex_cannot_get_all_and_bad_values_are_refused(env):
    make, projects, _ = env
    with make() as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        peer.initialize()
        peer.rpc(1, "session/new", cwd=str(projects), agent="codex")
        sid = peer.response(1)["result"]["sessionId"]
        for i, params in enumerate([{"mode": "all"}, {"mode": "yolo"}, {"mode": "edits", "duration": "forever"}, {}]):
            peer.rpc(10 + i, "session/set_approval_mode", sessionId=sid, **params)
            assert peer.response(10 + i)["error"]["code"] == s.INVALID_PARAMS, params
        peer.rpc(20, "session/set_approval_mode", sessionId="sess_nope", mode="edits")
        assert peer.response(20)["error"]["code"] == s.SESSION_NOT_FOUND
        peer.rpc(21, "session/set_approval_mode", sessionId=sid, mode="edits", duration="30m")
        result = peer.response(21)["result"]
        assert result["duration"] == "30m" and result["expiresAt"].endswith("Z")


def test_timed_mode_expires(env, monkeypatch):
    import kumanda_bridge.sessions as sessions_mod

    monkeypatch.setattr(sessions_mod, "TIMED_SECONDS", 0.3)
    make, projects, _ = env
    with make() as client, client.websocket_connect("/ws") as ws:
        peer = Peer(ws)
        peer.initialize()
        peer.rpc(1, "session/new", cwd=str(projects))
        sid = peer.response(1)["result"]["sessionId"]
        peer.rpc(2, "session/set_approval_mode", sessionId=sid, mode="all", duration="30m")
        peer.response(2)
        expired = peer.recv_until(lambda m: m.get("method") == "session/update"
                                  and m["params"]["update"].get("reason") == "expired")
        assert expired["params"]["update"]["mode"] == "ask"


def test_mode_timer_that_fires_early_is_armed_again():
    """Windows can run the timer a few ms before expiry; the mode must still end later."""
    import kumanda_bridge.sessions as sessions_mod

    async def run():
        manager = SessionManager.__new__(SessionManager)
        soon = sessions_mod.datetime.now(sessions_mod.timezone.utc) + sessions_mod.timedelta(minutes=1)
        manager._modes = {"sess": sessions_mod.ApprovalMode("all", "30m", soon)}
        manager._mode_timers = {}
        manager._on_mode_timer("sess")
        assert manager._modes["sess"].mode == "all"
        assert not manager._mode_timers["sess"].cancelled()
        manager._mode_timers["sess"].cancel()

    asyncio.run(run())


# ------------------------------------------------------------ tailscale serve port

TS_URL = "ws://testserver:8766/ws"
LOCAL_URL = "ws://testserver:8765/ws"


def guard(logins=("ben@gmail.com",), peer_check=None):
    return TailscaleGuard.create(8766, logins, peer_check)


def test_tailscale_port_accepts_an_allowed_login_and_still_needs_the_token(env):
    make, _, _ = env
    with make(tailscale=guard()) as client:
        with client.websocket_connect(TS_URL, headers={"Tailscale-User-Login": "Ben@Gmail.com"}) as ws:
            assert Peer(ws).initialize()["protocolVersion"] == 1
        with client.websocket_connect(TS_URL, headers={"Tailscale-User-Login": "ben@gmail.com"}) as ws:
            ws.send_json({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"token": "wrong"}})
            assert ws.receive_json()["error"]["code"] == s.AUTH_REQUIRED


@pytest.mark.parametrize("headers", [
    {},
    {"Tailscale-User-Login": "baskasi@gmail.com"},
    {"Tailscale-User-Login": ""},
])
def test_tailscale_port_refuses_other_or_missing_logins(env, headers):
    make, _, _ = env
    with make(tailscale=guard()) as client:
        with pytest.raises(WebSocketDisconnect) as closed:
            with client.websocket_connect(TS_URL, headers=headers):
                pass
        assert closed.value.code == 1008
        page = client.get("http://testserver:8766/", headers=headers)
        assert page.status_code == 403 and "kumanda" not in page.text


def test_duplicate_login_headers_are_refused(env):
    make, _, _ = env
    with make(tailscale=guard()) as client:
        response = client.get("http://testserver:8766/healthz",
                              headers=[("Tailscale-User-Login", "baskasi@gmail.com"),
                                       ("Tailscale-User-Login", "ben@gmail.com")])
        assert response.status_code == 403


def test_tailscale_port_refuses_connections_not_made_by_tailscaled(env):
    make, _, _ = env
    seen = []

    def peer_check(client_port, server_port):
        seen.append((client_port, server_port))
        return "bağlantıyı başka bir süreç açtı"

    with make(tailscale=guard(peer_check=peer_check)) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(TS_URL, headers={"Tailscale-User-Login": "ben@gmail.com"}):
                pass
    assert seen == [(50000, 8766)]  # TestClient's fake client port


def test_headers_mean_nothing_on_the_normal_port(env):
    """A fake header on the local port neither lets anyone in nor locks anyone out."""
    make, _, _ = env
    calls = []
    with make(tailscale=guard(peer_check=lambda *a: calls.append(a))) as client:
        with client.websocket_connect(LOCAL_URL, headers={"Tailscale-User-Login": "baskasi@gmail.com"}) as ws:
            assert Peer(ws).initialize()["protocolVersion"] == 1
        with client.websocket_connect(LOCAL_URL, headers={"Tailscale-User-Login": "ben@gmail.com"}) as ws:
            ws.send_json({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"token": "wrong"}})
            assert ws.receive_json()["error"]["code"] == s.AUTH_REQUIRED
        assert client.get("http://testserver:8765/healthz").status_code == 200
    assert calls == []


def test_pending_tailscale_guard_fails_closed_until_allowed_and_recloses_on_close(env):
    """Before Tailscale setup finishes, every request on the Tailscale port gets 403 while the local port works."""
    make, _, _ = env
    pending = TailscaleGuard.pending(8766, peer_check=None)
    assert not pending.ready
    with make(tailscale=pending) as client:
        # Local port works right away.
        assert client.get("http://testserver:8765/healthz").status_code == 200
        with client.websocket_connect(LOCAL_URL) as ws:
            assert Peer(ws).initialize()["protocolVersion"] == 1

        # Tailscale port refuses HTTP and WebSocket even with a login header.
        assert client.get("http://testserver:8766/healthz",
                          headers={"Tailscale-User-Login": "ben@gmail.com"}).status_code == 403
        with pytest.raises(WebSocketDisconnect) as closed:
            with client.websocket_connect(TS_URL, headers={"Tailscale-User-Login": "ben@gmail.com"}):
                pass
        assert closed.value.code == 1008

        # Once allowed logins are known, the Tailscale port opens for them only.
        pending.allow(["ben@gmail.com"])
        assert pending.ready
        assert client.get("http://testserver:8766/healthz",
                          headers={"Tailscale-User-Login": "ben@gmail.com"}).status_code == 200
        assert client.get("http://testserver:8766/healthz",
                          headers={"Tailscale-User-Login": "baskasi@gmail.com"}).status_code == 403
        with client.websocket_connect(TS_URL, headers={"Tailscale-User-Login": "Ben@Gmail.com"}) as ws:
            assert Peer(ws).initialize()["protocolVersion"] == 1

        # Closing fails closed again.
        pending.close()
        assert not pending.ready
        assert client.get("http://testserver:8766/healthz",
                          headers={"Tailscale-User-Login": "ben@gmail.com"}).status_code == 403


# ------------------------------------------------------------------ rotate-token


def test_rotated_token_cuts_connected_clients_and_replaces_the_old_one(env, monkeypatch, tmp_path):
    from kumanda_bridge.security import TOKEN_FILE_NAME, load_or_create_token

    monkeypatch.setattr(server_mod, "TOKEN_WATCH_SECONDS", 0.05)
    make, _, _ = env
    token_dir = tmp_path / "tokens"
    token_dir.mkdir()
    (token_dir / TOKEN_FILE_NAME).write_text(TOKEN, encoding="utf-8")
    with make(token_dir=token_dir) as client:
        with client.websocket_connect("/ws") as ws:
            Peer(ws).initialize()
            new, created = load_or_create_token(token_dir, rotate=True)
            assert created and new != TOKEN
            with pytest.raises(WebSocketDisconnect) as closed:
                while True:
                    ws.receive_json()
            assert closed.value.code == CLOSE_UNAUTHORIZED
        with client.websocket_connect("/ws") as ws:  # the old token no longer works
            ws.send_json({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"token": TOKEN}})
            assert ws.receive_json()["error"]["code"] == s.AUTH_REQUIRED
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"token": new}})
            assert ws.receive_json()["result"]["protocolVersion"] == 1
