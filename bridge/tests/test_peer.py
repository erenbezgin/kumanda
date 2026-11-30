"""Finding the process behind a loopback connection (Windows system calls, for real)."""

import os
import socket

import pytest

from kumanda_bridge.peer import get_extended_tcp_table, process_info, service_peer_check, service_pid, tcp_owner_pid

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows-specific")


@windows_only
def test_owner_of_our_own_loopback_connection_is_this_process():
    with socket.create_server(("127.0.0.1", 0)) as server:
        server_port = server.getsockname()[1]
        with socket.create_connection(("127.0.0.1", server_port)) as client:
            accepted, (_, client_port) = server.accept()
            with accepted:
                assert tcp_owner_pid(client_port, server_port) == os.getpid()
                # The accepting end is a different row: it is not the client.
                assert tcp_owner_pid(server_port, client_port) == os.getpid()
                assert tcp_owner_pid(client_port, server_port + 1 if server_port < 65535 else 1) is None


@windows_only
def test_service_pid_of_a_running_and_a_missing_service():
    assert isinstance(service_pid("EventLog"), int)
    assert service_pid("kumanda-no-such-service") is None


def test_peer_check_accepts_only_the_service_process():
    check = service_peer_check("Tailscale", owner=lambda c, s: 1234, service_pid=lambda name: 1234)
    assert check(50000, 8766) is None
    assert "PID 99" in service_peer_check(owner=lambda c, s: 99, service_pid=lambda n: 1234,
                                          process_info=lambda pid: None)(1, 2)
    assert "çalışmıyor" in service_peer_check(owner=lambda c, s: 99, service_pid=lambda n: None)(1, 2)
    assert "TCP tablosunda yok" in service_peer_check(owner=lambda c, s: None, service_pid=lambda n: 5)(1, 2)

    def broken(c, s):
        raise OSError(5, "denied")

    assert "bulunamadı" in service_peer_check(owner=broken, service_pid=lambda n: 5)(1, 2)


def test_peer_check_accepts_the_services_child_running_the_same_program():
    """tailscaled.exe (service) starts a child tailscaled.exe that makes the serve connections."""
    procs = {1234: (700, "tailscaled.exe"), 5678: (1234, "TAILSCALED.EXE"), 99: (1234, "python.exe"),
             42: (7, "tailscaled.exe")}
    check = service_peer_check(owner=lambda c, s: c, service_pid=lambda n: 1234, process_info=procs.get)
    assert check(5678, 8766) is None
    assert "PID 99" in check(99, 8766)  # a child, but another program
    assert "PID 42" in check(42, 8766)  # same program, not a child of the service


@windows_only
def test_process_info_of_this_process():
    parent, exe = process_info(os.getpid())
    assert parent == os.getppid()
    assert exe.lower().startswith("python")
    assert process_info(0xFFFFFFF0) is None


@windows_only
def test_get_extended_tcp_table_has_an_explicit_signature():
    import ctypes

    function = get_extended_tcp_table()
    assert function.restype is ctypes.c_ulong
    assert function.argtypes == [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong), ctypes.c_int, ctypes.c_ulong,
                                 ctypes.c_int, ctypes.c_ulong]
    # Size query: no buffer, so it reports ERROR_INSUFFICIENT_BUFFER (122) and the needed size.
    size = ctypes.c_ulong(0)
    assert function(None, ctypes.byref(size), False, 2, 5, 0) == 122
    assert size.value >= 4
