"""Tests for PC-only switches, atomic persistence, CLI confirmation, and RPC isolation."""

from __future__ import annotations

import ast
import io
import os
import sys
from pathlib import Path

import pytest
import qrcode
from starlette.testclient import TestClient

from kumanda_bridge import __main__ as cli
from kumanda_bridge import rules, schema, switches
from kumanda_bridge import server as server_mod
from kumanda_bridge.agents import AVAILABLE, AgentRegistry, AgentStatus
from kumanda_bridge.catalog import ModelCatalog
from kumanda_bridge.config import BRIDGE_DIR, Config
from kumanda_bridge.hub import Hub
from kumanda_bridge.security import load_or_create_token, read_token
from kumanda_bridge.server import Bridge, ClientConnection, create_app
from kumanda_bridge.sessions import SessionManager
from kumanda_bridge.store import Store
from kumanda_bridge.switches import (
    SWITCHES_FILE_NAME,
    TERMINAL_KEY_FILE_NAME,
    Switches,
    load_or_create_terminal_key,
    read_terminal_key,
    terminal_qr_payload,
)

TOKEN = "test-token-0123456789-abcdefghijklmnopqrstuv"


class FakeTty(io.StringIO):
    """In-memory stdin that reports itself as an interactive console."""

    def __init__(self, text: str = "", *, tty: bool = True):
        super().__init__(text)
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


@pytest.fixture
def bridge_config(tmp_path):
    cfg = tmp_path / "config.toml"
    data = tmp_path / "data"
    cfg.write_text(f"[storage]\ndata_dir = '{data}'\n", encoding="utf-8")
    return cfg, data


# ------------------------------------------------------------ switches.py


def test_default_missing_and_broken_file_mean_off(tmp_path):
    # Missing directory and missing file -> both off.
    assert switches.load(tmp_path / "missing") == Switches(files_write=False, terminal=False)
    assert switches.load(tmp_path) == Switches(files_write=False, terminal=False)

    path = tmp_path / SWITCHES_FILE_NAME
    bad_payloads: list[bytes] = [
        b"",
        b"{not json",
        b"[]",
        b"null",
        b"true",
        b'"on"',
        b'{"files_write": "true", "terminal": false}',
        b'{"files_write": 1, "terminal": 1}',
        b'{"files_write": true, "terminal": "yes"}',  # one bad field -> BOTH off
        b'{"files_write": true, "terminal": null}',
        b'{"files_write": true, "extra": true}',      # unexpected key -> BOTH off
        b"\xff\xfe\x00\x00",                          # invalid UTF-8
        b" " * 5000 + b'{"files_write": true}',       # oversized
    ]
    for raw in bad_payloads:
        path.write_bytes(raw)
        assert switches.load(tmp_path) == Switches(files_write=False, terminal=False), raw[:40]

    # A directory where switches.json is expected -> OSError -> both off.
    path.unlink()
    path.mkdir()
    assert switches.load(tmp_path) == Switches(files_write=False, terminal=False)


def test_save_and_load_round_trip_and_atomic_write(tmp_path, monkeypatch):
    data = tmp_path / "data"
    for state in (
        Switches(files_write=True, terminal=False),
        Switches(files_write=False, terminal=True),
        Switches(files_write=True, terminal=True),
        Switches(files_write=False, terminal=False),
    ):
        switches.save(data, state)
        assert switches.load(data) == state
        assert not list(data.glob("*.tmp"))

    # A failure during os.replace leaves the previous file intact and cleans up the temp file.
    switches.save(data, Switches(files_write=True, terminal=False))
    before = (data / SWITCHES_FILE_NAME).read_bytes()

    def fail_replace(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail_replace)
    with pytest.raises(OSError, match="disk full"):
        switches.save(data, Switches(files_write=False, terminal=True))
    assert (data / SWITCHES_FILE_NAME).read_bytes() == before
    assert not list(data.glob("*.tmp"))

    with pytest.raises(TypeError):
        switches.save(data, Switches(files_write="yes", terminal=False))  # type: ignore[arg-type]


# ------------------------------------------------------------ RPC isolation


def test_no_rpc_method_can_change_a_switch(tmp_path, monkeypatch):
    """Every registered RPC method plus switch-like names cannot touch switches.json,
    and no server module imports or calls switches.save."""
    monkeypatch.setattr(server_mod, "FAILED_AUTH_DELAY_SECONDS", 0)
    projects = tmp_path / "projects"
    projects.mkdir()
    data_dir = tmp_path / ".data"
    config = Config(allowed_roots=(str(projects),), data_dir=data_dir, permission_timeout_seconds=5)
    store = Store(tmp_path / "kumanda.db")
    hub = Hub()
    registry = AgentRegistry(
        config,
        lambda c: [AgentStatus("claude", "Claude Code", AVAILABLE, "Hazır", ("claude.exe",))],
    )
    manager = SessionManager(config=config, store=store, hub=hub, cli_path=None, registry=registry)
    bridge = Bridge(
        config=config,
        token=TOKEN,
        store=store,
        hub=hub,
        manager=manager,
        catalog=ModelCatalog(loaders={}),
    )

    registered = list(ClientConnection(bridge, None)._handlers)
    assert registered
    # The loop below therefore covers the file and terminal methods too.
    new_methods = {getattr(schema, name) for name in dir(schema) if name.startswith(("M_FILES_", "M_TERMINAL_"))}
    assert len(new_methods) == 22 and new_methods <= set(registered)
    extra_methods = [
        "switches/set",
        "switch/set",
        "features/set",
        "config/set",
        "terminal/enable",
        "files/enable_write",
    ]
    switch_params = {
        "files_write": True,
        "filesWrite": True,
        "terminal": True,
        "enabled": True,
        "write": True,
        "switch": "terminal",
        "state": "on",
    }

    def recv_response(ws, req_id):
        for _ in range(50):
            message = ws.receive_json()
            if message.get("id") == req_id and "method" not in message:
                return message
        raise AssertionError(f"response for {req_id} never arrived")

    app = create_app(bridge)
    try:
        with TestClient(app) as client, client.websocket_connect("/ws") as ws:
            ws.send_json({"jsonrpc": "2.0", "id": "init", "method": "initialize", "params": {"token": TOKEN}})
            assert "result" in recv_response(ws, "init")

            # 1. File absent: calling every method must not create switches.json.
            for req_id, method in enumerate([*registered, *extra_methods], 1):
                ws.send_json({"jsonrpc": "2.0", "id": req_id, "method": method, "params": switch_params})
                assert recv_response(ws, req_id)["id"] == req_id
            assert not (data_dir / SWITCHES_FILE_NAME).exists()
            assert not (data_dir / "terminal.key").exists()
            assert switches.load(data_dir) == Switches(False, False)

            # 2. File present and off: calling every method must leave its bytes identical.
            switches.save(data_dir, Switches(files_write=False, terminal=False))
            before = (data_dir / SWITCHES_FILE_NAME).read_bytes()
            for req_id, method in enumerate([*registered, *extra_methods], 1000):
                ws.send_json({"jsonrpc": "2.0", "id": req_id, "method": method, "params": switch_params})
                assert recv_response(ws, req_id)["id"] == req_id
            assert (data_dir / SWITCHES_FILE_NAME).read_bytes() == before
            assert switches.load(data_dir) == Switches(False, False)
    finally:
        store.close()

    # Static check: no server*.py module imports switches.save or references switches.save.
    bridge_pkg = Path(server_mod.__file__).parent
    server_files = sorted(bridge_pkg.glob("server*.py"))
    assert server_files
    for path in server_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.endswith("switches"):
                imported = {alias.name for alias in node.names}
                assert "save" not in imported and "*" not in imported, f"{path.name} imports switches.save"
            if isinstance(node, ast.Attribute) and node.attr == "save":
                if isinstance(node.value, ast.Name) and "switch" in node.value.id.lower():
                    pytest.fail(f"{path.name} references {node.value.id}.save")


# ------------------------------------------------------------ CLI switch


def test_switch_on_needs_console_and_evet(bridge_config, monkeypatch, capsys, caplog):
    cfg, data = bridge_config

    # Default status print.
    assert cli.main(["--config", str(cfg), "switch"]) == 0
    out = capsys.readouterr().out
    assert "files-write: kapalı" in out and "terminal:    kapalı" in out

    # Non-interactive stdin -> exit code 2, nothing changed, no terminal.key created.
    monkeypatch.setattr(sys, "stdin", FakeTty("evet\n", tty=False))
    assert cli.main(["--config", str(cfg), "switch", "files-write", "on"]) == 2
    assert cli.main(["--config", str(cfg), "switch", "terminal", "on"]) == 2
    assert switches.load(data) == Switches(False, False)
    assert not (data / TERMINAL_KEY_FILE_NAME).exists()
    capsys.readouterr()

    # Interactive stdin, but wrong confirmation text or EOF -> exit code 2, nothing changed.
    for answer in ("", "yes\n", "e\n", "hayır\n", "EVET\n"):
        monkeypatch.setattr(sys, "stdin", FakeTty(answer, tty=True))
        assert cli.main(["--config", str(cfg), "switch", "files-write", "on"]) == 2
        assert switches.load(data) == Switches(False, False)
        capsys.readouterr()

    # Interactive stdin + "evet" turns files-write on.
    monkeypatch.setattr(sys, "stdin", FakeTty("evet\n", tty=True))
    assert cli.main(["--config", str(cfg), "switch", "files-write", "on"]) == 0
    out = capsys.readouterr().out
    assert "package.json" in out and "files-write: açık" in out
    assert switches.load(data) == Switches(files_write=True, terminal=False)

    # Interactive stdin + "evet" turns terminal on, creates 32-byte key, shows QR on console only.
    qr_seen: list[str] = []
    orig_add_data = qrcode.QRCode.add_data

    def spy_add_data(self, payload, *args, **kwargs):
        qr_seen.append(str(payload))
        return orig_add_data(self, payload, *args, **kwargs)

    monkeypatch.setattr(qrcode.QRCode, "add_data", spy_add_data)
    monkeypatch.setattr(sys, "stdin", FakeTty("evet\n", tty=True))
    with caplog.at_level("DEBUG"):
        assert cli.main(["--config", str(cfg), "switch", "terminal", "on"]) == 0
    captured = capsys.readouterr()
    key1 = read_terminal_key(data)
    assert key1 is not None and len(key1) == 43
    assert switches.load(data) == Switches(files_write=True, terminal=True)
    assert qr_seen == [terminal_qr_payload(key1)]
    assert "Terminal klasör sınırı tanımaz" in captured.out
    assert "kumanda-terminal:1:••••" in captured.out
    # Raw key must never appear in stdout, stderr, or logs.
    assert key1 not in captured.out + captured.err + caplog.text

    # Turning terminal on again without --new-key reuses the same key.
    monkeypatch.setattr(sys, "stdin", FakeTty("evet\n", tty=True))
    assert cli.main(["--config", str(cfg), "switch", "terminal", "on"]) == 0
    assert read_terminal_key(data) == key1
    capsys.readouterr()

    # --new-key replaces the terminal key and shows the new QR.
    qr_seen.clear()
    monkeypatch.setattr(sys, "stdin", FakeTty("evet\n", tty=True))
    assert cli.main(["--config", str(cfg), "switch", "terminal", "on", "--new-key"]) == 0
    key2 = read_terminal_key(data)
    assert key2 is not None and key2 != key1
    assert qr_seen == [terminal_qr_payload(key2)]
    captured = capsys.readouterr()
    assert key2 not in captured.out + captured.err

    # With --log-file, QR is never printed or logged.
    qr_seen.clear()
    monkeypatch.setattr(sys, "stdin", FakeTty("evet\n", tty=True))
    with caplog.at_level("DEBUG"):
        assert cli.main(["--config", str(cfg), "--log-file", str(data / "bridge.log"), "switch", "terminal", "on"]) == 0
    captured = capsys.readouterr()
    assert qr_seen == []
    assert key2 not in captured.out + captured.err + caplog.text

    # `off` never asks and works even when stdin is not a tty.
    monkeypatch.setattr(sys, "stdin", FakeTty("", tty=False))
    assert cli.main(["--config", str(cfg), "switch", "terminal", "off"]) == 0
    assert switches.load(data) == Switches(files_write=True, terminal=False)
    assert cli.main(["--config", str(cfg), "switch", "files-write", "off"]) == 0
    assert switches.load(data) == Switches(files_write=False, terminal=False)

    # Bad switch invocations exit 2.
    assert cli.main(["--config", str(cfg), "switch", "files-write", "on", "--new-key"]) == 2
    assert cli.main(["--config", str(cfg), "switch", "terminal", "off", "--new-key"]) == 2
    assert cli.main(["--config", str(cfg), "switch", "unknown", "on"]) == 2
    assert cli.main(["--config", str(cfg), "switch", "terminal"]) == 2


def test_rotate_token_deletes_terminal_key(bridge_config, capsys):
    cfg, data = bridge_config
    old_token, _ = load_or_create_token(data)
    key, created = load_or_create_terminal_key(data)
    assert created and (data / TERMINAL_KEY_FILE_NAME).is_file()

    assert cli.main(["--config", str(cfg), "rotate-token"]) == 0
    out = capsys.readouterr()
    assert read_token(data) != old_token
    assert not (data / TERMINAL_KEY_FILE_NAME).exists()
    assert read_terminal_key(data) is None
    assert "Terminal anahtarı da silindi" in out.out
    assert key not in out.out + out.err

    # Rotating again when terminal.key is already absent still succeeds.
    assert cli.main(["--config", str(cfg), "rotate-token"]) == 0


# ------------------------------------------------------------ rules.py guard


def test_agent_cannot_auto_approve_switch_or_bridge_files(tmp_path):
    workspace = tmp_path / "kumanda-copy"
    data_dir = workspace / ".data"
    data_dir.mkdir(parents=True)
    cfg_path = workspace / "config.toml"
    cfg_path.write_text("", encoding="utf-8")
    (data_dir / SWITCHES_FILE_NAME).write_text("{}", encoding="utf-8")

    cfg = Config(allowed_roots=(str(workspace),), data_dir=data_dir, source_path=cfg_path)
    rule_set = rules.RuleSet.from_config([], [], protected_paths=rules.protected_paths_for_config(cfg))

    for command in (
        "python -m kumanda_bridge switch terminal on",
        "python -m kumanda_bridge switch files-write on",
        "python -m kumanda_bridge rotate-token",
        "kumanda.exe --bridge switch terminal on",
        "kumanda.exe --bridge --config config.toml switch files-write on",
        "kumanda.exe --bridge rotate-token",
    ):
        call = {"toolCallId": "t", "toolName": "Bash", "kind": "execute", "rawInput": {"command": command}}
        verdict = rules.evaluate(call, agent="claude", mode="all", cwd=str(workspace), rules=rule_set)
        assert verdict == rules.Verdict(False, rules.NEVER_BRIDGE_FILES), command

    for target in (
        data_dir / SWITCHES_FILE_NAME,
        cfg_path,
        BRIDGE_DIR / "kumanda_bridge" / "switches.py",
        Path(sys.prefix) / "pyvenv.cfg",
        Path(sys.base_prefix) / "python.exe",
    ):
        call = {"toolCallId": "t", "toolName": "Write", "kind": "edit", "rawInput": {"file_path": str(target)}}
        verdict = rules.evaluate(call, agent="claude", mode="all", cwd=str(workspace), rules=rule_set)
        assert verdict == rules.Verdict(False, rules.NEVER_BRIDGE_FILES), target
