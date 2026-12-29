"""Tests for BridgeRunner supervision and Windows OS helper fakes."""

import time
from pathlib import Path

from kumanda_bridge.config import Config
from kumanda_desktop.runner import BridgeRunner, health_host, read_log_error_summary
from kumanda_desktop.state import BridgeState, DesktopPrefs, StateSnapshot
from kumanda_desktop.win32 import (
    ES_CONTINUOUS,
    ES_SYSTEM_REQUIRED,
    DesktopAutostart,
    SleepInhibitor,
)


class FakeProc:
    def __init__(self, pid=1234, exit_on_break=True, hang=False):
        self.pid = pid
        self.exit_on_break = exit_on_break
        self.hang = hang
        self._code = None
        self.terminated = False

    def poll(self):
        return self._code

    def finish(self, code):
        self._code = code

    def terminate(self):
        self.terminated = True
        self._code = 1

    def wait(self, timeout=None):
        return self._code


class FakeTree:
    def __init__(self, pid):
        self.pid = pid
        self.killed = False

    def kill(self):
        self.killed = True


class FakeStopEvent:
    def __init__(self):
        self.name = "Local\\fake-stop-event"
        self.signaled = False
        self.closed = False

    def signal(self):
        self.signaled = True
        return True

    def close(self):
        self.closed = True


class FakeRegistry:
    def __init__(self):
        self.values = {}

    def get(self, name):
        return self.values.get(name)

    def set(self, name, value):
        self.values[name] = value

    def delete(self, name):
        return self.values.pop(name, None) is not None


def _wait_for(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def _make_config(tmp_path: Path) -> Config:
    return Config(host="127.0.0.1", port=8765, data_dir=tmp_path / "data", source_path=tmp_path / "config.toml")


def test_runner_refuses_second_bridge_when_healthz_is_up(tmp_path):
    events: list[StateSnapshot] = []
    spawned = []
    breaks = []

    runner = BridgeRunner(
        config_loader=lambda: _make_config(tmp_path),
        prefs_provider=lambda: DesktopPrefs(),
        on_state=events.append,
        popen=lambda *a, **k: spawned.append(a),
        health_probe=lambda h, p: True,
        port_checker=lambda h, p: False,
        ctrl_break_sender=lambda pid: breaks.append(pid) or True,
    )
    runner.request_start()
    assert _wait_for(lambda: runner.snapshot.external_bridge)
    assert runner.snapshot.state == BridgeState.PROBLEM
    assert not spawned
    runner.request_stop()
    runner.shutdown()
    assert not breaks


def test_runner_refuses_start_when_tailscale_local_port_busy(tmp_path):
    spawned = []
    runner = BridgeRunner(
        config_loader=lambda: _make_config(tmp_path),
        prefs_provider=lambda: DesktopPrefs(tailscale_enabled=True),
        on_state=lambda s: None,
        popen=lambda *a, **k: spawned.append(a),
        health_probe=lambda h, p: False,
        port_checker=lambda h, p: p == 8766,
    )
    runner.request_start()
    assert _wait_for(lambda: runner.snapshot.state == BridgeState.PROBLEM)
    assert "8766" in runner.snapshot.message
    assert not spawned
    runner.shutdown()


def test_runner_graceful_stop_sends_ctrl_break_before_kill(tmp_path):
    proc = FakeProc(pid=555)
    trees: list[FakeTree] = []
    stop_events: list[FakeStopEvent] = []
    breaks: list[int] = []
    seen_cmd: list[list[str]] = []
    healthy = {"value": False}

    def fake_popen(cmd, **kwargs):
        seen_cmd.append(cmd)
        return proc

    def fake_tree(pid):
        t = FakeTree(pid)
        trees.append(t)
        return t

    def fake_event():
        e = FakeStopEvent()
        stop_events.append(e)
        return e

    def fake_break(pid):
        breaks.append(pid)
        proc.finish(0)
        return True

    runner = BridgeRunner(
        config_loader=lambda: _make_config(tmp_path),
        prefs_provider=lambda: DesktopPrefs(),
        on_state=lambda s: None,
        popen=fake_popen,
        process_tree_factory=fake_tree,
        health_probe=lambda h, p: healthy["value"],
        port_checker=lambda h, p: False,
        ctrl_break_sender=fake_break,
        stop_event_factory=fake_event,
        startup_poll_interval=0.02,
        health_interval=0.05,
        graceful_timeout=1.0,
    )
    runner.request_start()
    assert _wait_for(lambda: runner.snapshot.pid == 555)
    assert "--show-url" not in seen_cmd[0]

    healthy["value"] = True
    assert _wait_for(lambda: runner.snapshot.state == BridgeState.RUNNING)

    runner.request_stop()
    assert _wait_for(lambda: runner.snapshot.state == BridgeState.STOPPED)
    assert breaks == [555]
    assert stop_events[0].signaled and stop_events[0].closed
    assert trees[0].pid == 555
    runner.shutdown()


def test_runner_force_kills_tree_after_graceful_timeout(tmp_path):
    proc = FakeProc(pid=777, hang=True)
    trees: list[FakeTree] = []
    breaks: list[int] = []

    runner = BridgeRunner(
        config_loader=lambda: _make_config(tmp_path),
        prefs_provider=lambda: DesktopPrefs(),
        on_state=lambda s: None,
        popen=lambda *a, **k: proc,
        process_tree_factory=lambda pid: (t := FakeTree(pid), trees.append(t))[0],
        health_probe=lambda h, p: False,
        port_checker=lambda h, p: False,
        ctrl_break_sender=lambda pid: breaks.append(pid) or True,
        stop_event_factory=lambda: FakeStopEvent(),
        startup_poll_interval=0.02,
        graceful_timeout=0.05,
    )
    runner.request_start()
    assert _wait_for(lambda: runner.snapshot.pid == 777)
    runner.request_stop()
    assert _wait_for(lambda: runner.snapshot.state == BridgeState.STOPPED)
    assert breaks == [777]
    assert trees[0].killed is True
    runner.shutdown()


def test_runner_handles_exit_code_2_and_3(tmp_path):
    proc = FakeProc(pid=888)
    data = tmp_path / "data"
    data.mkdir()
    (data / "bridge.log").write_text("12:00:00 ERROR   kumanda_bridge: Tailscale kapali\n", encoding="utf-8")

    runner = BridgeRunner(
        config_loader=lambda: _make_config(tmp_path),
        prefs_provider=lambda: DesktopPrefs(),
        on_state=lambda s: None,
        popen=lambda *a, **k: proc,
        process_tree_factory=FakeTree,
        health_probe=lambda h, p: False,
        port_checker=lambda h, p: False,
        stop_event_factory=lambda: FakeStopEvent(),
        startup_poll_interval=0.02,
    )
    runner.request_start()
    assert _wait_for(lambda: runner.snapshot.pid == 888)
    proc.finish(3)
    assert _wait_for(lambda: runner.snapshot.state == BridgeState.PROBLEM)
    assert runner.snapshot.exit_code == 3
    assert runner.snapshot.next_restart_in is None
    runner.shutdown()


def test_read_log_error_summary_masks_tokens_and_uses_offset(tmp_path):
    log = tmp_path / "bridge.log"
    log.write_text("old ERROR should skip\n", encoding="utf-8")
    offset = log.stat().st_size
    with log.open("a", encoding="utf-8") as f:
        f.write("12:00:01 ERROR   app: failed https://pc.ts.net/#token=verySecret123456\n")
    summary = read_log_error_summary(log, offset)
    assert "old ERROR" not in summary
    assert "verySecret123456" not in summary
    assert "#token=••••" in summary


def test_health_host_translates_wildcards_and_ipv6():
    assert health_host("127.0.0.1") == "127.0.0.1"
    assert health_host("0.0.0.0") == "127.0.0.1"
    assert health_host("::") == "::1"
    assert health_host("::1") == "[::1]"


def test_sleep_inhibitor_uses_only_execution_state_flags():
    calls = []
    inhibitor = SleepInhibitor(setter=lambda flags: calls.append(flags) or 1)
    assert not inhibitor.enabled
    assert inhibitor.set_enabled(True)
    assert inhibitor.enabled
    inhibitor.close()
    assert not inhibitor.enabled
    assert calls == [ES_CONTINUOUS | ES_SYSTEM_REQUIRED, ES_CONTINUOUS]


def test_desktop_autostart_and_legacy_task_fakes():
    reg = FakeRegistry()
    legacy = {"installed": True}
    auto = DesktopAutostart(
        reg,
        is_legacy_installed=lambda: legacy["installed"],
        uninstall_legacy=lambda: legacy.update(installed=False) or True,
    )
    assert not auto.is_enabled()
    auto.enable(r'"C:\Apps\kumanda\kumanda.exe"')
    assert auto.is_enabled()
    assert auto.get_command() == r'"C:\Apps\kumanda\kumanda.exe"'
    assert auto.legacy_task_exists()
    assert auto.remove_legacy_task()
    assert not auto.legacy_task_exists()
    assert auto.disable()
    assert not auto.is_enabled()
