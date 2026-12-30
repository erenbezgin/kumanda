"""Tests for Kanıtlı Bitti (checks.py, check_admin.py, CLI, rules, RPC and runner)."""

from __future__ import annotations

import ast
import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from kumanda_bridge import __main__ as cli
from kumanda_bridge import check_admin, checks, rules, schema
from kumanda_bridge import server as server_mod
from kumanda_bridge.agents import AVAILABLE, AgentRegistry, AgentStatus
from kumanda_bridge.catalog import ModelCatalog
from kumanda_bridge.config import Config
from kumanda_bridge.errors import SessionBusy
from kumanda_bridge.hub import Hub
from kumanda_bridge.proctree import is_process_alive, kill_tree_fallback
from kumanda_bridge.server import Bridge, ClientConnection, create_app
from kumanda_bridge.sessions import SessionManager
from kumanda_bridge.store import Store

TOKEN = "test-token-0123456789-abcdefghijklmnopqrstuv"
PYTHON = getattr(sys, "_base_executable", sys.executable)
windows_only = pytest.mark.skipif(os.name != "nt", reason="cmd.exe and Windows job objects")


class FakeTty(io.StringIO):
    def __init__(self, text: str = "", *, tty: bool = True):
        super().__init__(text)
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


class FakeSession:
    """Scriptable fake agent session emitting tool_call and turn_end updates."""

    def __init__(self, manager, session_id, cwd, launch=None):
        self.manager = manager
        self.session_id = session_id
        self.cwd = cwd
        self.launch = launch
        self.task = None
        self.busy = self.closing = self.closed = False
        self.prompts: list[str] = []

    async def start(self):
        import asyncio

        self.task = asyncio.get_running_loop().create_future()

    def submit_prompt(self, text):
        import asyncio

        if self.busy:
            raise SessionBusy(self.session_id)
        self.prompts.append(text)
        self.busy = True
        future = asyncio.get_running_loop().create_future()

        async def turn():
            if text.startswith("edit"):
                self.manager.emit(
                    self.session_id,
                    {"sessionUpdate": schema.TOOL_CALL, "toolCallId": "t1", "title": "Write a.py", "kind": "edit"},
                )
            elif text.startswith("exec"):
                self.manager.emit(
                    self.session_id,
                    {"sessionUpdate": schema.TOOL_CALL, "toolCallId": "t1", "title": "Bash", "kind": "execute"},
                )
            elif text.startswith("other"):
                self.manager.emit(
                    self.session_id,
                    {"sessionUpdate": schema.TOOL_CALL, "toolCallId": "t1", "title": "mcp.run", "kind": "other"},
                )
            elif text.startswith("read"):
                self.manager.emit(
                    self.session_id,
                    {"sessionUpdate": schema.TOOL_CALL, "toolCallId": "t1", "title": "Read a.py", "kind": "read"},
                )
                self.manager.emit(
                    self.session_id,
                    {"sessionUpdate": schema.TOOL_CALL, "toolCallId": "t2", "title": "Grep", "kind": "search"},
                )
            status = schema.STATUS_COMPLETED
            if "cancel_turn" in text:
                status = schema.STATUS_CANCELLED_BY_USER
            elif "error_turn" in text:
                status = schema.STATUS_ERROR
            end = {
                "sessionUpdate": schema.TURN_END,
                "status": status,
                "stopReason": "end_turn" if status == schema.STATUS_COMPLETED else None,
                "isError": status == schema.STATUS_ERROR,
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


class Peer:
    def __init__(self, ws):
        self.ws = ws
        self.updates: list[dict] = []

    def rpc(self, request_id, method, **params):
        self.ws.send_json({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})

    def recv_until(self, predicate, limit=300):
        for _ in range(limit):
            message = self.ws.receive_json()
            if message.get("method") == schema.M_SESSION_UPDATE:
                self.updates.append(message)
            if predicate(message):
                return message
        raise AssertionError("expected message never arrived")

    def response(self, request_id):
        return self.recv_until(lambda m: m.get("id") == request_id and "method" not in m)

    def initialize(self, **params):
        self.rpc("init", "initialize", token=TOKEN, **params)
        return self.response("init")["result"]


def is_verification(state: str | None = None, session_id: str | None = None):
    def match(m):
        if m.get("method") != schema.M_SESSION_UPDATE:
            return False
        params = m["params"]
        if session_id is not None and params["sessionId"] != session_id:
            return False
        update = params["update"]
        return update.get("sessionUpdate") == schema.VERIFICATION and (state is None or update.get("state") == state)

    return match


def wait_dead(pid: int, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not is_process_alive(pid):
            return True
        time.sleep(0.05)
    return False


def wait_file(path: Path, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file():
            return True
        time.sleep(0.02)
    return False


def _make_bridge(tmp_path, roots, runner):
    data_dir = tmp_path / ".data"
    config = Config(allowed_roots=tuple(str(r) for r in roots), data_dir=data_dir, permission_timeout_seconds=5)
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
        session_factory=FakeSession,
        registry=registry,
        check_runner=runner,
    )
    bridge = Bridge(
        config=config,
        token=TOKEN,
        store=store,
        hub=hub,
        manager=manager,
        catalog=ModelCatalog(loaders={}),
    )
    return bridge, store, manager, data_dir


@pytest.fixture(autouse=True)
def no_auth_delay(monkeypatch):
    monkeypatch.setattr(server_mod, "FAILED_AUTH_DELAY_SECONDS", 0)


# ------------------------------------------------------------ storage / match


def test_checks_load_fails_closed_on_missing_or_broken_file(tmp_path):
    assert checks.load(tmp_path / "missing") == {}
    assert checks.load(tmp_path) == {}

    root = str((tmp_path / "proj").resolve())
    other = str((tmp_path / "proj").resolve()).upper()
    path = tmp_path / checks.CHECKS_FILE_NAME
    bad_payloads = [
        b"",
        b"{bad json",
        b"[]",
        b"null",
        b'"text"',
        b"\xff\xfe\x00",
        b" " * (70 * 1024),
        json.dumps({"relative/path": {"command": "pytest", "timeoutSeconds": 60}}).encode("utf-8"),
        json.dumps({root: {"command": "", "timeoutSeconds": 60}}).encode("utf-8"),
        json.dumps({root: {"command": "   ", "timeoutSeconds": 60}}).encode("utf-8"),
        json.dumps({root: {"command": "pytest\nwhoami", "timeoutSeconds": 60}}).encode("utf-8"),
        json.dumps({root: {"command": "pytest\x00", "timeoutSeconds": 60}}).encode("utf-8"),
        json.dumps({root: {"command": "pytest", "timeoutSeconds": True}}).encode("utf-8"),
        json.dumps({root: {"command": "pytest", "timeoutSeconds": 9}}).encode("utf-8"),
        json.dumps({root: {"command": "pytest", "timeoutSeconds": 3601}}).encode("utf-8"),
        json.dumps({root: {"command": "pytest", "timeoutSeconds": 60.5}}).encode("utf-8"),
        json.dumps({root: {"command": "pytest", "extra": 1}}).encode("utf-8"),
        json.dumps({root: "pytest"}).encode("utf-8"),
    ]
    if other != root:
        bad_payloads.append(
            json.dumps(
                {
                    root: {"command": "pytest", "timeoutSeconds": 60},
                    other: {"command": "npm test", "timeoutSeconds": 60},
                }
            ).encode("utf-8")
        )
    for raw in bad_payloads:
        path.write_bytes(raw)
        assert checks.load(tmp_path) == {}, raw[:60]

    path.unlink()
    path.mkdir()
    assert checks.load(tmp_path) == {}


def test_checks_save_round_trip_and_atomic_write(tmp_path, monkeypatch):
    data = tmp_path / "data"
    root = str((tmp_path / "proj").resolve())
    first = {root: checks.Check(root=root, command="pytest -q", timeout_seconds=120)}
    checks.save(data, first)
    assert checks.load(data) == first
    assert not list(data.glob("*.tmp"))

    before = (data / checks.CHECKS_FILE_NAME).read_bytes()

    def fail_replace(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(OSError, match="disk full"):
        checks.save(data, {root: checks.Check(root=root, command="npm test", timeout_seconds=60)})
    assert (data / checks.CHECKS_FILE_NAME).read_bytes() == before
    assert not list(data.glob("*.tmp"))


def test_match_root_uses_longest_path_component_match(tmp_path):
    parent = tmp_path / "proj"
    child = parent / "sub"
    sibling = tmp_path / "proj-other"
    for folder in (parent, child, sibling):
        folder.mkdir(parents=True)
    defined = {
        str(parent): checks.Check(str(parent), "parent-cmd", 60),
        str(child): checks.Check(str(child), "child-cmd", 60),
    }
    assert checks.match_root(str(parent), defined).command == "parent-cmd"
    assert checks.match_root(str(child), defined).command == "child-cmd"
    assert checks.match_root(str(child / "pkg"), defined).command == "child-cmd"
    assert checks.match_root(str(sibling), defined) is None
    assert checks.match_root(str(tmp_path), defined) is None


# ------------------------------------------------------------ env / decoding


def test_sanitize_env_strips_kumanda_and_recorded_keys():
    checks.record_bridge_env("BRIDGE_INTERNAL_SECRET")
    cleaned = checks.sanitize_env({
        "PATH": "C:\\Windows",
        "KUMANDA_TOKEN": "secret-1",
        "kumanda_port": "8765",
        "BRIDGE_INTERNAL_SECRET": "secret-2",
        "NORMAL_VAR": "ok",
    })
    assert cleaned == {"PATH": "C:\\Windows", "NORMAL_VAR": "ok"}


def test_decode_and_tail_handle_turkish_oem_invalid_bytes_and_limits():
    turkish = "Test geçti: çğıöşü ÇĞİÖŞÜ"
    assert checks.decode_output(turkish.encode("cp857"), oem_encoding="cp857") == turkish

    mixed_invalid = b"bas\xff\xfe\x80son"
    decoded = checks.decode_output(mixed_invalid, oem_encoding="cp857")
    assert "bas" in decoded and "son" in decoded
    # Must encode cleanly as UTF-8 with no lone surrogates.
    decoded.encode("utf-8")

    # Truncated UTF-8 buffer starting mid-character.
    utf8_bytes = ("ö" * 40).encode("utf-8")
    assert checks.decode_output(utf8_bytes[1:], oem_encoding="cp857", truncated=True) == "ö" * 39

    # Tail buffer caps total retained bytes at MAX_OUTPUT_BYTES.
    buf = checks._TailBuffer(max_bytes=16)
    buf.append(b"0123456789")
    buf.append(b"abcdefghij")
    raw, truncated = buf.snapshot()
    assert raw == b"456789abcdefghij" and truncated

    # Tail caps at 40 lines.
    many_lines = "\n".join(f"line {i}" for i in range(60)).encode("utf-8")
    tail = checks.tail_output(many_lines)
    assert tail.splitlines() == [f"line {i}" for i in range(20, 60)]

    # Tail caps at 4096 UTF-8 bytes without splitting multi-byte Turkish chars.
    long_turkish = ("ş" * 3000).encode("utf-8")
    tail = checks.tail_output(long_turkish)
    encoded = tail.encode("utf-8")
    assert len(encoded) <= checks.TAIL_MAX_BYTES
    assert tail == "ş" * (len(encoded) // 2)


# ------------------------------------------------------------ real cmd.exe


@windows_only
def test_real_cmd_exit_0_and_exit_3_and_env_sanitization(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("KUMANDA_TOKEN", "super-secret-value")
    with caplog.at_level("DEBUG"):
        ok = checks.run_check(
            checks.Check(str(tmp_path), "echo ok_marker & (if defined KUMANDA_TOKEN echo LEAK) & echo done & exit /b 0")
        )
        fail = checks.run_check(checks.Check(str(tmp_path), "echo fail_marker & exit /b 3"))
    assert ok.state == schema.VERIFICATION_PASSED and ok.exit_code == 0
    assert "ok_marker" in ok.tail and "done" in ok.tail and "LEAK" not in ok.tail
    assert ok.duration_ms >= 0
    assert fail.state == schema.VERIFICATION_FAILED and fail.exit_code == 3
    assert "fail_marker" in fail.tail
    assert "ok_marker" not in caplog.text and "fail_marker" not in caplog.text


@windows_only
def test_real_cmd_turkish_oem_output(tmp_path):
    oem = checks.default_oem_encoding()
    raw_sample = "sonuç geçti: çğıöşü".encode(oem, errors="replace")
    expected = raw_sample.decode(oem)
    script = tmp_path / "turkish.py"
    script.write_text(f"import sys; sys.stdout.buffer.write({raw_sample!r} + b'\\n')\n", encoding="utf-8")
    outcome = checks.run_check(checks.Check(str(tmp_path), f'"{PYTHON}" "{script}"'), oem_encoding=oem)
    assert outcome.state == schema.VERIFICATION_PASSED
    assert expected in outcome.tail


@windows_only
def test_real_cmd_timeout_kills_grandchild(tmp_path):
    pid_file = tmp_path / "grandchild.pid"
    child_script = tmp_path / "spawn_grandchild.py"
    child_script.write_text(
        "import os, pathlib, subprocess, sys, time\n"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], "
        "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        f"tmp = pathlib.Path({str(pid_file) + '.tmp'!r})\n"
        "tmp.write_text(str(p.pid), encoding='ascii')\n"
        f"os.replace(tmp, {str(pid_file)!r})\n"
        "time.sleep(120)\n",
        encoding="utf-8",
    )
    grandchild_pid = 0
    try:
        outcome = checks.run_check(
            checks.Check(str(tmp_path), f'"{PYTHON}" "{child_script}"', timeout_seconds=10),
            timeout_seconds=6,
        )
        assert outcome.state == schema.VERIFICATION_TIMEOUT
        assert outcome.exit_code is None
        assert pid_file.is_file()
        grandchild_pid = int(pid_file.read_text(encoding="ascii"))
        assert wait_dead(grandchild_pid)
    finally:
        if grandchild_pid:
            kill_tree_fallback(grandchild_pid)


@windows_only
def test_real_cmd_cancel_kills_grandchild(tmp_path):
    pid_file = tmp_path / "cancel_grandchild.pid"
    child_script = tmp_path / "cancel_spawn.py"
    child_script.write_text(
        "import os, pathlib, subprocess, sys, time\n"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], "
        "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        f"tmp = pathlib.Path({str(pid_file) + '.tmp'!r})\n"
        "tmp.write_text(str(p.pid), encoding='ascii')\n"
        f"os.replace(tmp, {str(pid_file)!r})\n"
        "time.sleep(120)\n",
        encoding="utf-8",
    )
    cancel_event = threading.Event()
    result_box: list[checks.CheckOutcome] = []

    def worker():
        result_box.append(
            checks.run_check(
                checks.Check(str(tmp_path), f'"{PYTHON}" "{child_script}"', timeout_seconds=30),
                cancel_event=cancel_event,
            )
        )

    thread = threading.Thread(target=worker)
    thread.start()
    grandchild_pid = 0
    try:
        assert wait_file(pid_file)
        grandchild_pid = int(pid_file.read_text(encoding="ascii"))
        assert is_process_alive(grandchild_pid)
        cancel_event.set()
        thread.join(timeout=10.0)
        assert not thread.is_alive()
        assert result_box[0].state == schema.VERIFICATION_CANCELLED
        assert result_box[0].exit_code is None
        assert wait_dead(grandchild_pid)
    finally:
        cancel_event.set()
        thread.join(timeout=5.0)
        if grandchild_pid:
            kill_tree_fallback(grandchild_pid)


# ------------------------------------------------------------ CLI & rules.py


def test_cli_check_set_list_remove_and_audit(tmp_path, monkeypatch, capsys):
    proj = tmp_path / "proj"
    proj.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    data = tmp_path / "data"
    cfg = tmp_path / "config.toml"
    cfg.write_text(f"allowed_roots = ['{proj}']\n[storage]\ndata_dir = '{data}'\n", encoding="utf-8")

    # Empty list.
    assert cli.main(["--config", str(cfg), "check"]) == 0
    assert "Tanımlı kontrol komutu yok" in capsys.readouterr().out

    # Non-TTY refused.
    monkeypatch.setattr(sys, "stdin", FakeTty("evet\n", tty=False))
    assert cli.main(["--config", str(cfg), "check", "set", str(proj), "pytest -q"]) == 2
    assert checks.load(data) == {}
    capsys.readouterr()

    # Wrong answer refused.
    monkeypatch.setattr(sys, "stdin", FakeTty("yes\n", tty=True))
    assert cli.main(["--config", str(cfg), "check", "set", str(proj), "pytest -q"]) == 2
    assert checks.load(data) == {}
    capsys.readouterr()

    # Folder outside allowed_roots refused.
    monkeypatch.setattr(sys, "stdin", FakeTty("evet\n", tty=True))
    assert cli.main(["--config", str(cfg), "check", "set", str(outside), "pytest -q"]) == 2
    assert checks.load(data) == {}
    capsys.readouterr()

    # Bad timeout refused.
    monkeypatch.setattr(sys, "stdin", FakeTty("evet\n", tty=True))
    assert cli.main(["--config", str(cfg), "check", "set", str(proj), "pytest -q", "--timeout", "9"]) == 2
    assert cli.main(["--config", str(cfg), "check", "set", str(proj), "pytest -q", "--timeout", "3601"]) == 2
    assert checks.load(data) == {}
    capsys.readouterr()

    # Valid set displays exact command and saves atomically with audit row.
    monkeypatch.setattr(sys, "stdin", FakeTty("evet\n", tty=True))
    assert cli.main(["--config", str(cfg), "check", "set", str(proj), "pytest -q", "--timeout", "120"]) == 0
    out = capsys.readouterr().out
    assert "pytest -q" in out and "120 sn" in out
    real_proj = os.path.realpath(proj)
    assert checks.load(data) == {real_proj: checks.Check(real_proj, "pytest -q", 120)}

    # List prints the saved entry.
    assert cli.main(["--config", str(cfg), "check"]) == 0
    assert "pytest -q" in capsys.readouterr().out

    # Remove works non-interactively and missing returns 2.
    monkeypatch.setattr(sys, "stdin", FakeTty("", tty=False))
    assert cli.main(["--config", str(cfg), "check", "remove", str(proj)]) == 0
    assert checks.load(data) == {}
    assert cli.main(["--config", str(cfg), "check", "remove", str(proj)]) == 2

    store = Store(data / "kumanda.db")
    try:
        rows = store.list_audit(10, action="check")
    finally:
        store.close()
    assert [(r["result"], r["detail"]["op"]) for r in rows] == [("ok", "remove"), ("ok", "set")]
    assert rows[1]["detail"]["timeoutSeconds"] == 120


def test_rules_block_check_set_and_remove(tmp_path):
    workspace = tmp_path / "repo"
    data_dir = workspace / ".data"
    data_dir.mkdir(parents=True)
    cfg = Config(allowed_roots=(str(workspace),), data_dir=data_dir)
    rule_set = rules.RuleSet.from_config([], [], protected_paths=rules.protected_paths_for_config(cfg))

    for command in (
        "python -m kumanda_bridge check set C:\\proj pytest",
        "python -m kumanda_bridge --config config.toml check set C:\\proj pytest",
        "python -m kumanda_bridge check --config config.toml set C:\\proj pytest",
        "python -m kumanda_bridge check remove C:\\proj",
        "python -m k`u`manda_bridge ch`eck se`t C:\\proj pytest",
        "kumanda.exe --bridge check set C:\\proj pytest",
        "kumanda.exe --bridge check remove C:\\proj",
    ):
        call = {"toolCallId": "t", "toolName": "Bash", "kind": "execute", "rawInput": {"command": command}}
        assert rules.evaluate(call, agent="claude", mode="all", cwd=str(workspace), rules=rule_set) == rules.Verdict(
            False, rules.NEVER_BRIDGE_FILES
        ), command

    for allowed in (
        "python -m kumanda_bridge check",
        "python -m kumanda_bridge check && echo set",
    ):
        call = {"toolCallId": "t", "toolName": "Bash", "kind": "execute", "rawInput": {"command": allowed}}
        assert rules.evaluate(call, agent="claude", mode="all", cwd=str(workspace), rules=rule_set).auto, allowed

    write_checks = {
        "toolCallId": "t",
        "toolName": "Write",
        "kind": "edit",
        "rawInput": {"file_path": str(data_dir / checks.CHECKS_FILE_NAME)},
    }
    assert rules.evaluate(write_checks, agent="claude", mode="all", cwd=str(workspace), rules=rule_set).rule == (
        rules.NEVER_BRIDGE_FILES
    )


# ------------------------------------------------------------ RPC isolation


def test_no_rpc_method_can_set_a_check_command(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    runs: list[str] = []

    def fake_runner(check, *, cancel_event=None):
        runs.append(check.command)
        return checks.CheckOutcome(schema.VERIFICATION_PASSED, check.command, 0, 5, "ok")

    bridge, store, _manager, data_dir = _make_bridge(tmp_path, [proj], fake_runner)
    registered = list(ClientConnection(bridge, None)._handlers)
    extra = ["checks/set", "check/set", "check/remove", "verification/set", "verification/configure"]
    injected = {
        "command": "echo INJECTED",
        "root": str(proj),
        "cwd": str(proj),
        "timeoutSeconds": 60,
    }

    app = create_app(bridge)
    try:
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            peer = Peer(ws)
            peer.initialize()
            for req_id, method in enumerate([*registered, *extra], 1):
                peer.rpc(req_id, method, **injected)
                assert peer.response(req_id)["id"] == req_id
            assert not (data_dir / checks.CHECKS_FILE_NAME).exists()

            check_admin.set_check(data_dir, str(proj), "defined-cmd", allowed_roots=(str(proj),), by="cli")
            before = (data_dir / checks.CHECKS_FILE_NAME).read_bytes()
            for req_id, method in enumerate([*registered, *extra], 1000):
                peer.rpc(req_id, method, **injected)
                assert peer.response(req_id)["id"] == req_id
            assert (data_dir / checks.CHECKS_FILE_NAME).read_bytes() == before

            # Passing command to verification/run is ignored; only defined-cmd runs.
            peer.rpc(2000, "session/new", cwd=str(proj))
            sid = peer.response(2000)["result"]["sessionId"]
            idle = [u for m in peer.updates if (u := m["params"]["update"])["sessionUpdate"] == schema.SESSION_STATE]
            assert idle[-1]["verification"] == {"defined": True}  # phones must not call this "no test"
            peer.rpc(2001, schema.M_VERIFICATION_RUN, sessionId=sid, command="echo INJECTED")
            result = peer.response(2001)["result"]
            assert result["state"] == schema.VERIFICATION_PASSED
            assert result["command"] == "defined-cmd"
            assert runs == ["defined-cmd"]
    finally:
        store.close()

    # Static check: no server*.py imports checks or check_admin; sessions.py never mutates checks.json.
    bridge_pkg = Path(server_mod.__file__).parent
    for path in sorted(bridge_pkg.glob("server*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[-1] in (
                "checks",
                "check_admin",
            ):
                pytest.fail(f"{path.name} imports {node.module}")
    sessions_path = bridge_pkg / "sessions.py"
    sessions_tree = ast.parse(sessions_path.read_text(encoding="utf-8"), filename=str(sessions_path))
    for node in ast.walk(sessions_tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "checks":
            assert node.attr not in ("save", "set_check", "remove_check")


# ------------------------------------------------------------ integration


def test_verification_lifecycle_replay_and_agent_isolation(tmp_path, caplog):
    parent = tmp_path / "proj"
    child = parent / "app"
    other = tmp_path / "unchecked"
    for folder in (parent, child, other):
        folder.mkdir(parents=True)

    runs: list[str] = []

    def fake_runner(check, *, cancel_event=None):
        runs.append(check.command)
        return checks.CheckOutcome(schema.VERIFICATION_FAILED, check.command, 3, 12, "secret_output_line")

    bridge, store, manager, data_dir = _make_bridge(tmp_path, [parent, other], fake_runner)
    check_admin.set_check(data_dir, str(parent), "parent-check", allowed_roots=(str(parent),), by="cli")
    check_admin.set_check(data_dir, str(child), "child-check", allowed_roots=(str(parent),), by="cli")

    app = create_app(bridge)
    try:
        with caplog.at_level("DEBUG"), TestClient(app) as client:
            with client.websocket_connect("/ws") as ws:
                peer = Peer(ws)
                peer.initialize()

                peer.rpc(1, "session/new", cwd=str(child))
                sid = peer.response(1)["result"]["sessionId"]
                peer.rpc(2, "session/new", cwd=str(other))
                other_sid = peer.response(2)["result"]["sessionId"]

                peer.rpc(3, "session/list")
                by_id = {row["sessionId"]: row for row in peer.response(3)["result"]["sessions"]}
                assert by_id[sid]["verification"] == {"defined": True}
                assert by_id[other_sid]["verification"] == {"defined": False}

                # Read-only and non-completed turns do not trigger verification.
                for req_id, text in ((4, "read"), (5, "plain"), (6, "edit cancel_turn"), (7, "edit error_turn")):
                    peer.rpc(req_id, "session/prompt", sessionId=sid, prompt=[{"type": "text", "text": text}])
                    peer.response(req_id)
                assert runs == []

                # Unchecked root cannot run verification/run.
                peer.rpc(8, schema.M_VERIFICATION_RUN, sessionId=other_sid)
                assert peer.response(8)["error"]["code"] == schema.INVALID_PARAMS

                # Completed mutating turn triggers longest-match root check; agent status stays completed.
                checkpoint = peer.updates[-1]["params"]["seq"]
                peer.rpc(9, "session/prompt", sessionId=sid, prompt=[{"type": "text", "text": "edit file"}])
                assert peer.response(9)["result"]["status"] == schema.STATUS_COMPLETED
                running = peer.recv_until(is_verification(schema.VERIFICATION_RUNNING, sid))
                failed = peer.recv_until(is_verification(schema.VERIFICATION_FAILED, sid))
                assert running["params"]["update"]["command"] == "child-check"
                assert failed["params"]["update"] == {
                    "sessionUpdate": schema.VERIFICATION,
                    "state": schema.VERIFICATION_FAILED,
                    "command": "child-check",
                    "exitCode": 3,
                    "durationMs": 12,
                    "tail": "secret_output_line",
                }
                assert runs == ["child-check"]
                # Result never fed back to agent and output never logged.
                assert len(manager._sessions[sid].prompts) == 5
                assert "secret_output_line" not in caplog.text

            # Reconnect replays verification events in order and history contains them too.
            with client.websocket_connect("/ws") as ws2:
                peer2 = Peer(ws2)
                peer2.initialize(lastSeq=checkpoint)
                r1 = peer2.recv_until(is_verification(schema.VERIFICATION_RUNNING, sid))
                r2 = peer2.recv_until(is_verification(schema.VERIFICATION_FAILED, sid))
                assert r1["params"]["seq"] < r2["params"]["seq"]
                peer2.rpc(10, "session/history", sessionId=sid)
                events = peer2.response(10)["result"]["events"]
                states = [e["update"]["state"] for e in events if e["update"]["sessionUpdate"] == schema.VERIFICATION]
                assert states == [schema.VERIFICATION_RUNNING, schema.VERIFICATION_FAILED]
    finally:
        store.close()


def test_new_prompt_cancels_running_check_and_same_root_waits(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()

    entered_first = threading.Event()
    release_first = threading.Event()
    calls: list[str] = []

    def fake_runner(check, *, cancel_event=None):
        index = len(calls) + 1
        calls.append(f"start-{index}")
        if index == 1:
            entered_first.set()
            while not release_first.is_set():
                if cancel_event is not None and cancel_event.is_set():
                    calls.append("cancelled-1")
                    return checks.CheckOutcome(schema.VERIFICATION_CANCELLED, check.command, None, 1, "")
                time.sleep(0.01)
            calls.append("done-1")
        return checks.CheckOutcome(schema.VERIFICATION_PASSED, check.command, 0, 1, "ok")

    bridge, store, _manager, data_dir = _make_bridge(tmp_path, [proj], fake_runner)
    check_admin.set_check(data_dir, str(proj), "pytest", allowed_roots=(str(proj),), by="cli")

    app = create_app(bridge)
    try:
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            peer = Peer(ws)
            peer.initialize()
            peer.rpc(1, "session/new", cwd=str(proj))
            sid1 = peer.response(1)["result"]["sessionId"]
            peer.rpc(2, "session/new", cwd=str(proj))
            sid2 = peer.response(2)["result"]["sessionId"]

            # Start check on session 1 (blocks until released or cancelled).
            peer.rpc(3, "session/prompt", sessionId=sid1, prompt=[{"type": "text", "text": "exec 1"}])
            peer.response(3)
            peer.recv_until(is_verification(schema.VERIFICATION_RUNNING, sid1))
            assert entered_first.wait(timeout=5.0)

            # Session 2 on the same root must wait behind session 1.
            peer.rpc(4, "session/prompt", sessionId=sid2, prompt=[{"type": "text", "text": "edit 2"}])
            peer.response(4)
            time.sleep(0.1)
            assert calls == ["start-1"]

            # A new prompt on session 2 cancels its queued check before it ever starts.
            peer.rpc(5, "session/prompt", sessionId=sid2, prompt=[{"type": "text", "text": "read 2"}])
            peer.response(5)

            # A new prompt on session 1 cancels the running check immediately.
            peer.rpc(6, "session/prompt", sessionId=sid1, prompt=[{"type": "text", "text": "read 1"}])
            peer.response(6)
            peer.recv_until(is_verification(schema.VERIFICATION_CANCELLED, sid1))
            assert calls == ["start-1", "cancelled-1"]
    finally:
        release_first.set()
        store.close()
