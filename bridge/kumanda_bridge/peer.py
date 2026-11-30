"""Which process is on the other end of a loopback TCP connection (Windows).

`tailscale serve` connects to the bridge's Tailscale port from 127.0.0.1, and
so could any program on this computer. Only a connection made by the
Tailscale service (tailscaled) may carry trusted ``Tailscale-User-*`` headers,
so the bridge looks the client's port up in the system TCP table and compares
its owner with the service's process. On Windows the Tailscale service
(tailscaled.exe) runs the backend in a child tailscaled.exe, which is the one
that connects, so a direct child with the same program name counts too.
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


def get_extended_tcp_table():  # type: ignore[no-untyped-def]
    """iphlpapi's GetExtendedTcpTable with its C signature declared, so ctypes
    passes 64-bit pointers and the BOOL/enum arguments correctly:

    DWORD GetExtendedTcpTable(PVOID pTcpTable, PDWORD pdwSize, BOOL bOrder,
                              ULONG ulAf, TCP_TABLE_CLASS TableClass, ULONG Reserved);
    """
    function = ctypes.WinDLL("iphlpapi").GetExtendedTcpTable
    function.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong), ctypes.c_int, ctypes.c_ulong,
                         ctypes.c_int, ctypes.c_ulong]
    function.restype = ctypes.c_ulong
    return function


def tcp_owner_pid(client_port: int, server_port: int) -> int | None:
    """PID that owns the 127.0.0.1:client_port → 127.0.0.1:server_port end of a connection."""
    if os.name != "nt":
        return None
    get_table = get_extended_tcp_table()
    size = ctypes.c_ulong(0)
    buf = None
    for _ in range(5):  # the table can grow between the two calls
        buf = ctypes.create_string_buffer(size.value) if size.value else None
        ret = get_table(buf, ctypes.byref(size), False, _AF_INET, _TCP_TABLE_OWNER_PID_ALL, 0)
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


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_ulong), ("cntUsage", ctypes.c_ulong), ("th32ProcessID", ctypes.c_ulong),
        ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", ctypes.c_ulong), ("cntThreads", ctypes.c_ulong),
        ("th32ParentProcessID", ctypes.c_ulong), ("pcPriClassBase", ctypes.c_long), ("dwFlags", ctypes.c_ulong),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE = ctypes.c_void_p(-1).value


def process_info(pid: int) -> tuple[int, str] | None:
    """``(parent pid, exe name)`` of a running process; needs no rights on it."""
    if os.name != "nt":
        return None
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    k32.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PROCESSENTRY32W)]
    k32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PROCESSENTRY32W)]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    snapshot = k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == _INVALID_HANDLE:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = k32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            if entry.th32ProcessID == pid:
                return int(entry.th32ParentProcessID), entry.szExeFile
            ok = k32.Process32NextW(snapshot, ctypes.byref(entry))
        return None
    finally:
        k32.CloseHandle(snapshot)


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
    process_info: Callable[[int], tuple[int, str] | None] = process_info,
) -> PeerCheck:
    """A check that accepts only connections made by ``service``'s process or
    a direct child of it running the same program."""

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
        if actual == expected:
            return None
        try:
            child, parent = process_info(actual), process_info(expected)
        except OSError as e:
            return f"bağlantının sahibi bulunamadı ({e})"
        if child and parent and child[0] == expected and child[1].lower() == parent[1].lower():
            return None
        return f"bağlantıyı '{service}' servisi değil, başka bir süreç (PID {actual}) açtı"

    return check
