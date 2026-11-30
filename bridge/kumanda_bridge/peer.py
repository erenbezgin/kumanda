"""Which process is on the other end of a loopback TCP connection (Windows).

`tailscale serve` connects to the bridge's Tailscale port from 127.0.0.1, and
so could any program on this computer. Only a connection made by the
Tailscale service (tailscaled) may carry trusted ``Tailscale-User-*`` headers,
so the bridge looks the client's port up in the system TCP table and compares
its owner with the service's process id.
"""

from __future__ import annotations

import ctypes
import logging
import os
import socket
import struct
from collections.abc import Callable

log = logging.getLogger(__name__)

TAILSCALE_SERVICE = "Tailscale"

# Returns None when the connection is fine, else why it is refused.
PeerCheck = Callable[[int, int], "str | None"]

_AF_INET = 2
_TCP_TABLE_OWNER_PID_ALL = 5
_ERROR_INSUFFICIENT_BUFFER = 122
_SC_MANAGER_CONNECT = 0x0001
_SERVICE_QUERY_STATUS = 0x0004
_SC_STATUS_PROCESS_INFO = 0
_SERVICE_RUNNING = 4
_LOOPBACK = struct.unpack("<I", socket.inet_aton("127.0.0.1"))[0]


def _port(value: int) -> int:
    return socket.ntohs(value & 0xFFFF)


def tcp_owner_pid(client_port: int, server_port: int) -> int | None:
    """PID that owns the 127.0.0.1:client_port → 127.0.0.1:server_port end of a connection."""
    if os.name != "nt":
        return None
    iphlpapi = ctypes.WinDLL("iphlpapi")
    size = ctypes.c_ulong(0)
    buf = None
    for _ in range(5):  # the table can grow between the two calls
        buf = ctypes.create_string_buffer(size.value) if size.value else None
        ret = iphlpapi.GetExtendedTcpTable(buf, ctypes.byref(size), False, _AF_INET, _TCP_TABLE_OWNER_PID_ALL, 0)
        if ret == 0:
            break
        if ret != _ERROR_INSUFFICIENT_BUFFER:
            raise OSError(ret, "GetExtendedTcpTable failed")
    else:
        raise OSError(_ERROR_INSUFFICIENT_BUFFER, "GetExtendedTcpTable kept growing")
    if buf is None:
        return None
    raw = buf.raw
    (count,) = struct.unpack_from("<I", raw, 0)
    for i in range(count):
        _state, laddr, lport, raddr, rport, pid = struct.unpack_from("<6I", raw, 4 + i * 24)
        if laddr == _LOOPBACK and raddr == _LOOPBACK and _port(lport) == client_port and _port(rport) == server_port:
            return pid
    return None


class _SERVICE_STATUS_PROCESS(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ulong) for name in (
        "dwServiceType", "dwCurrentState", "dwControlsAccepted", "dwWin32ExitCode",
        "dwServiceSpecificExitCode", "dwCheckPoint", "dwWaitHint", "dwProcessId", "dwServiceFlags",
    )]


def service_pid(name: str) -> int | None:
    """Process id of a running Windows service; None if it is missing or stopped."""
    if os.name != "nt":
        return None
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.OpenSCManagerW.restype = ctypes.c_void_p
    advapi.OpenServiceW.restype = ctypes.c_void_p
    advapi.OpenServiceW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_ulong]
    advapi.CloseServiceHandle.argtypes = [ctypes.c_void_p]
    advapi.QueryServiceStatusEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong,
                                            ctypes.POINTER(ctypes.c_ulong)]
    manager = advapi.OpenSCManagerW(None, None, _SC_MANAGER_CONNECT)
    if not manager:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        service = advapi.OpenServiceW(manager, name, _SERVICE_QUERY_STATUS)
        if not service:
            return None
        try:
            status = _SERVICE_STATUS_PROCESS()
            needed = ctypes.c_ulong(0)
            if not advapi.QueryServiceStatusEx(service, _SC_STATUS_PROCESS_INFO, ctypes.byref(status),
                                               ctypes.sizeof(status), ctypes.byref(needed)):
                raise ctypes.WinError(ctypes.get_last_error())
            if status.dwCurrentState != _SERVICE_RUNNING or not status.dwProcessId:
                return None
            return int(status.dwProcessId)
        finally:
            advapi.CloseServiceHandle(service)
    finally:
        advapi.CloseServiceHandle(manager)


def service_peer_check(
    service: str = TAILSCALE_SERVICE,
    *,
    owner: Callable[[int, int], int | None] = tcp_owner_pid,
    service_pid: Callable[[str], int | None] = service_pid,
) -> PeerCheck:
    """A check that accepts only connections made by ``service``'s process."""

    def check(client_port: int, server_port: int) -> str | None:
        try:
            expected = service_pid(service)
            actual = owner(client_port, server_port)
        except OSError as e:
            return f"bağlantının sahibi bulunamadı ({e})"
        if expected is None:
            return f"'{service}' servisi çalışmıyor"
        if actual is None:
            return "bağlantının sahibi TCP tablosunda yok"
        if actual != expected:
            return f"bağlantıyı '{service}' servisi değil, başka bir süreç (PID {actual}) açtı"
        return None

    return check
