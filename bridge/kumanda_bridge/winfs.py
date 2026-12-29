"""Low-level Windows filesystem primitives via ctypes (no policy decisions).

All Win32 handles returned by this module are wrapped in ``Handle`` context
managers so callers close them deterministically on every error path. The
module imports cleanly on non-Windows platforms and raises only when called.
"""

from __future__ import annotations

import errno
import os
import re
from dataclasses import dataclass

# ----------------------------------------------------------------- constants

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_LIST_DIRECTORY = 0x00000001
FILE_READ_DATA = 0x00000001
FILE_READ_ATTRIBUTES = 0x00000080

FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
FILE_SHARE_DELETE = 0x00000004
FILE_SHARE_ALL = FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE

CREATE_NEW = 1
OPEN_EXISTING = 3

FILE_ATTRIBUTE_READONLY = 0x00000001
FILE_ATTRIBUTE_HIDDEN = 0x00000002
FILE_ATTRIBUTE_SYSTEM = 0x00000004
FILE_ATTRIBUTE_DIRECTORY = 0x00000010
FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
FILE_ATTRIBUTE_OFFLINE = 0x00001000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x00040000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x00400000

FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_FLAG_SEQUENTIAL_SCAN = 0x08000000

IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003
IO_REPARSE_TAG_SYMLINK = 0xA000000C

FILE_BEGIN = 0
FILE_CURRENT = 1
FILE_END = 2

ERROR_FILE_NOT_FOUND = 2
ERROR_PATH_NOT_FOUND = 3
ERROR_ACCESS_DENIED = 5
ERROR_SHARING_VIOLATION = 32
ERROR_LOCK_VIOLATION = 33
ERROR_HANDLE_EOF = 38
ERROR_HANDLE_DISK_FULL = 39
ERROR_DISK_FULL = 112
ERROR_INVALID_NAME = 123
ERROR_ALREADY_EXISTS = 183
ERROR_MORE_DATA = 234
ERROR_DIRECTORY = 267
ERROR_UNABLE_TO_MOVE_REPLACEMENT = 1176
ERROR_UNABLE_TO_MOVE_REPLACEMENT_2 = 1177

_FILE_NAME_NORMALIZED = 0x0
_VOLUME_NAME_DOS = 0x0
_DRIVE_FIXED = 3

_FO_DELETE = 0x0003
_FOF_SILENT = 0x0004
_FOF_NOCONFIRMATION = 0x0010
_FOF_ALLOWUNDO = 0x0040
_FOF_NOCONFIRMMKDIR = 0x0200
_FOF_NOERRORUI = 0x0400
_FOF_NO_UI = _FOF_SILENT | _FOF_NOCONFIRMATION | _FOF_NOCONFIRMMKDIR | _FOF_NOERRORUI

# 100-ns ticks between Windows FILETIME epoch (1601-01-01) and Unix epoch (1970-01-01).
_FILETIME_EPOCH_DIFF = 116_444_736_000_000_000
# Longest path the shell can move to the bin; beyond it, it deletes for good without a word.
RECYCLE_MAX_PATH = 250
_RECYCLE_MARGIN_BYTES = 8 * 1024 * 1024
_LONG_PATH_THRESHOLD = 248
_IO_CHUNK_SIZE = 65_536
_MAX_LINK_BUF = 65_536
_VOLUME_GUID = re.compile(r"\{[0-9a-fA-F-]+\}")


# ---------------------------------------------------------------- exceptions


class NoRecycleBin(OSError):
    """Recycle Bin is unavailable or too small; permanent deletion is refused."""


class RecycleUnconfirmed(OSError):
    """The item is gone, but the Recycle Bin has no new entry for it."""


class NonLocalFinalPath(OSError):
    """Handle resolved to a UNC path or a volume without a drive letter."""


# -------------------------------------------------------------------- models


@dataclass(frozen=True)
class FileInfo:
    """Metadata read directly from an open Win32 handle."""

    attributes: int
    size: int
    mtime_ns: int
    n_links: int
    volume_serial: int
    file_index: int

    @property
    def is_dir(self) -> bool:
        return bool(self.attributes & FILE_ATTRIBUTE_DIRECTORY)

    @property
    def is_readonly(self) -> bool:
        return bool(self.attributes & FILE_ATTRIBUTE_READONLY)

    @property
    def is_hidden(self) -> bool:
        return bool(self.attributes & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM))

    @property
    def is_reparse(self) -> bool:
        return bool(self.attributes & FILE_ATTRIBUTE_REPARSE_POINT)

    @property
    def is_cloud_only(self) -> bool:
        return bool(self.attributes & FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS)


# ----------------------------------------------------------- Win32 bindings

if os.name == "nt":
    import ctypes
    import winreg
    from ctypes import wintypes

    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class _BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("dwFileAttributes", wintypes.DWORD),
            ("ftCreationTime", wintypes.FILETIME),
            ("ftLastAccessTime", wintypes.FILETIME),
            ("ftLastWriteTime", wintypes.FILETIME),
            ("dwVolumeSerialNumber", wintypes.DWORD),
            ("nFileSizeHigh", wintypes.DWORD),
            ("nFileSizeLow", wintypes.DWORD),
            ("nNumberOfLinks", wintypes.DWORD),
            ("nFileIndexHigh", wintypes.DWORD),
            ("nFileIndexLow", wintypes.DWORD),
        ]

    class _SHFILEOPSTRUCTW(ctypes.Structure):
        # <shellapi.h> uses 1-byte packing on 32-bit Windows only.
        if ctypes.sizeof(ctypes.c_void_p) == 4:
            _pack_ = 1
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", ctypes.c_void_p),
            ("pTo", ctypes.c_void_p),
            ("fFlags", wintypes.WORD),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    class _SHQUERYRBINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("i64Size", ctypes.c_ulonglong),
            ("i64NumItems", ctypes.c_ulonglong),
        ]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    _k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    _k32.CreateFileW.restype = wintypes.HANDLE

    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.restype = wintypes.BOOL

    _k32.GetFinalPathNameByHandleW.argtypes = [
        wintypes.HANDLE,
        wintypes.LPWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
    ]
    _k32.GetFinalPathNameByHandleW.restype = wintypes.DWORD

    _k32.GetFileInformationByHandle.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_BY_HANDLE_FILE_INFORMATION),
    ]
    _k32.GetFileInformationByHandle.restype = wintypes.BOOL

    _k32.ReadFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    _k32.ReadFile.restype = wintypes.BOOL

    _k32.WriteFile.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    _k32.WriteFile.restype = wintypes.BOOL

    _k32.SetFilePointerEx.argtypes = [
        wintypes.HANDLE,
        wintypes.LARGE_INTEGER,
        ctypes.POINTER(wintypes.LARGE_INTEGER),
        wintypes.DWORD,
    ]
    _k32.SetFilePointerEx.restype = wintypes.BOOL

    _k32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    _k32.FlushFileBuffers.restype = wintypes.BOOL

    _k32.FindFirstFileNameW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPWSTR,
    ]
    _k32.FindFirstFileNameW.restype = wintypes.HANDLE

    _k32.FindNextFileNameW.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPWSTR,
    ]
    _k32.FindNextFileNameW.restype = wintypes.BOOL

    _k32.FindClose.argtypes = [wintypes.HANDLE]
    _k32.FindClose.restype = wintypes.BOOL

    _k32.ReplaceFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    _k32.ReplaceFileW.restype = wintypes.BOOL

    _k32.MoveFileExW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    _k32.MoveFileExW.restype = wintypes.BOOL

    _k32.CreateDirectoryW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p]
    _k32.CreateDirectoryW.restype = wintypes.BOOL

    _k32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    _k32.GetDriveTypeW.restype = wintypes.UINT

    _k32.GetVolumeNameForVolumeMountPointW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        wintypes.DWORD,
    ]
    _k32.GetVolumeNameForVolumeMountPointW.restype = wintypes.BOOL

    _shell32.SHFileOperationW.argtypes = [ctypes.POINTER(_SHFILEOPSTRUCTW)]
    _shell32.SHFileOperationW.restype = ctypes.c_int

    _shell32.SHQueryRecycleBinW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_SHQUERYRBINFO)]
    _shell32.SHQueryRecycleBinW.restype = ctypes.c_long

    def _win_error(code: int | None = None) -> OSError:
        err = ctypes.get_last_error() if code is None else code
        return ctypes.WinError(err)

else:
    INVALID_HANDLE_VALUE = -1


def _require_windows() -> None:
    if os.name != "nt":
        raise NotImplementedError("winfs is only supported on Windows")


def _win_path(path: str) -> str:
    """Add extended-length prefix only when needed so paths up to 1000 chars work."""
    if len(path) >= _LONG_PATH_THRESHOLD and not path.startswith("\\\\?\\"):
        return "\\\\?\\" + path.replace("/", "\\")
    return path


def _strip_final_prefix(raw: str) -> str:
    """Remove \\\\?\\ and reject UNC paths or volumes without a drive letter."""
    if raw[:8].upper() == "\\\\?\\UNC\\":
        raise NonLocalFinalPath("UNC paths are not supported")
    stripped = raw[4:] if raw.startswith("\\\\?\\") else raw
    if len(stripped) < 3 or not ("A" <= stripped[0].upper() <= "Z") or stripped[1:3] != ":\\":
        raise NonLocalFinalPath("final path has no local drive letter")
    return stripped


# ------------------------------------------------------------------- Handle


class Handle:
    """Owns a single Win32 HANDLE; always use in a ``with`` block or call ``close()``."""

    def __init__(self, raw: int) -> None:
        self._raw: int | None = raw

    @property
    def raw(self) -> int:
        if self._raw is None:
            raise ValueError("handle is closed")
        return self._raw

    @property
    def closed(self) -> bool:
        return self._raw is None

    def close(self) -> None:
        raw = self._raw
        if raw is not None:
            self._raw = None
            if os.name == "nt":
                _k32.CloseHandle(raw)

    def read(self, size: int) -> bytes:
        """Read up to ``size`` bytes from the current position of this handle."""
        _require_windows()
        if size <= 0:
            return b""
        raw_handle = self.raw
        chunks: list[bytes] = []
        remaining = size
        while remaining > 0:
            want = min(remaining, _IO_CHUNK_SIZE)
            buf = ctypes.create_string_buffer(want)
            got = wintypes.DWORD(0)
            if not _k32.ReadFile(raw_handle, buf, want, ctypes.byref(got), None):
                raise _win_error()
            if got.value == 0:
                break
            chunks.append(ctypes.string_at(buf, got.value))
            remaining -= got.value
        return b"".join(chunks)

    def write(self, data: bytes) -> int:
        """Write all bytes in ``data`` to this handle."""
        _require_windows()
        if not data:
            return 0
        raw_handle = self.raw
        view = memoryview(data)
        total = 0
        while total < len(view):
            chunk = bytes(view[total : total + _IO_CHUNK_SIZE])
            buf = ctypes.create_string_buffer(chunk, len(chunk))
            written = wintypes.DWORD(0)
            if not _k32.WriteFile(raw_handle, buf, len(chunk), ctypes.byref(written), None):
                raise _win_error()
            if written.value == 0:
                raise OSError("WriteFile wrote 0 bytes")
            total += written.value
        return total

    def seek(self, offset: int, whence: int = FILE_BEGIN) -> int:
        """Move the file pointer and return the new absolute byte offset."""
        _require_windows()
        new_pos = wintypes.LARGE_INTEGER(0)
        if not _k32.SetFilePointerEx(self.raw, wintypes.LARGE_INTEGER(offset), ctypes.byref(new_pos), whence):
            raise _win_error()
        return int(new_pos.value)

    def flush(self) -> None:
        """Flush buffered writes on this handle to disk."""
        _require_windows()
        if not _k32.FlushFileBuffers(self.raw):
            raise _win_error()

    def __enter__(self) -> Handle:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def __del__(self) -> None:
        if getattr(self, "_raw", None) is not None:
            try:
                self.close()
            except Exception:
                pass


# --------------------------------------------------------------- operations


def open_handle(
    path: str,
    access: int,
    share: int,
    disposition: int = OPEN_EXISTING,
    flags: int = 0,
) -> Handle:
    """Open a file or directory via ``CreateFileW``."""
    _require_windows()
    raw = _k32.CreateFileW(_win_path(path), access, share, None, disposition, flags, None)
    if not raw or raw == INVALID_HANDLE_VALUE:
        raise _win_error()
    return Handle(int(raw))


def final_path(handle: Handle) -> str:
    """Canonical drive-letter path of ``handle`` without ``\\\\?\\``; raises for UNC/unnamed volumes."""
    _require_windows()
    raw_handle = handle.raw
    size = 1024
    while True:
        buf = ctypes.create_unicode_buffer(size)
        n = _k32.GetFinalPathNameByHandleW(raw_handle, buf, size, _FILE_NAME_NORMALIZED | _VOLUME_NAME_DOS)
        if n == 0:
            raise _win_error()
        if n < size:
            return _strip_final_prefix(buf.value)
        size = n + 1


def file_info(handle: Handle) -> FileInfo:
    """Query attributes, size, mtime and link count directly from ``handle``."""
    _require_windows()
    info = _BY_HANDLE_FILE_INFORMATION()
    if not _k32.GetFileInformationByHandle(handle.raw, ctypes.byref(info)):
        raise _win_error()
    ticks = (info.ftLastWriteTime.dwHighDateTime << 32) | info.ftLastWriteTime.dwLowDateTime
    mtime_ns = 0 if ticks == 0 else (ticks - _FILETIME_EPOCH_DIFF) * 100
    return FileInfo(
        attributes=int(info.dwFileAttributes),
        size=(int(info.nFileSizeHigh) << 32) | int(info.nFileSizeLow),
        mtime_ns=int(mtime_ns),
        n_links=int(info.nNumberOfLinks),
        volume_serial=int(info.dwVolumeSerialNumber),
        file_index=(int(info.nFileIndexHigh) << 32) | int(info.nFileIndexLow),
    )


def _join_drive(drive: str, volume_rel: str) -> str:
    return f"{drive}{volume_rel}" if volume_rel.startswith("\\") else f"{drive}\\{volume_rel}"


def link_names(path: str) -> list[str]:
    """Return every hard-link path for ``path`` on its volume."""
    _require_windows()
    clean = path[4:] if path.startswith("\\\\?\\") else path
    if len(clean) < 3 or not ("A" <= clean[0].upper() <= "Z") or clean[1] != ":":
        raise ValueError("link_names requires a drive-letter path")
    drive = clean[:2]
    target = _win_path(clean.replace("/", "\\"))
    buf_size = 1024
    while True:
        buf = ctypes.create_unicode_buffer(buf_size)
        length = wintypes.DWORD(buf_size)
        find_h = _k32.FindFirstFileNameW(target, 0, ctypes.byref(length), buf)
        if find_h and find_h != INVALID_HANDLE_VALUE:
            break
        err = ctypes.get_last_error()
        if err == ERROR_MORE_DATA and buf_size < _MAX_LINK_BUF:
            buf_size = max(int(length.value) + 1, buf_size * 2)
            continue
        raise _win_error(err)
    names: list[str] = []
    try:
        names.append(_join_drive(drive, buf.value))
        while True:
            length = wintypes.DWORD(buf_size)
            if _k32.FindNextFileNameW(find_h, ctypes.byref(length), buf):
                names.append(_join_drive(drive, buf.value))
                continue
            err = ctypes.get_last_error()
            if err == ERROR_HANDLE_EOF:
                break
            if err == ERROR_MORE_DATA and buf_size < _MAX_LINK_BUF:
                buf_size = max(int(length.value) + 1, buf_size * 2)
                buf = ctypes.create_unicode_buffer(buf_size)
                continue
            raise _win_error(err)
    finally:
        _k32.FindClose(find_h)
    return names


def pin_folder(path: str) -> Handle:
    """Pin a directory against rename/replacement of itself or any ancestor while allowing writes inside."""
    _require_windows()
    handle = open_handle(
        path,
        FILE_LIST_DIRECTORY,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        OPEN_EXISTING,
        FILE_FLAG_BACKUP_SEMANTICS,
    )
    try:
        if not file_info(handle).is_dir:
            raise NotADirectoryError(path)
    except BaseException:
        handle.close()
        raise
    return handle


def replace_file(target: str, new: str, backup: str | None) -> None:
    """Atomically replace ``target`` with ``new``, moving the old file to ``backup``."""
    _require_windows()
    backup_arg = _win_path(backup) if backup is not None else None
    if not _k32.ReplaceFileW(_win_path(target), _win_path(new), backup_arg, 0, None, None):
        raise _win_error()


def move_new(source: str, target: str) -> None:
    """Move ``source`` to ``target`` without ever replacing an existing target."""
    _require_windows()
    if not _k32.MoveFileExW(_win_path(source), _win_path(target), 0):
        raise _win_error()


def create_dir(path: str) -> None:
    """Create a single directory level via ``CreateDirectoryW``."""
    _require_windows()
    if not _k32.CreateDirectoryW(_win_path(path), None):
        raise _win_error()


def _check_recycle_bin(path: str, size: int) -> None:
    """Verify the volume has an enabled Recycle Bin large enough for ``size`` bytes."""
    if size < 0:
        raise ValueError("size must be non-negative")
    drive_root = f"{path[0]}:\\"
    if _k32.GetDriveTypeW(drive_root) != _DRIVE_FIXED:
        raise NoRecycleBin("drive is not a fixed drive")
    vol_buf = ctypes.create_unicode_buffer(64)
    if not _k32.GetVolumeNameForVolumeMountPointW(drive_root, vol_buf, len(vol_buf)):
        raise NoRecycleBin("could not determine volume GUID")
    match = _VOLUME_GUID.search(vol_buf.value)
    if not match:
        raise NoRecycleBin("unexpected volume name format")
    guid = match.group(0)
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer",
        ) as pol:
            no_recycle, _ = winreg.QueryValueEx(pol, "NoRecycleFiles")
            if no_recycle:
                raise NoRecycleBin("recycle bin disabled by Explorer policy")
    except NoRecycleBin:
        raise
    except OSError:
        pass
    key_path = rf"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket\Volume\{guid}"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            nuke, nuke_type = winreg.QueryValueEx(key, "NukeOnDelete")
            max_mb, cap_type = winreg.QueryValueEx(key, "MaxCapacity")
    except OSError as e:
        raise NoRecycleBin("recycle bin registry settings are unavailable") from e
    if nuke_type != winreg.REG_DWORD or cap_type != winreg.REG_DWORD:
        raise NoRecycleBin("unexpected recycle bin registry value type")
    if nuke != 0:
        raise NoRecycleBin("recycle bin has NukeOnDelete enabled")
    if not isinstance(max_mb, int) or max_mb <= 0:
        raise NoRecycleBin("recycle bin MaxCapacity is unavailable")
    capacity = max_mb * 1024 * 1024
    # Margin: cluster rounding and the bin's own index files.
    if size + min(capacity // 10, _RECYCLE_MARGIN_BYTES) >= capacity:
        raise NoRecycleBin("item exceeds recycle bin MaxCapacity")


def path_units(path: str) -> int:
    """Length as Windows counts it (UTF-16 code units)."""
    return len(path.encode("utf-16-le", "surrogatepass")) // 2


def _bin_index_files(drive: str) -> set[str]:
    """Every ``$I`` file this user can see in the drive's Recycle Bin."""
    found: set[str] = set()
    base = f"{drive}:\\$Recycle.Bin"
    try:
        owners = os.listdir(base)
    except OSError:
        return found
    for owner in owners:
        folder = os.path.join(base, owner)
        try:
            names = os.listdir(folder)
        except OSError:  # another user's bin
            continue
        found.update(os.path.join(folder, n) for n in names if n[:2].upper() == "$I")
    return found


def bin_original_path(index_file: str) -> str | None:
    """The original path recorded in a ``$I`` file (versions 1 and 2)."""
    try:
        with open(index_file, "rb") as f:
            data = f.read(65_536)
    except OSError:
        return None
    version = int.from_bytes(data[:8], "little")
    if version == 2:
        raw = data[28 : 28 + 2 * int.from_bytes(data[24:28], "little")]
    elif version == 1:
        raw = data[24 : 24 + 520]
    else:
        return None
    return raw.decode("utf-16-le", "replace").split("\0", 1)[0]


def recycle(path: str, size: int) -> None:
    """Move ``path`` to the Recycle Bin, raising ``NoRecycleBin`` rather than deleting permanently."""
    _require_windows()
    if path.startswith("\\\\?\\") or path_units(path) >= RECYCLE_MAX_PATH:
        raise OSError(errno.ENAMETOOLONG, "SHFileOperationW does not support extended or long paths")
    if len(path) < 3 or not ("A" <= path[0].upper() <= "Z") or path[1:3] != ":\\":
        raise OSError(errno.EINVAL, "recycle requires a local drive-letter path")
    _check_recycle_bin(path, size)
    before = _bin_index_files(path[0])
    # Double-NUL-terminated buffer kept alive across SHFileOperationW.
    from_buf = ctypes.create_unicode_buffer(path + "\0")
    op = _SHFILEOPSTRUCTW(
        hwnd=None,
        wFunc=_FO_DELETE,
        pFrom=ctypes.addressof(from_buf),
        pTo=None,
        fFlags=_FOF_ALLOWUNDO | _FOF_NO_UI,
    )
    rc = _shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0:
        if rc in (ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND, ERROR_ACCESS_DENIED, ERROR_SHARING_VIOLATION):
            raise _win_error(rc)
        raise OSError(f"SHFileOperationW failed (0x{rc:x})")
    if op.fAnyOperationsAborted:
        raise OSError("SHFileOperationW aborted")
    # "Success" is also what a permanent delete returns: ask the bin itself.
    wanted = os.path.normcase(path)
    for index_file in _bin_index_files(path[0]) - before:
        original = bin_original_path(index_file)
        if original is not None and os.path.normcase(original) == wanted:
            return
    if os.path.lexists(path):
        raise OSError("SHFileOperationW left the item in place")
    raise RecycleUnconfirmed("item is gone and not in the Recycle Bin")


def recycle_bin_stats(drive_root: str) -> tuple[int, int]:
    """Return ``(size_bytes, item_count)`` in the Recycle Bin for ``drive_root`` (e.g. ``C:\\``)."""
    _require_windows()
    info = _SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(info)
    hr = _shell32.SHQueryRecycleBinW(drive_root, ctypes.byref(info))
    if hr != 0:
        code = hr & 0xFFFF if (hr & 0xFFFF0000) == 0x80070000 else hr
        raise _win_error(code)
    return int(info.i64Size), int(info.i64NumItems)
