"""Bridge child process supervisor (no console, Job Object, CTRL_BREAK, backoff)."""

from __future__ import annotations

import json
import logging
import os
import queue
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from kumanda_bridge.config import Config, ConfigError
from kumanda_bridge.proctree import ProcessTree
from kumanda_bridge.security import mask_token

from .commands import build_bridge_command
from .state import BridgeEvent, BridgeState, DesktopPrefs, StateMachine, StateSnapshot
from .win32 import create_stop_event, is_port_in_use, send_ctrl_break

log = logging.getLogger(__name__)

STOP_EVENT_ENV = "KUMANDA_STOP_EVENT"
_LOG_TAIL_LIMIT = 4096
_MAX_DETAIL_LEN = 300
_PORT_IN_USE_HINTS = ("zaten çalışıyor olabilir", "dinlenemiyor", "address already in use", "10048")


def health_host(host: str) -> str:
    """Client address used to probe ``/healthz`` for a configured bind host."""
    h = host.strip()
    if h in ("0.0.0.0", ""):
        return "127.0.0.1"
    if h == "::":
        return "::1"
    if ":" in h and not h.startswith("["):
        return f"[{h}]"
    return h


def probe_healthz(host: str, port: int, timeout: float = 2.0) -> bool:
    """True when a kumanda bridge answers ``/healthz`` with ``ok: true``."""
    url = f"http://{health_host(host)}:{port}/healthz"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                return False
            data = json.loads(resp.read(4096).decode("utf-8", errors="replace"))
            return isinstance(data, dict) and data.get("ok") is True and data.get("name") == "kumanda-bridge"
    except (OSError, ValueError, urllib.error.URLError):
        return False


def read_log_error_summary(log_path: Path, offset: int = 0) -> str:
    """Read the last error line written since ``offset``, with any token masked."""
    try:
        size = log_path.stat().st_size
        start = offset if 0 <= offset <= size else max(0, size - _LOG_TAIL_LIMIT)
        if size - start > _LOG_TAIL_LIMIT:
            start = size - _LOG_TAIL_LIMIT
        with log_path.open("rb") as f:
            f.seek(start)
            chunk = f.read(_LOG_TAIL_LIMIT)
    except OSError:
        return ""
    lines = [ln.strip() for ln in chunk.decode("utf-8", errors="replace").splitlines() if ln.strip()]
    if not lines:
        return ""
    chosen = next(
        (ln for ln in reversed(lines) if " ERROR " in ln or " CRITICAL " in ln or ln.startswith("ERROR")),
        lines[-1],
    )
    masked = mask_token(chosen)
    return masked if len(masked) <= _MAX_DETAIL_LEN else masked[: _MAX_DETAIL_LEN - 1] + "…"


class BridgeRunner:
    """Supervises one bridge subprocess on a background thread."""

    def __init__(
        self,
        *,
        config_loader: Callable[[], Config],
        prefs_provider: Callable[[], DesktopPrefs],
        on_state: Callable[[StateSnapshot], None],
        popen: Callable[..., Any] = subprocess.Popen,
        process_tree_factory: Callable[[int], Any] = ProcessTree,
        health_probe: Callable[[str, int], bool] = probe_healthz,
        port_checker: Callable[[str, int], bool] = is_port_in_use,
        ctrl_break_sender: Callable[[int], bool] = send_ctrl_break,
        stop_event_factory: Callable[[], Any] = create_stop_event,
        clock: Callable[[], float] = time.monotonic,
        state_machine: StateMachine | None = None,
        graceful_timeout: float = 10.0,
        startup_poll_interval: float = 0.25,
        health_interval: float = 1.5,
        log_level: str = "info",
    ):
        self._config_loader = config_loader
        self._prefs_provider = prefs_provider
        self._on_state = on_state
        self._popen = popen
        self._process_tree_factory = process_tree_factory
        self._health_probe = health_probe
        self._port_checker = port_checker
        self._ctrl_break_sender = ctrl_break_sender
        self._stop_event_factory = stop_event_factory
        self._clock = clock
        self._sm = state_machine or StateMachine()
        self._graceful_timeout = graceful_timeout
        self._startup_poll_interval = startup_poll_interval
        self._health_interval = health_interval
        self._log_level = log_level

        self._cmd_queue: queue.Queue[str] = queue.Queue()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._proc: Any = None
        self._tree: Any = None
        self._stop_event: Any = None
        self._active_config: Config | None = None
        self._active_log_path: Path | None = None
        self._log_offset = 0
        self._next_health_at = 0.0
        self._restart_at: float | None = None

    @property
    def snapshot(self) -> StateSnapshot:
        with self._lock:
            return self._sm.snapshot

    def start_loop(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run_loop, name="bridge-supervisor", daemon=True)
        self._thread.start()

    def request_start(self) -> None:
        self.start_loop()
        self._cmd_queue.put("start")
        self._wake.set()

    def request_stop(self) -> None:
        self._cmd_queue.put("stop")
        self._wake.set()

    def request_restart(self) -> None:
        self.start_loop()
        self._cmd_queue.put("restart")
        self._wake.set()

    def shutdown(self, timeout: float = 15.0) -> None:
        if self._thread is None:
            return
        self._cmd_queue.put("quit")
        self._wake.set()
        self._thread.join(timeout=timeout)

    def _emit(
        self,
        event: BridgeEvent,
        *,
        detail: str = "",
        exit_code: int | None = None,
        pid: int | None = None,
    ) -> StateSnapshot:
        with self._lock:
            snap = self._sm.transition(
                event, now=self._clock(), detail=detail, exit_code=exit_code, pid=pid
            )
        self._on_state(snap)
        return snap

    def _run_loop(self) -> None:
        quitting = False
        while not quitting:
            while True:
                try:
                    cmd = self._cmd_queue.get_nowait()
                except queue.Empty:
                    break
                if cmd == "start":
                    if self._proc is None:
                        self._restart_at = None
                        self._start_bridge()
                elif cmd == "stop":
                    self._restart_at = None
                    self._stop_bridge()
                elif cmd == "restart":
                    self._restart_at = None
                    if self._proc is not None:
                        self._stop_bridge()
                        self._start_bridge()
                    elif not self.snapshot.external_bridge:
                        self._start_bridge()
                elif cmd == "quit":
                    self._restart_at = None
                    self._stop_bridge()
                    quitting = True
                    break
            if quitting:
                break

            now = self._clock()
            if self._proc is not None:
                self._tick_running(now)
            elif self._restart_at is not None and now >= self._restart_at:
                self._restart_at = None
                self._start_bridge()

            wait_s = self._next_wait_seconds()
            self._wake.wait(timeout=wait_s)
            self._wake.clear()

    def _next_wait_seconds(self) -> float:
        if self._proc is not None:
            return self._startup_poll_interval
        if self._restart_at is not None:
            return max(0.05, min(0.5, self._restart_at - self._clock()))
        return 1.0

    def _start_bridge(self) -> None:
        try:
            config = self._config_loader()
        except ConfigError as e:
            self._emit(BridgeEvent.CONFIG_ERROR, detail=str(e))
            return

        prefs = self._prefs_provider()
        if self._health_probe(config.host, config.port):
            self._emit(
                BridgeEvent.PORT_IN_USE,
                detail=(
                    f"Köprü zaten çalışıyor ({config.host}:{config.port}; eski kumanda-bridge "
                    "görevi veya başka bir pencere olabilir). İkinci bir köprü başlatılmadı ve "
                    "mevcut süreç kapatılmayacak."
                ),
            )
            return
        if self._port_checker(config.host, config.port):
            self._emit(
                BridgeEvent.PORT_IN_USE,
                detail=(
                    f"{config.host}:{config.port} portu kullanımda. Başka bir köprü veya "
                    "program çalışıyor olabilir; ikinci bir köprü başlatılmadı."
                ),
            )
            return
        if prefs.tailscale_enabled and self._port_checker("127.0.0.1", config.tailscale_local_port):
            self._emit(
                BridgeEvent.PORT_IN_USE,
                detail=(
                    f"Tailscale yerel portu (127.0.0.1:{config.tailscale_local_port}) kullanımda. "
                    "Başka bir köprü çalışıyor olabilir; ikinci bir köprü başlatılmadı."
                ),
            )
            return

        self._emit(BridgeEvent.START_REQUESTED)
        config.data_dir.mkdir(parents=True, exist_ok=True)
        log_path = config.data_dir / "bridge.log"
        try:
            self._log_offset = log_path.stat().st_size
        except OSError:
            self._log_offset = 0

        cmd = build_bridge_command(
            config.source_path or (config.data_dir.parent / "config.toml"),
            tailscale=prefs.tailscale_enabled,
            log_file=log_path,
            log_level=self._log_level,
        )
        env = os.environ.copy()
        stop_event = self._stop_event_factory()
        if stop_event is not None:
            env[STOP_EVENT_ENV] = stop_event.name

        flags = 0
        if os.name == "nt":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
        try:
            proc = self._popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
                env=env,
                close_fds=True,
            )
        except OSError as e:
            if stop_event is not None:
                stop_event.close()
            self._emit(BridgeEvent.CONFIG_ERROR, detail=f"Köprü başlatılamadı: {e}")
            return

        tree = None
        try:
            tree = self._process_tree_factory(proc.pid)
        except Exception as e:  # pragma: no cover - defensive
            log.warning("Job Object oluşturulamadı (pid %s): %s", proc.pid, e)

        self._proc = proc
        self._tree = tree
        self._stop_event = stop_event
        self._active_config = config
        self._active_log_path = log_path
        self._next_health_at = self._clock()
        log.info("Köprü başlatıldı (pid=%s, tailscale=%s)", proc.pid, prefs.tailscale_enabled)
        self._emit(BridgeEvent.PROCESS_STARTED, pid=proc.pid)

    def _tick_running(self, now: float) -> None:
        proc = self._proc
        code = proc.poll()
        if code is not None:
            self._handle_process_exit(code)
            return
        if now < self._next_health_at or self._active_config is None:
            return
        healthy = self._health_probe(self._active_config.host, self._active_config.port)
        self._next_health_at = now + (
            self._health_interval if healthy else self._startup_poll_interval
        )
        if healthy:
            self._emit(
                BridgeEvent.HEALTH_OK,
                detail=f"Köprü çalışıyor ({self._active_config.host}:{self._active_config.port}).",
                pid=proc.pid,
            )

    def _handle_process_exit(self, code: int) -> None:
        log_path = self._active_log_path
        offset = self._log_offset
        self._cleanup_handles()
        summary = read_log_error_summary(log_path, offset) if log_path is not None else ""
        low = summary.lower()
        if code == 2:
            if any(hint in low for hint in _PORT_IN_USE_HINTS):
                self._emit(
                    BridgeEvent.PORT_IN_USE,
                    detail=summary
                    or "Port kullanımda; köprü zaten çalışıyor olabilir. İkinci bir köprü başlatılmadı.",
                    exit_code=code,
                )
            else:
                self._emit(BridgeEvent.CONFIG_ERROR, detail=summary, exit_code=code)
            return
        if code == 3:
            self._emit(BridgeEvent.TAILSCALE_ERROR, detail=summary, exit_code=code)
            return
        log.warning("Köprü beklenmedik şekilde kapandı (kod=%s): %s", code, summary or "-")
        snap = self._emit(BridgeEvent.PROCESS_CRASHED, detail=summary, exit_code=code)
        if snap.next_restart_in is not None:
            self._restart_at = self._clock() + snap.next_restart_in

    def _stop_bridge(self) -> None:
        proc = self._proc
        if proc is None:
            if self.snapshot.state != BridgeState.STOPPED and not self.snapshot.external_bridge:
                self._emit(BridgeEvent.STOP_COMPLETED)
            return
        self._emit(BridgeEvent.STOP_REQUESTED)
        if proc.poll() is None:
            try:
                self._ctrl_break_sender(proc.pid)
            except Exception as e:
                log.warning("CTRL_BREAK gönderilemedi (pid=%s): %s", proc.pid, e)
            if self._stop_event is not None:
                try:
                    self._stop_event.signal()
                except Exception as e:
                    log.warning("Durdurma sinyali gönderilemedi: %s", e)
            deadline = self._clock() + self._graceful_timeout
            while proc.poll() is None and self._clock() < deadline:
                time.sleep(min(0.1, max(0.01, deadline - self._clock())))
        if proc.poll() is None:
            log.warning("Köprü %.0f sn içinde kapanmadı; süreç ağacı sonlandırılıyor.", self._graceful_timeout)
            if self._tree is not None:
                self._tree.kill()
            else:
                try:
                    proc.terminate()
                except OSError:
                    pass
            try:
                proc.wait(timeout=5.0)
            except Exception:
                pass
        code = proc.poll()
        self._cleanup_handles()
        self._emit(BridgeEvent.STOP_COMPLETED, exit_code=code)

    def _cleanup_handles(self) -> None:
        if self._tree is not None:
            # Closing the job handle after the process already exited releases OS resources.
            try:
                if self._proc is not None and self._proc.poll() is not None:
                    self._tree.kill()
            except Exception:
                pass
        if self._stop_event is not None:
            try:
                self._stop_event.close()
            except Exception:
                pass
        self._proc = None
        self._tree = None
        self._stop_event = None
        self._active_config = None
        self._active_log_path = None
