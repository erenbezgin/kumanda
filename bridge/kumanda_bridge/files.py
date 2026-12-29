"""Blocking file operations (read side) and file-domain exception types.

Every disk access is validated through ``filepolicy.open_checked`` and reads
bytes/metadata from the checked handle itself. Server handlers call these
functions in worker threads via ``asyncio.to_thread``.
"""

from __future__ import annotations

import base64
import errno
import hashlib
import locale
import os
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any

from . import filepolicy
from . import winfs
from .config import PathNotAllowed
from .filepolicy import BLOCKED_OUTSIDE, Blocked, FileContext

# ------------------------------------------------------------- error codes

ERR_FEATURE_DISABLED = -32008
ERR_FILE_NOT_FOUND = -32009
ERR_FILE_CHANGED = -32010
ERR_FILE_BLOCKED = -32011
ERR_TOO_LARGE = -32012
ERR_NOT_TEXT = -32013
ERR_FILE_FAILED = -32014

# ------------------------------------------------------------------ limits

MAX_LIST_ENTRIES = 2000
MAX_STAT_ITEMS = 2001
MAX_EDIT_BYTES = filepolicy.DEFAULT_MAX_EDIT_BYTES
DEFAULT_MAX_TRANSFER_BYTES = filepolicy.DEFAULT_MAX_TRANSFER_BYTES
DEFAULT_CHUNK_BYTES = filepolicy.DEFAULT_CHUNK_BYTES

SEARCH_MAX_MATCHES = 200
SEARCH_MAX_FILES = 20_000
SEARCH_TIMEOUT_SECONDS = 10.0
SEARCH_MAX_CONTENT_BYTES = 1024 * 1024
SEARCH_PREVIEW_CHARS = 200
SEARCH_MAX_QUERY_CHARS = 200
SEARCH_SKIP_DIRS = frozenset({"node_modules", ".venv", "build", ".dart_tool", "__pycache__"})

_ALLOWED_CTRL_BYTES = frozenset({9, 10, 12, 13, 27})  # \t \n \f \r \x1b
_LINK_REPARSE_TAGS = frozenset({winfs.IO_REPARSE_TAG_SYMLINK, winfs.IO_REPARSE_TAG_MOUNT_POINT})
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


# -------------------------------------------------------------- exceptions


class FileError(Exception):
    """Base file-domain error carrying its JSON-RPC code and optional structured data."""

    code: int = ERR_FILE_FAILED

    def __init__(self, message: str, *, data: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.data = data


class FeatureDisabled(FileError):
    """Feature is turned off, transport is insecure, or the bridge is running elevated (-32008)."""

    code = ERR_FEATURE_DISABLED

    def __init__(self, feature: str, reason: str, message: str | None = None) -> None:
        self.feature = feature
        self.reason = reason
        default = {
            "switched_off": "Bu özellik kapalı; bilgisayardan açılmalı",
            "insecure_transport": "Bu işlem yalnızca güvenli yerel veya Tailscale bağlantısında çalışır",
            "elevated": "Köprü yönetici yetkisiyle çalışırken bu işlem kapalıdır",
        }.get(reason, "Bu özellik kullanılamıyor")
        super().__init__(message or default, data={"feature": feature, "reason": reason})


class FileNotFound(FileError):
    """File, folder or upload session does not exist (-32009)."""

    code = ERR_FILE_NOT_FOUND

    def __init__(self, message: str = "Dosya veya klasör bulunamadı") -> None:
        super().__init__(message)


class FileChanged(FileError):
    """Optimistic concurrency conflict or unexpected file state (-32010)."""

    code = ERR_FILE_CHANGED

    def __init__(
        self,
        reason: str,
        *,
        version: str | None = None,
        size: int | None = None,
        modified_at: str | None = None,
        message: str | None = None,
    ) -> None:
        self.reason = reason
        self.version = version
        self.size = size
        self.modified_at = modified_at
        data: dict[str, Any] = {"reason": reason}
        if version is not None:
            data["version"] = version
        if size is not None:
            data["size"] = size
        if modified_at is not None:
            data["modifiedAt"] = modified_at
        default = {
            "changed": "Dosya bilgisayarda değişti",
            "exists": "Bu adda bir dosya veya klasör zaten var",
            "gone": "Dosya artık yok",
        }.get(reason, "Dosya değişti")
        super().__init__(message or default, data=data)


class FileTooLarge(FileError):
    """File exceeds the edit or transfer limit (-32012)."""

    code = ERR_TOO_LARGE

    def __init__(self, size: int, max_size: int, message: str | None = None) -> None:
        self.size = size
        self.max_size = max_size
        super().__init__(message or "Dosya izin verilen boyuttan büyük", data={"size": size, "max": max_size})


class NotTextFile(FileError):
    """File appears to be binary and cannot be opened as text (-32013)."""

    code = ERR_NOT_TEXT

    def __init__(self, size: int, message: str | None = None) -> None:
        self.size = size
        super().__init__(message or "Bu dosya metin olarak açılamıyor", data={"size": size})


class FileOperationFailed(FileError):
    """An I/O, locking, encoding, offset, hash or Recycle Bin error occurred (-32014)."""

    code = ERR_FILE_FAILED

    def __init__(self, reason: str, message: str | None = None) -> None:
        self.reason = reason
        default = {
            "in_use": "Dosya başka bir program tarafından kullanılıyor",
            "read_only": "Dosya salt okunur",
            "access_denied": "Dosyaya erişim izni yok",
            "disk_full": "Diskte yeterli boş alan yok",
            "encoding": "Metin bu karakter kodlamasıyla kaydedilemiyor",
            "no_recycle_bin": "Geri Dönüşüm Kutusu kullanılamıyor; kalıcı silme yapılmadı",
            "bad_offset": "Geçersiz dosya konumu",
            "bad_hash": "Dosya doğrulaması başarısız",
            "busy": "Dosya işlemi meşgul",
            "io": "Dosya işlemi başarısız oldu",
        }.get(reason, "Dosya işlemi başarısız oldu")
        super().__init__(message or default, data={"reason": reason})


# ----------------------------------------------------------------- helpers


def format_mtime(mtime_ns: int) -> str:
    """Format Unix nanoseconds as UTC ISO 8601 with milliseconds."""
    dt = _EPOCH + timedelta(microseconds=mtime_ns // 1000)
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def stat_version(size: int, mtime_ns: int) -> str:
    """Opaque stat/download version token ``s:<size>:<mtime_ns>``."""
    return f"s:{size}:{mtime_ns}"


def hash_version(data: bytes) -> str:
    """Opaque read/write content version token ``h:<sha256>``."""
    return f"h:{hashlib.sha256(data).hexdigest()}"


def _map_os_error(exc: OSError) -> FileError:
    if isinstance(exc, winfs.NoRecycleBin):
        return FileOperationFailed("no_recycle_bin")
    winerror = getattr(exc, "winerror", None)
    if winerror in (winfs.ERROR_FILE_NOT_FOUND, winfs.ERROR_PATH_NOT_FOUND) or isinstance(exc, FileNotFoundError):
        return FileNotFound()
    if winerror in (winfs.ERROR_SHARING_VIOLATION, winfs.ERROR_LOCK_VIOLATION):
        return FileOperationFailed("in_use")
    if winerror == winfs.ERROR_ACCESS_DENIED or isinstance(exc, PermissionError):
        return FileOperationFailed("access_denied")
    if winerror in (winfs.ERROR_DISK_FULL, winfs.ERROR_HANDLE_DISK_FULL) or exc.errno == errno.ENOSPC:
        return FileOperationFailed("disk_full")
    return FileOperationFailed("io")


def _open_read(path: object, ctx: FileContext) -> filepolicy.CheckedFile:
    try:
        return filepolicy.open_checked(path, ctx, write=False)
    except (PathNotAllowed, Blocked):
        raise
    except OSError as e:
        raise _map_os_error(e) from e


def _entry_is_link(entry: os.DirEntry[str], lstat: os.stat_result) -> bool:
    if entry.is_symlink():
        return True
    reparse_tag = getattr(lstat, "st_reparse_tag", 0)
    return reparse_tag in _LINK_REPARSE_TAGS


def _entry_is_hidden(name: str, attrs: int) -> bool:
    return name.startswith(".") or bool(attrs & (winfs.FILE_ATTRIBUTE_HIDDEN | winfs.FILE_ATTRIBUTE_SYSTEM))


def _folder_name(path: str) -> str:
    return os.path.basename(path.rstrip("\\/")) or path


def _count_items(folder: str, limit: int = MAX_STAT_ITEMS) -> int:
    """Recursively count directory entries up to ``limit`` without following links."""
    count = 0
    stack = [folder]
    while stack and count < limit:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    count += 1
                    if count >= limit:
                        return limit
                    try:
                        lstat = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    attrs = getattr(lstat, "st_file_attributes", 0)
                    if not _entry_is_link(entry, lstat) and bool(attrs & winfs.FILE_ATTRIBUTE_DIRECTORY):
                        stack.append(entry.path)
        except OSError:
            continue
    return count


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


# --------------------------------------------------------------- list_dir


def _list_roots(ctx: FileContext) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    for root in ctx.resolved_roots:
        blocked: str | None = None
        modified_at: str | None = None
        hidden = False
        try:
            filepolicy.judge(root, ctx.resolved_roots, ctx.protected, write=False)
        except PathNotAllowed:
            blocked = BLOCKED_OUTSIDE
        except Blocked as e:
            blocked = e.reason
        if blocked is None:
            try:
                st = os.stat(root)
                modified_at = format_mtime(st.st_mtime_ns)
                attrs = getattr(st, "st_file_attributes", 0)
                hidden = _entry_is_hidden(_folder_name(root), attrs)
            except OSError:
                pass
        entries.append(
            {
                "name": _folder_name(root),
                "path": root,
                "type": "folder",
                "size": None,
                "modifiedAt": modified_at,
                "hidden": hidden,
                "link": False,
                "blocked": blocked,
            }
        )
    return {"path": None, "parent": None, "entries": entries, "truncated": False}


def _describe_child(entry: os.DirEntry[str], parent_final: str, ctx: FileContext) -> dict[str, Any] | None:
    try:
        lstat = entry.stat(follow_symlinks=False)
    except OSError:
        return None
    name = entry.name
    child_path = os.path.join(parent_final, name)
    attrs = getattr(lstat, "st_file_attributes", 0)
    is_hidden = _entry_is_hidden(name, attrs)
    is_link = _entry_is_link(entry, lstat)
    is_dir = bool(attrs & winfs.FILE_ATTRIBUTE_DIRECTORY)
    blocked: str | None = None
    size: int | None = None
    modified_at: str | None = None

    if is_link:
        try:
            with filepolicy.open_checked(
                child_path,
                ctx,
                write=False,
                access=winfs.FILE_READ_ATTRIBUTES,
            ) as checked:
                is_dir = checked.is_dir
                size = None if is_dir else checked.size
                modified_at = format_mtime(checked.mtime_ns)
        except PathNotAllowed:
            blocked = BLOCKED_OUTSIDE
        except Blocked as e:
            blocked = e.reason
        except FileNotFoundError:
            # Broken link whose target stays inside allowed_roots.
            modified_at = format_mtime(lstat.st_mtime_ns)
        except OSError:
            modified_at = format_mtime(lstat.st_mtime_ns)
    else:
        try:
            filepolicy.judge(child_path, ctx.resolved_roots, ctx.protected, write=False)
        except PathNotAllowed:
            blocked = BLOCKED_OUTSIDE
        except Blocked as e:
            blocked = e.reason
        else:
            size = None if is_dir else int(lstat.st_size)
            modified_at = format_mtime(lstat.st_mtime_ns)

    if blocked is not None:
        size = None
        modified_at = None

    return {
        "name": name,
        "path": child_path,
        "type": "folder" if is_dir else "file",
        "size": size,
        "modifiedAt": modified_at,
        "hidden": is_hidden,
        "link": is_link,
        "blocked": blocked,
    }


def list_dir(ctx: FileContext, path: object) -> dict[str, Any]:
    """List the allowed roots (``path is None``) or the entries of one directory."""
    if path is None:
        return _list_roots(ctx)
    with _open_read(path, ctx) as checked:
        if not checked.is_dir:
            raise FileOperationFailed("io", "Dosya klasör olarak listelenemez")
        final = checked.final
        entries: list[dict[str, Any]] = []
        try:
            with os.scandir(final) as it:
                for entry in it:
                    described = _describe_child(entry, final, ctx)
                    if described is not None:
                        entries.append(described)
        except OSError as e:
            raise _map_os_error(e) from e

    entries.sort(key=lambda item: (0 if item["type"] == "folder" else 1, item["name"].casefold()))
    truncated = len(entries) > MAX_LIST_ENTRIES
    parent_dir = os.path.dirname(final)
    at_root = parent_dir == final or not filepolicy.is_inside_roots(parent_dir, ctx.resolved_roots)
    return {
        "path": final,
        "parent": None if at_root else parent_dir,
        "entries": entries[:MAX_LIST_ENTRIES],
        "truncated": truncated,
    }


# -------------------------------------------------------------------- stat


def stat(ctx: FileContext, path: object) -> dict[str, Any]:
    """Return metadata for a file or folder (folders include recursive item count up to 2001)."""
    with _open_read(path, ctx) as checked:
        if checked.is_dir:
            items = _count_items(checked.final, limit=MAX_STAT_ITEMS)
            return {
                "path": checked.final,
                "type": "folder",
                "size": None,
                "modifiedAt": format_mtime(checked.mtime_ns),
                "version": None,
                "items": items,
            }
        return {
            "path": checked.final,
            "type": "file",
            "size": checked.size,
            "modifiedAt": format_mtime(checked.mtime_ns),
            "version": stat_version(checked.size, checked.mtime_ns),
        }


# --------------------------------------------------------------- read_text


def read_text(ctx: FileContext, path: object) -> dict[str, Any]:
    """Read a text file up to ``ctx.max_edit_bytes`` from its checked handle."""
    with _open_read(path, ctx) as checked:
        if checked.is_dir:
            raise FileOperationFailed("io", "Klasör metin olarak okunamaz")
        if checked.size > ctx.max_edit_bytes:
            raise FileTooLarge(checked.size, ctx.max_edit_bytes)
        try:
            raw = checked.handle.read(ctx.max_edit_bytes + 1)
        except OSError as e:
            raise _map_os_error(e) from e
        if len(raw) > ctx.max_edit_bytes:
            raise FileTooLarge(len(raw), ctx.max_edit_bytes)
        final = checked.final

    size = len(raw)
    version = hash_version(raw)
    # Lazy import: textcodec is implemented independently.
    from . import textcodec

    decoded = textcodec.decode(raw)
    if decoded is None:
        raise NotTextFile(size)
    return {
        "path": final,
        "text": decoded.text,
        "encoding": decoded.encoding,
        "eol": decoded.eol,
        "editable": decoded.editable,
        "size": size,
        "version": version,
    }


# -------------------------------------------------------------- read_chunk


def read_chunk(
    ctx: FileContext,
    path: object,
    offset: object,
    length: object = None,
    version: object = None,
) -> dict[str, Any]:
    """Read one base64-encoded download chunk, detecting concurrent modifications via ``s:`` version."""
    if not _is_int(offset):
        raise ValueError("offset bir tam sayı olmalı")
    assert isinstance(offset, int)
    if offset < 0:
        raise FileOperationFailed("bad_offset")

    if length is None:
        want = ctx.chunk_bytes
    else:
        if not _is_int(length):
            raise ValueError("length bir tam sayı olmalı")
        assert isinstance(length, int)
        if length < 1 or length > ctx.chunk_bytes:
            raise ValueError(f"length 1 ile {ctx.chunk_bytes} arasında olmalı")
        want = length

    if version is not None and not isinstance(version, str):
        raise ValueError("version bir metin olmalı")
    if offset > 0 and not version:
        raise ValueError("offset > 0 iken version zorunludur")

    with _open_read(path, ctx) as checked:
        if checked.is_dir:
            raise FileOperationFailed("io", "Klasör indirilemez")
        if checked.size > ctx.max_transfer_bytes:
            raise FileTooLarge(checked.size, ctx.max_transfer_bytes)

        current_version = stat_version(checked.size, checked.mtime_ns)
        if version is not None and version != current_version:
            raise FileChanged(
                "changed",
                version=current_version,
                size=checked.size,
                modified_at=format_mtime(checked.mtime_ns),
            )
        if offset > checked.size:
            raise FileOperationFailed("bad_offset")

        try:
            if offset > 0:
                checked.handle.seek(offset)
            raw = checked.handle.read(want)
            after = winfs.file_info(checked.handle)
        except OSError as e:
            raise _map_os_error(e) from e

        after_version = stat_version(after.size, after.mtime_ns)
        if after_version != current_version:
            raise FileChanged(
                "changed",
                version=after_version,
                size=after.size,
                modified_at=format_mtime(after.mtime_ns),
            )
        size = checked.size

    return {
        "data": base64.b64encode(raw).decode("ascii"),
        "offset": offset,
        "size": size,
        "version": current_version,
        "eof": offset + len(raw) >= size,
    }


# ------------------------------------------------------------------ search


def _decode_for_search(raw: bytes) -> str | None:
    """Decode text bytes for content search, returning None for binary content."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            return None
    if b"\x00" in raw:
        return None
    if raw:
        ctrl = sum(1 for b in raw if b < 0x20 and b not in _ALLOWED_CTRL_BYTES)
        if ctrl * 100 > len(raw):
            return None
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        encoding = locale.getpreferredencoding(False) or "cp1254"
        return raw.decode(encoding, errors="replace")


def _make_preview(line: str, match_index: int, limit: int = SEARCH_PREVIEW_CHARS) -> str:
    if len(line) <= limit:
        return line
    max_start = max(0, len(line) - limit)
    start = min(max(0, match_index - limit // 4), max_start)
    return line[start : start + limit]


def search(
    ctx: FileContext,
    path: object,
    query: object,
    where: object,
    case_sensitive: bool = False,
    cancel: threading.Event | None = None,
) -> dict[str, Any]:
    """Literal name or content search under ``path`` with strict limits, skips and cancellation."""
    if not isinstance(query, str) or not (1 <= len(query) <= SEARCH_MAX_QUERY_CHARS):
        raise ValueError(f"query 1 ile {SEARCH_MAX_QUERY_CHARS} karakter arasında olmalı")
    if where not in ("name", "content"):
        raise ValueError("where 'name' veya 'content' olmalı")
    if not isinstance(case_sensitive, bool):
        raise ValueError("caseSensitive true veya false olmalı")
    cancel_event = cancel if cancel is not None else threading.Event()

    with _open_read(path, ctx) as checked:
        if not checked.is_dir:
            raise ValueError("Arama yolu bir klasör olmalı")
        start_dir = checked.final

    needle = query if case_sensitive else query.casefold()
    deadline = time.monotonic() + SEARCH_TIMEOUT_SECONDS
    matches: list[dict[str, Any]] = []
    files_seen = 0
    truncated = False
    reason: str | None = None
    queue: deque[str] = deque([start_dir])

    def check_stop() -> str | None:
        if cancel_event.is_set():
            return "cancelled"
        if time.monotonic() >= deadline:
            return "timeout"
        return None

    while queue and not truncated:
        stop_reason = check_stop()
        if stop_reason is not None:
            truncated, reason = True, stop_reason
            break
        current = queue.popleft()
        try:
            with os.scandir(current) as it:
                entries = sorted(it, key=lambda e: e.name.casefold())
        except OSError:
            continue

        for entry in entries:
            stop_reason = check_stop()
            if stop_reason is not None:
                truncated, reason = True, stop_reason
                break
            try:
                lstat = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            attrs = getattr(lstat, "st_file_attributes", 0)
            # Never follow symlinks or junctions during search.
            if _entry_is_link(entry, lstat):
                continue

            child_path = os.path.join(current, entry.name)
            try:
                filepolicy.judge(child_path, ctx.resolved_roots, ctx.protected, write=False)
            except (PathNotAllowed, Blocked):
                continue

            is_dir = bool(attrs & winfs.FILE_ATTRIBUTE_DIRECTORY)
            if is_dir:
                if entry.name.lower() in SEARCH_SKIP_DIRS:
                    continue
                if where == "name":
                    hay = entry.name if case_sensitive else entry.name.casefold()
                    if needle in hay:
                        if len(matches) >= SEARCH_MAX_MATCHES:
                            truncated, reason = True, "max_matches"
                            break
                        matches.append({"path": child_path})
                queue.append(child_path)
                continue

            # Skip cloud-only placeholders without hydrating them.
            if attrs & winfs.FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS:
                continue

            files_seen += 1
            if files_seen > SEARCH_MAX_FILES:
                truncated, reason = True, "max_files"
                break

            if where == "name":
                hay = entry.name if case_sensitive else entry.name.casefold()
                if needle in hay:
                    if len(matches) >= SEARCH_MAX_MATCHES:
                        truncated, reason = True, "max_matches"
                        break
                    matches.append({"path": child_path})
                continue

            # Content search: skip oversized files before opening.
            if lstat.st_size > SEARCH_MAX_CONTENT_BYTES:
                continue
            try:
                with filepolicy.open_checked(child_path, ctx, write=False) as file_h:
                    if file_h.is_dir or file_h.size > SEARCH_MAX_CONTENT_BYTES:
                        continue
                    raw = file_h.handle.read(SEARCH_MAX_CONTENT_BYTES + 1)
            except (PathNotAllowed, Blocked, OSError):
                continue
            if len(raw) > SEARCH_MAX_CONTENT_BYTES:
                continue
            text = _decode_for_search(raw)
            if text is None:
                continue
            for lineno, line in enumerate(text.splitlines(), 1):
                if (lineno & 0xFF) == 0:
                    stop_reason = check_stop()
                    if stop_reason is not None:
                        truncated, reason = True, stop_reason
                        break
                hay = line if case_sensitive else line.casefold()
                idx = hay.find(needle)
                if idx != -1:
                    if len(matches) >= SEARCH_MAX_MATCHES:
                        truncated, reason = True, "max_matches"
                        break
                    matches.append(
                        {
                            "path": child_path,
                            "line": lineno,
                            "preview": _make_preview(line, idx),
                        }
                    )
            if truncated:
                break

    result: dict[str, Any] = {"matches": matches, "truncated": truncated}
    if reason is not None:
        result["reason"] = reason
    return result
