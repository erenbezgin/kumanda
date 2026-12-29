"""Tests for desktop state machine, crash backoff, preferences, and doctor parsing."""

import json

import pytest

from kumanda_desktop.app import parse_doctor_output
from kumanda_desktop.state import (
    STATE_COLORS,
    BridgeEvent,
    BridgeState,
    DesktopPrefs,
    RestartBackoff,
    StateMachine,
    load_prefs,
    save_prefs,
)


def test_happy_lifecycle_transitions():
    sm = StateMachine()
    assert sm.snapshot.state == BridgeState.STOPPED
    assert sm.snapshot.can_start and not sm.snapshot.can_stop

    s = sm.transition(BridgeEvent.START_REQUESTED, now=1.0)
    assert s.state == BridgeState.STARTING and not s.can_start and not s.can_stop

    s = sm.transition(BridgeEvent.PROCESS_STARTED, now=1.2, pid=4242)
    assert s.state == BridgeState.STARTING and s.pid == 4242 and s.can_stop

    s = sm.transition(BridgeEvent.HEALTH_OK, now=2.0)
    assert s.state == BridgeState.RUNNING and s.pid == 4242 and s.can_stop and not s.can_start

    s = sm.transition(BridgeEvent.STOP_REQUESTED, now=10.0)
    assert s.stopping and not s.can_stop and not s.can_start

    s = sm.transition(BridgeEvent.STOP_COMPLETED, now=11.0, exit_code=0)
    assert s.state == BridgeState.STOPPED and s.pid is None and s.can_start and not s.can_stop


def test_port_in_use_marks_external_bridge_and_forbids_stop():
    sm = StateMachine()
    s = sm.transition(BridgeEvent.PORT_IN_USE, detail="zaten çalışıyor")
    assert s.state == BridgeState.PROBLEM
    assert s.external_bridge is True
    assert not s.can_stop
    assert s.can_start
    assert not sm.desired_running


def test_config_and_tailscale_errors_do_not_schedule_restart():
    for event in (BridgeEvent.CONFIG_ERROR, BridgeEvent.TAILSCALE_ERROR):
        sm = StateMachine()
        sm.transition(BridgeEvent.START_REQUESTED, now=0.0)
        s = sm.transition(event, now=1.0, exit_code=2 if event == BridgeEvent.CONFIG_ERROR else 3)
        assert s.state == BridgeState.PROBLEM
        assert s.next_restart_in is None
        assert not sm.desired_running


def test_crash_backoff_escalates_and_gives_up():
    sm = StateMachine(RestartBackoff(delays=(1.0, 2.0, 5.0, 10.0, 30.0), max_crashes=5, window_seconds=120.0))
    now = 100.0
    delays = []
    for _ in range(6):
        sm.transition(BridgeEvent.START_REQUESTED, now=now)
        sm.transition(BridgeEvent.PROCESS_STARTED, now=now, pid=100)
        now += 1.0
        snap = sm.transition(BridgeEvent.PROCESS_CRASHED, now=now, exit_code=1)
        delays.append(snap.next_restart_in)
    assert delays == [1.0, 2.0, 5.0, 10.0, 30.0, None]
    assert sm.snapshot.state == BridgeState.PROBLEM
    assert not sm.desired_running
    assert "durduruldu" in sm.snapshot.message


def test_stable_uptime_resets_backoff():
    backoff = RestartBackoff(delays=(1.0, 5.0), max_crashes=2, stable_seconds=60.0)
    backoff.record_start(0.0)
    assert backoff.record_crash(2.0) == 1.0
    backoff.record_start(10.0)
    backoff.record_healthy(80.0)  # 70s uptime >= 60s
    assert backoff.crash_count == 0
    assert backoff.record_crash(85.0) == 1.0


def test_crash_while_stopping_transitions_to_stopped_without_restart():
    sm = StateMachine()
    sm.transition(BridgeEvent.START_REQUESTED, now=0.0)
    sm.transition(BridgeEvent.PROCESS_STARTED, now=0.5, pid=99)
    sm.transition(BridgeEvent.STOP_REQUESTED, now=5.0)
    snap = sm.transition(BridgeEvent.PROCESS_CRASHED, now=6.0, exit_code=1)
    assert snap.state == BridgeState.STOPPED
    assert snap.next_restart_in is None


def test_state_colors_are_distinct():
    assert len(set(STATE_COLORS.values())) == len(BridgeState)


def test_prefs_defaults_and_round_trip(tmp_path):
    path = tmp_path / "desktop.json"
    assert load_prefs(path) == DesktopPrefs(tailscale_enabled=False, prevent_sleep=False)

    prefs = DesktopPrefs(tailscale_enabled=True, prevent_sleep=True)
    save_prefs(path, prefs)
    assert load_prefs(path) == prefs

    path.write_text("{not json", encoding="utf-8")
    assert load_prefs(path) == DesktopPrefs(tailscale_enabled=False, prevent_sleep=False)


def test_parse_doctor_output_accepts_json_even_on_nonzero_exit():
    payload = [
        {"id": "cfg", "status": "ok", "title": "Ayarlar", "detail": "Geçerli", "fix": ""},
        {"id": "ts", "status": "fail", "title": "Tailscale", "detail": "Kapalı", "fix": "Açın"},
    ]
    items, err = parse_doctor_output(json.dumps(payload), "", 1)
    assert err is None
    assert items == payload


def test_parse_doctor_output_masks_token_in_error():
    items, err = parse_doctor_output("", "boom https://pc.ts.net/#token=secretValue12345", 2)
    assert items is None
    assert err is not None
    assert "secretValue12345" not in err
    assert "#token=••••" in err


def test_create_icon_image_if_pillow_available():
    pytest.importorskip("PIL")
    from kumanda_desktop.tray import create_icon_image

    for st in BridgeState:
        img = create_icon_image(st, size=32)
        assert img.size == (32, 32)
        assert img.mode == "RGBA"
