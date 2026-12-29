"""Desktop app state machine, crash backoff, and persisted preferences."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


class BridgeState(str, Enum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    PROBLEM = "problem"


STATE_LABELS: dict[BridgeState, str] = {
    BridgeState.STOPPED: "Durduruldu",
    BridgeState.STARTING: "Başlatılıyor",
    BridgeState.RUNNING: "Çalışıyor",
    BridgeState.PROBLEM: "Sorun var",
}

STATE_COLORS: dict[BridgeState, str] = {
    BridgeState.RUNNING: "#22c55e",   # green
    BridgeState.STARTING: "#f59e0b",  # amber
    BridgeState.PROBLEM: "#ef4444",   # red
    BridgeState.STOPPED: "#6b7280",   # gray
}


class BridgeEvent(str, Enum):
    START_REQUESTED = "start_requested"
    PORT_IN_USE = "port_in_use"
    PROCESS_STARTED = "process_started"
    HEALTH_OK = "health_ok"
    PROCESS_CRASHED = "process_crashed"
    CONFIG_ERROR = "config_error"
    TAILSCALE_ERROR = "tailscale_error"
    STOP_REQUESTED = "stop_requested"
    STOP_COMPLETED = "stop_completed"
    RESTART_SCHEDULED = "restart_scheduled"


@dataclass(frozen=True)
class StateSnapshot:
    state: BridgeState = BridgeState.STOPPED
    message: str = "Köprü durduruldu."
    external_bridge: bool = False
    pid: int | None = None
    exit_code: int | None = None
    restart_attempt: int = 0
    next_restart_in: float | None = None
    stopping: bool = False

    @property
    def label(self) -> str:
        return STATE_LABELS[self.state]

    @property
    def color(self) -> str:
        return STATE_COLORS[self.state]

    @property
    def can_start(self) -> bool:
        return self.state in (BridgeState.STOPPED, BridgeState.PROBLEM) and not self.stopping

    @property
    def can_stop(self) -> bool:
        """Never allow stopping an external bridge that we did not start."""
        return self.pid is not None and not self.external_bridge and not self.stopping


@dataclass
class RestartBackoff:
    """Bounded exponential-style backoff that resets after stable uptime."""

    delays: tuple[float, ...] = (1.0, 2.0, 5.0, 10.0, 30.0)
    max_crashes: int = 5
    window_seconds: float = 120.0
    stable_seconds: float = 60.0
    _crash_times: list[float] = field(default_factory=list)
    _started_at: float | None = None

    def record_start(self, now: float) -> None:
        self._started_at = now

    def record_healthy(self, now: float) -> None:
        if self._started_at is not None and (now - self._started_at) >= self.stable_seconds:
            self._crash_times.clear()

    def record_crash(self, now: float) -> float | None:
        """Return restart delay in seconds, or None if the crash limit was hit."""
        if self._started_at is not None and (now - self._started_at) >= self.stable_seconds:
            self._crash_times.clear()
        self._started_at = None
        cutoff = now - self.window_seconds
        self._crash_times = [t for t in self._crash_times if t >= cutoff]
        self._crash_times.append(now)
        count = len(self._crash_times)
        if count > self.max_crashes:
            return None
        idx = min(count - 1, len(self.delays) - 1)
        return self.delays[idx]

    @property
    def crash_count(self) -> int:
        return len(self._crash_times)

    def reset(self) -> None:
        self._crash_times.clear()
        self._started_at = None


class StateMachine:
    """Pure state machine governing the desktop app's view of the bridge."""

    def __init__(self, backoff: RestartBackoff | None = None):
        self.backoff = backoff or RestartBackoff()
        self.desired_running = False
        self.snapshot = StateSnapshot()

    def transition(
        self,
        event: BridgeEvent,
        *,
        now: float = 0.0,
        detail: str = "",
        exit_code: int | None = None,
        pid: int | None = None,
    ) -> StateSnapshot:
        cur = self.snapshot

        if event == BridgeEvent.START_REQUESTED:
            self.desired_running = True
            self.snapshot = StateSnapshot(
                state=BridgeState.STARTING,
                message=detail or "Köprü başlatılıyor...",
                external_bridge=False,
                restart_attempt=cur.restart_attempt,
            )
            return self.snapshot

        if event == BridgeEvent.PORT_IN_USE:
            self.desired_running = False
            self.backoff.reset()
            self.snapshot = StateSnapshot(
                state=BridgeState.PROBLEM,
                message=detail
                or (
                    "Köprü zaten çalışıyor (eski oturum açılış görevi veya başka bir pencere "
                    "olabilir). İkinci bir köprü başlatılmadı; mevcut süreç kapatılmayacak."
                ),
                external_bridge=True,
                exit_code=exit_code,
            )
            return self.snapshot

        if event == BridgeEvent.PROCESS_STARTED:
            self.backoff.record_start(now)
            self.snapshot = StateSnapshot(
                state=BridgeState.STARTING,
                message=detail or "Köprü başlatılıyor, sağlık kontrolü bekleniyor...",
                pid=pid,
                restart_attempt=cur.restart_attempt,
            )
            return self.snapshot

        if event == BridgeEvent.HEALTH_OK:
            self.backoff.record_healthy(now)
            attempt = 0 if self.backoff.crash_count == 0 else cur.restart_attempt
            self.snapshot = StateSnapshot(
                state=BridgeState.RUNNING,
                message=detail or "Köprü çalışıyor.",
                pid=cur.pid if pid is None else pid,
                restart_attempt=attempt,
            )
            return self.snapshot

        if event == BridgeEvent.STOP_REQUESTED:
            self.desired_running = False
            self.snapshot = StateSnapshot(
                state=cur.state,
                message=detail or "Köprü durduruluyor...",
                pid=cur.pid,
                external_bridge=cur.external_bridge,
                stopping=cur.pid is not None and not cur.external_bridge,
            )
            return self.snapshot

        if event == BridgeEvent.STOP_COMPLETED:
            self.desired_running = False
            self.backoff.reset()
            self.snapshot = StateSnapshot(
                state=BridgeState.STOPPED,
                message=detail or "Köprü durduruldu.",
                exit_code=exit_code,
            )
            return self.snapshot

        if event in (BridgeEvent.CONFIG_ERROR, BridgeEvent.TAILSCALE_ERROR):
            self.desired_running = False
            self.backoff.reset()
            fallback = (
                "Ayar hatası nedeniyle köprü başlatılamadı."
                if event == BridgeEvent.CONFIG_ERROR
                else "Tailscale kullanılamadığı için köprü başlatılamadı."
            )
            self.snapshot = StateSnapshot(
                state=BridgeState.PROBLEM,
                message=detail or fallback,
                exit_code=exit_code,
            )
            return self.snapshot

        if event == BridgeEvent.PROCESS_CRASHED:
            if cur.stopping or not self.desired_running:
                self.backoff.reset()
                self.snapshot = StateSnapshot(
                    state=BridgeState.STOPPED,
                    message=detail or "Köprü durduruldu.",
                    exit_code=exit_code,
                )
                return self.snapshot
            delay = self.backoff.record_crash(now)
            code_text = f"kod {exit_code}" if exit_code is not None else "beklenmedik çıkış"
            if delay is None:
                self.desired_running = False
                extra = f": {detail}" if detail else ""
                self.snapshot = StateSnapshot(
                    state=BridgeState.PROBLEM,
                    message=(
                        f"Köprü art arda çok sık kapandı ({code_text}){extra}. "
                        "Otomatik yeniden başlatma durduruldu."
                    ),
                    exit_code=exit_code,
                    restart_attempt=self.backoff.crash_count,
                )
                return self.snapshot
            extra = f" ({detail})" if detail else ""
            self.snapshot = StateSnapshot(
                state=BridgeState.PROBLEM,
                message=(
                    f"Köprü beklenmedik şekilde kapandı ({code_text}){extra}. "
                    f"{delay:.0f} sn sonra yeniden başlatılacak."
                ),
                exit_code=exit_code,
                restart_attempt=self.backoff.crash_count,
                next_restart_in=delay,
            )
            return self.snapshot

        if event == BridgeEvent.RESTART_SCHEDULED:
            self.snapshot = StateSnapshot(
                state=BridgeState.PROBLEM,
                message=detail or cur.message,
                exit_code=cur.exit_code,
                restart_attempt=cur.restart_attempt,
                next_restart_in=cur.next_restart_in,
            )
            return self.snapshot

        return self.snapshot


@dataclass(frozen=True)
class DesktopPrefs:
    """User preferences owned by the desktop app (separate from config.toml)."""

    tailscale_enabled: bool = False
    prevent_sleep: bool = False  # Default off per requirement.


def load_prefs(path: Path) -> DesktopPrefs:
    """Read desktop preferences; return safe defaults if missing or invalid."""
    try:
        raw: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return DesktopPrefs()
    if not isinstance(raw, dict):
        return DesktopPrefs()
    return DesktopPrefs(
        tailscale_enabled=bool(raw.get("tailscale_enabled", False)),
        prevent_sleep=bool(raw.get("prevent_sleep", False)),
    )


def save_prefs(path: Path, prefs: DesktopPrefs) -> None:
    """Atomically persist desktop preferences."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {
            "tailscale_enabled": prefs.tailscale_enabled,
            "prevent_sleep": prefs.prevent_sleep,
        },
        ensure_ascii=False,
        indent=2,
    ) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
