"""Logon task for the bridge: XML, schtasks calls and the CLI commands."""

import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from kumanda_bridge import __main__ as cli
from kumanda_bridge import autostart
from kumanda_bridge.tailscale import CommandResult

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows-specific")
NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


@pytest.fixture
def venv(tmp_path):
    scripts = tmp_path / "venv" / "Scripts"
    scripts.mkdir(parents=True)
    (scripts / "python.exe").write_text("")
    (scripts / "pythonw.exe").write_text("")
    return scripts


class FakeSchtasks:
    def __init__(self, installed=False):
        self.installed = installed
        self.calls = []
        self.xml = None

    def __call__(self, args, timeout):
        self.calls.append(args)
        assert args[0] == "schtasks"
        if args[1] == "/Create":
            self.xml = Path(args[args.index("/XML") + 1]).read_text(encoding="utf-16")
            self.installed = True
            return CommandResult(0, "SUCCESS")
        if args[1] == "/Query":
            return CommandResult(0 if self.installed else 1, "", "" if self.installed else "ERROR: not found")
        if args[1] == "/Delete":
            self.installed = False
            return CommandResult(0, "SUCCESS")
        raise AssertionError(args)


def test_pythonw_next_to_python_is_used(venv):
    assert autostart.windowless_python(str(venv / "python.exe")) == str(venv / "pythonw.exe")
    (venv / "pythonw.exe").unlink()
    with pytest.raises(autostart.AutostartError, match="pythonw.exe yok"):
        autostart.windowless_python(str(venv / "python.exe"))


def test_install_writes_a_logon_task_without_a_window(venv, tmp_path):
    fake = FakeSchtasks()
    command = autostart.install(["--tailscale", "--config", r"C:\Program Files\x & y\config.toml"],
                                workdir=r"C:\kumanda\bridge", python=str(venv / "python.exe"),
                                user=r"PC\Eren", run=fake)
    assert fake.calls[0][:5] == ["schtasks", "/Create", "/TN", "kumanda-bridge", "/XML"]
    assert fake.calls[0][-1] == "/F"
    assert not Path(fake.calls[0][5]).exists()  # temp XML cleaned up
    task = ET.fromstring(fake.xml.split("?>", 1)[1])
    trigger = task.find("t:Triggers/t:LogonTrigger", NS)
    assert trigger.find("t:UserId", NS).text == r"PC\Eren"
    assert task.find("t:Principals/t:Principal/t:RunLevel", NS).text == "LeastPrivilege"
    assert task.find("t:Principals/t:Principal/t:LogonType", NS).text == "InteractiveToken"
    assert task.find("t:Settings/t:ExecutionTimeLimit", NS).text == "PT0S"
    assert task.find("t:Settings/t:DisallowStartIfOnBatteries", NS).text == "false"
    exec_ = task.find("t:Actions/t:Exec", NS)
    assert exec_.find("t:Command", NS).text == str(venv / "pythonw.exe")
    assert exec_.find("t:Arguments", NS).text == \
        r'-m kumanda_bridge --tailscale --config "C:\Program Files\x & y\config.toml"'
    assert exec_.find("t:WorkingDirectory", NS).text == r"C:\kumanda\bridge"
    assert command.startswith(str(venv / "pythonw.exe"))


def test_uninstall_only_deletes_an_existing_task():
    fake = FakeSchtasks(installed=False)
    assert autostart.uninstall(run=fake) is False
    assert [c[1] for c in fake.calls] == ["/Query"]
    fake = FakeSchtasks(installed=True)
    assert autostart.uninstall(run=fake) is True
    assert fake.calls[-1] == ["schtasks", "/Delete", "/TN", "kumanda-bridge", "/F"]


def test_schtasks_failure_is_explained(venv):
    def denied(args, timeout):
        return CommandResult(1, "", "ERROR: Access is denied.")

    with pytest.raises(autostart.AutostartError, match="yönetici"):
        autostart.install([], workdir=".", python=str(venv / "python.exe"), run=denied)


def test_cli_install_passes_the_bridge_options(monkeypatch, tmp_path, capsys):
    config = tmp_path / "config.toml"
    config.write_text(f"[storage]\ndata_dir = '{tmp_path / 'data'}'\n", encoding="utf-8")
    seen = {}

    def install(args, *, workdir):
        seen["args"], seen["workdir"] = args, workdir
        return "pythonw.exe -m kumanda_bridge"

    monkeypatch.setattr(autostart, "install", install)
    monkeypatch.setattr(cli.os, "name", "nt")
    code = cli.main(["--config", str(config), "--tailscale", "--port", "9000", "install-autostart"])
    assert code == 0
    assert seen["args"] == ["--config", str(config.resolve()), "--port", "9000", "--tailscale",
                            "--log-level", "info", "--log-file", str((tmp_path / "data" / "bridge.log").resolve())]
    assert "uyku" in capsys.readouterr().out


def test_cli_install_refuses_a_broken_config(monkeypatch, tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("[tailscale]\nhttps_port = 1\n", encoding="utf-8")
    monkeypatch.setattr(autostart, "install", lambda *a, **k: pytest.fail("must not install"))
    monkeypatch.setattr(cli.os, "name", "nt")
    assert cli.main(["--config", str(config), "install-autostart"]) == 2


def test_busy_port_has_a_clear_message():
    with cli.bind("127.0.0.1", 0) as first:
        port = first.getsockname()[1]
        with pytest.raises(OSError, match="zaten çalışıyor olabilir"):
            cli.bind("127.0.0.1", port)


@windows_only
def test_real_task_scheduler_round_trip():
    """Registers and removes a throwaway task, to be sure schtasks accepts the XML."""
    name = "kumanda-bridge-test-autostart"
    python = sys.executable
    try:
        autostart.install(["--version"], workdir=str(Path.cwd()), python=python, task_name=name)
        assert autostart.is_installed(name)
        query = subprocess.run(["schtasks", "/Query", "/TN", name, "/XML"], capture_output=True, text=True,
                               errors="replace", check=True)
        assert "pythonw.exe" in query.stdout and "LogonTrigger" in query.stdout
    finally:
        removed = autostart.uninstall(name)
    assert removed and not autostart.is_installed(name)
