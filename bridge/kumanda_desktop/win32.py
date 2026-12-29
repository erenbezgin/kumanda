"""Windows OS helpers: sleep inhibitor, HKCU Run autostart, CTRL_BREAK, events, mutex."""

from __future__ import annotations

import errno
import ipaddress
import logging
import os
import secrets
import socket
import subprocess
import sys
from collections.abc import Callable
from typing import Protocol

from kumanda_bridge import autostart as bridge_autostart

from .commands import resolve_console_python
from .paths import RUN_VALUE_NAME

log = logging.getLogger(__name__)

# SetThreadExecutionState flags (no power plan changes).
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
SINGLE_INSTANCE_MUTEX = r"Local\kumanda-desktop-single-instance"
_CTRL_BREAK_EVENT = 1
_ERROR_INVALID_HANDLE = 6
_ERROR_ALREADY_EXISTS = 183
_SYNCHRONIZE = 0x00100000
_EVENT_MODIFY_STATE = 0x0002
_WAIT_OBJECT_0 = 0x00000000
_INFINITE = 0xFFFFFFFF

_HELPER_SEND_BREAK = (
    "import ctypes, sys; "
    "from ctypes import wintypes; "
    "pid = int(sys.argv[1]); "
    "k = ctypes.WinDLL('kernel32', use_last_error=True); "
    "k.FreeConsole.restype = wintypes.BOOL; "
    "k.AttachConsole.argtypes = [wintypes.DWORD]; k.AttachConsole.restype = wintypes.BOOL; "
    "k.SetConsoleCtrlHandler.argtypes = [ctypes.c_void_p, wintypes.BOOL]; "
    "k.SetConsoleCtrlHandler.restype = wintypes.BOOL; "
    "k.GenerateConsoleCtrlEvent.argtypes = [wintypes.DWORD, wintypes.DWORD]; "
    "k.GenerateConsoleCtrlEvent.restype = wintypes.BOOL; "
    "k.FreeConsole(); "
    "ok = False; "
    "exec('if k.AttachConsole(pid):\\n"
    " try:\\n"
    "  k.SetConsoleCtrlHandler(None, True)\\n"
    "  ok = bool(k.GenerateConsoleCtrlEvent(1, pid))\\n"
    " finally:\\n"
    "  k.SetConsoleCtrlHandler(None, False)\\n"
    "  k.FreeConsole()'); "
    "sys.exit(0 if ok else 1)"
)

if os.name == "nt":
    import ctypes
    import winreg
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _k32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
    _k32.SetThreadExecutionState.restype = wintypes.DWORD
    _k32.GenerateConsoleCtrlEvent.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _k32.GenerateConsoleCtrlEvent.restype = wintypes.BOOL
    _k32.AttachConsole.argtypes = [wintypes.DWORD]
    _k32.AttachConsole.restype = wintypes.BOOL
    _k32.FreeConsole.argtypes = []
    _k32.FreeConsole.restype = wintypes.BOOL
    _k32.SetConsoleCtrlHandler.argtypes = [ctypes.c_void_p, wintypes.BOOL]
    _k32.SetConsoleCtrlHandler.restype = wintypes.BOOL
    _k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    _k32.CreateMutexW.restype = wintypes.HANDLE
    _k32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    _k32.CreateEventW.restype = wintypes.HANDLE
    _k32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    _k32.OpenEventW.restype = wintypes.HANDLE
    _k32.SetEvent.argtypes = [wintypes.HANDLE]
    _k32.SetEvent.restype = wintypes.BOOL
    _k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _k32.WaitForSingleObject.restype = wintypes.DWORD
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.restype = wintypes.BOOL


# ------------------------------------------------------------------ sleep guard


class SleepInhibitor:
    """Keeps the system awake using ``SetThreadExecutionState`` only.

    Must be called from one persistent thread (the tkinter UI thread), because
    ``SetThreadExecutionState`` applies per thread.
    """

    def __init__(self, setter: Callable[[int], int] | None = None):
        if setter is None and os.name == "nt":
            setter = lambda flags: int(_k32.SetThreadExecutionState(flags))
        self._setter = setter
        self._enabled = False

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> bool:
        if self._setter is None:
            self._enabled = False
            return False
        flags = (ES_CONTINUOUS | ES_SYSTEM_REQUIRED) if enabled else ES_CONTINUOUS
        result = self._setter(flags)
        if not result:
            log.warning("SetThreadExecutionState başarısız (enabled=%s)", enabled)
            return False
        self._enabled = enabled
        return True

    def close(self) -> None:
        if self._enabled:
            self.set_enabled(False)


# ------------------------------------------------------------ HKCU Run autostart


class RegistryBackend(Protocol):
    def get(self, name: str) -> str | None: ...
    def set(self, name: str, value: str) -> None: ...
    def delete(self, name: str) -> bool: ...


class WinregRunBackend:
    """Reads and writes ``HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run``."""

    def __init__(self, key_path: str = RUN_KEY_PATH):
        self.key_path = key_path

    def get(self, name: str) -> str | None:
        if os.name != "nt":
            return None
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key_path, 0, winreg.KEY_READ) as key:
                value, _kind = winreg.QueryValueEx(key, name)
        except FileNotFoundError:
            return None
        return value if isinstance(value, str) else None

    def set(self, name: str, value: str) -> None:
        if os.name != "nt":
            raise OSError("HKCU Run yalnızca Windows'ta kullanılabilir.")
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, self.key_path, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)

    def delete(self, name: str) -> bool:
        if os.name != "nt":
            return False
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, self.key_path, 0, winreg.KEY_SET_VALUE
            ) as key:
                winreg.DeleteValue(key, name)
        except FileNotFoundError:
            return False
        return True


class DesktopAutostart:
    """Manages HKCU Run autostart for the desktop app and detects the old task."""

    def __init__(
        self,
        backend: RegistryBackend | None = None,
        *,
        value_name: str = RUN_VALUE_NAME,
        is_legacy_installed: Callable[[], bool] | None = None,
        uninstall_legacy: Callable[[], bool] | None = None,
    ):
        self._backend = backend or WinregRunBackend()
        self.value_name = value_name
        self._is_legacy_installed = (
            is_legacy_installed
            if is_legacy_installed is not None
            else (lambda: bridge_autostart.is_installed() if os.name == "nt" else False)
        )
        self._uninstall_legacy = (
            uninstall_legacy
            if uninstall_legacy is not None
            else (lambda: bridge_autostart.uninstall() if os.name == "nt" else False)
        )

    def get_command(self) -> str | None:
        return self._backend.get(self.value_name)

    def is_enabled(self) -> bool:
        return bool(self.get_command())

    def enable(self, command: str) -> None:
        self._backend.set(self.value_name, command)

    def disable(self) -> bool:
        return self._backend.delete(self.value_name)

    def legacy_task_exists(self) -> bool:
        try:
            return bool(self._is_legacy_installed())
        except Exception as e:
            log.warning("Eski kumanda-bridge görevi kontrol edilemedi: %s", e)
            return False

    def remove_legacy_task(self) -> bool:
        return bool(self._uninstall_legacy())


# --------------------------------------------------------------- single instance


class SingleInstanceGuard:
    """Per-user mutex so double-clicking the app does not launch two tray icons."""

    def __init__(self, name: str = SINGLE_INSTANCE_MUTEX):
        self._handle: int | None = None
        self.acquired = True
        if os.name != "nt":
            return
        handle = _k32.CreateMutexW(None, False, name)
        err = ctypes.get_last_error()
        if not handle:
            log.warning("CreateMutexW başarısız (kod %s)", err)
            return
        if err == _ERROR_ALREADY_EXISTS:
            _k32.CloseHandle(handle)
            self.acquired = False
            return
        self._handle = int(handle)

    def close(self) -> None:
        if os.name == "nt" and self._handle is not None:
            _k32.CloseHandle(self._handle)
            self._handle = None


# ---------------------------------------------------------- stop event & break


class StopEvent:
    """Named Windows manual-reset event used for clean stop of a frozen child."""

    def __init__(self, handle: int, name: str):
        self._handle: int | None = handle
        self.name = name

    def signal(self) -> bool:
        if os.name != "nt" or self._handle is None:
            return False
        return bool(_k32.SetEvent(self._handle))

    def wait(self, timeout_ms: int = _INFINITE) -> bool:
        if os.name != "nt" or self._handle is None:
            return False
        return _k32.WaitForSingleObject(self._handle, timeout_ms) == _WAIT_OBJECT_0

    def close(self) -> None:
        if os.name == "nt" and self._handle is not None:
            _k32.CloseHandle(self._handle)
            self._handle = None


def create_stop_event() -> StopEvent | None:
    if os.name != "nt":
        return None
    name = f"Local\\kumanda-bridge-stop-{secrets.token_hex(12)}"
    handle = _k32.CreateEventW(None, True, False, name)
    if not handle:
        log.warning("CreateEventW başarısız (kod %s)", ctypes.get_last_error())
        return None
    return StopEvent(int(handle), name)


def open_stop_event(name: str) -> StopEvent | None:
    if os.name != "nt" or not name:
        return None
    handle = _k32.OpenEventW(_SYNCHRONIZE | _EVENT_MODIFY_STATE, False, name)
    if not handle:
        return None
    return StopEvent(int(handle), name)


def send_ctrl_break(pid: int) -> bool:
    """Deliver ``CTRL_BREAK_EVENT`` to a child process group without a visible console."""
    if os.name != "nt":
        return False
    if _k32.GenerateConsoleCtrlEvent(_CTRL_BREAK_EVENT, pid):
        return True
    err = ctypes.get_last_error()
    if err == _ERROR_INVALID_HANDLE and _k32.AttachConsole(pid):
        try:
            _k32.SetConsoleCtrlHandler(None, True)
            try:
                return bool(_k32.GenerateConsoleCtrlEvent(_CTRL_BREAK_EVENT, pid))
            finally:
                _k32.SetConsoleCtrlHandler(None, False)
        finally:
            _k32.FreeConsole()
    # Parent has its own separate console (e.g. launched from a terminal with python.exe).
    if not getattr(sys, "frozen", False):
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            done = subprocess.run(
                [resolve_console_python(sys.executable), "-c", _HELPER_SEND_BREAK, str(pid)],
                capture_output=True,
                timeout=5,
                stdin=subprocess.DEVNULL,
                creationflags=flags,
                check=False,
            )
            return done.returncode == 0
        except OSError:
            return False
    return False


# ------------------------------------------------------------------ port probing


def is_port_in_use(host: str, port: int) -> bool:
    """True if binding ``host:port`` fails because the port is already occupied."""
    try:
        family = socket.AF_INET6 if ipaddress.ip_address(host).version == 6 else socket.AF_INET
    except ValueError:
        family = socket.AF_INET
    try:
        with socket.create_server((host, port), family=family, backlog=1):
            return False
    except OSError as e:
        winerr = getattr(e, "winerror", None)
        return e.errno == errno.EADDRINUSE or winerr in (10048, 10013)
