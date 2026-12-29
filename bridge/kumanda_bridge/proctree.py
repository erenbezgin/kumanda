"""Terminate an agent process together with everything it spawned.

On Windows the agent CLI is put into a Job Object with KILL_ON_JOB_CLOSE:
children it starts afterwards (shells, MCP servers, ...) join the job
automatically, terminating the job kills all of them even if the CLI already
exited, and if the bridge itself crashes the OS closes the handle and kills the
tree too. When a job cannot be used, ``taskkill /T`` (or SIGKILL elsewhere) is
the fallback; it only reaches descendants while the root is still alive.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess

log = logging.getLogger(__name__)

if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _JobObjectExtendedLimitInformation = 9
    _JOB_OBJECT_LIMIT_BREAKAWAY_OK = 0x00000800
    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    _PROCESS_TERMINATE = 0x0001
    _PROCESS_SET_QUOTA = 0x0100
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _SYNCHRONIZE = 0x00100000
    _WAIT_TIMEOUT = 0x00000102

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )]

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
            ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.SetInformationJobObject.restype = wintypes.BOOL
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _k32.AssignProcessToJobObject.restype = wintypes.BOOL
    _k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.TerminateJobObject.restype = wintypes.BOOL
    _k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _k32.WaitForSingleObject.restype = wintypes.DWORD
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.restype = wintypes.BOOL

    def _win_error() -> OSError:
        return ctypes.WinError(ctypes.get_last_error())

    def _create_kill_on_close_job(pid: int, breakaway: bool) -> int:
        job = _k32.CreateJobObjectW(None, None)
        if not job:
            raise _win_error()
        try:
            info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | (
                _JOB_OBJECT_LIMIT_BREAKAWAY_OK if breakaway else 0
            )
            if not _k32.SetInformationJobObject(
                job, _JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info)
            ):
                raise _win_error()
            process = _k32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE, False, pid)
            if not process:
                raise _win_error()
            try:
                if not _k32.AssignProcessToJobObject(job, process):
                    raise _win_error()
            finally:
                _k32.CloseHandle(process)
        except BaseException:
            _k32.CloseHandle(job)
            raise
        return job

    def is_process_alive(pid: int) -> bool:
        process = _k32.OpenProcess(_SYNCHRONIZE | _PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not process:
            return False
        try:
            return _k32.WaitForSingleObject(process, 0) == _WAIT_TIMEOUT
        finally:
            _k32.CloseHandle(process)

else:

    def is_process_alive(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True


def kill_tree_fallback(pid: int) -> None:
    """Best effort when no job object is available."""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            timeout=15,
            check=False,
        )
    else:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


class ProcessTree:
    """Owns the lifetime of one agent process and its descendants.

    With ``breakaway=False`` a child cannot leave the job even if it asks to
    (CREATE_BREAKAWAY_FROM_JOB fails); used for terminals.
    """

    def __init__(self, pid: int, *, use_job: bool = True, breakaway: bool = True):
        self.pid = pid
        self._job: int | None = None
        if use_job and os.name == "nt":
            try:
                self._job = _create_kill_on_close_job(pid, breakaway)
            except OSError as e:
                log.warning("pid %s Job Object'e atanamadı (%s); taskkill /T kullanılacak", pid, e)

    @property
    def has_job(self) -> bool:
        return self._job is not None

    def kill(self) -> None:
        """Kill the whole tree. Safe to call more than once."""
        if self._job is not None:
            job, self._job = self._job, None
            if not _k32.TerminateJobObject(job, 1):
                log.warning("TerminateJobObject başarısız: %s", _win_error())
            _k32.CloseHandle(job)
            return
        kill_tree_fallback(self.pid)
