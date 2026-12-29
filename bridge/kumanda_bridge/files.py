"""Blocking file operations (read and write sides) and file-domain exception types.

Every disk access is validated through ``filepolicy.open_checked`` (and pinned
parents + re-judged handles on writes). Server handlers call these functions in
worker threads via ``asyncio.to_thread`` and enforce the ``files_write`` switch.
"""

from __future__ import annotations

import base64
import binascii
import errno
import hashlib
import locale
import logging
import os
import secrets
import stat as stat_mod
import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import filepolicy
from . import winfs
from .config import PathNotAllowed
from .filepolicy import BLOCKED_OUTSIDE, Blocked, FileContext

log = logging.getLogger(__name__)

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
MAX_DELETE_ITEMS = 2000
MAX_UPLOADS_PER_CONNECTION = 2
MAX_EDIT_BYTES = filepolicy.DEFAULT_MAX_EDIT_BYTES
DEFAULT_MAX_TRANSFER_BYTES = filepolicy.DEFAULT_MAX_TRANSFER_BYTES
DEFAULT_CHUNK_BYTES = filepolicy.DEFAULT_CHUNK_BYTES

_STREAM_CHUNK_BYTES = 65_536
_LONG_PATH_THRESHOLD = 248
_TEMP_PREFIX = ".kumanda-"
_UPLOAD_FILE_PREFIX = "up_"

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
    if isinstance(exc, winfs.RecycleUnconfirmed):
        return FileOperationFailed(
            "not_in_bin",
            "Öğe silindi ama Geri Dönüşüm Kutusu'nda bulunamadı; kalıcı olarak silinmiş olabilir",
        )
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


def _count_items(folder: str, ctx: FileContext, limit: int = MAX_STAT_ITEMS) -> int:
    """Recursively count directory entries up to ``limit`` without following links."""
    count = 0
    stack = [folder]
    while stack and count < limit:
        current = stack.pop()
        try:
            found = _scan_pinned(current, ctx)
        except (OSError, PathNotAllowed, Blocked, FileChanged):
            continue
        for entry in found:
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


def _scan_pinned(folder: str, ctx: FileContext) -> list[os.DirEntry[str]]:
    """List ``folder`` while it cannot be renamed or swapped, after re-judging where it really is.

    Entry type and size come with the listing itself, so nothing is read later.
    """
    with winfs.pin_folder(folder) as pin:
        final = winfs.final_path(pin)
        filepolicy.judge(final, ctx.resolved_roots, ctx.protected, write=False)
        if os.path.normcase(final) != os.path.normcase(folder):
            raise FileChanged("changed")
        with os.scandir(folder) as it:
            return list(it)


def _listing_key(entry: os.DirEntry[str]) -> tuple[int, str]:
    try:
        attrs = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)
    except OSError:
        attrs = 0
    return (0 if attrs & winfs.FILE_ATTRIBUTE_DIRECTORY else 1, entry.name.casefold())


def list_dir(ctx: FileContext, path: object) -> dict[str, Any]:
    """List the allowed roots (``path is None``) or the entries of one directory."""
    if path is None:
        return _list_roots(ctx)
    with _open_read(path, ctx) as checked:
        if not checked.is_dir:
            raise FileOperationFailed("io", "Dosya klasör olarak listelenemez")
        final = checked.final
        try:
            found = _scan_pinned(final, ctx)
        except OSError as e:
            raise _map_os_error(e) from e

    # Cut before the per-entry work: judging and opening links is what costs.
    found.sort(key=_listing_key)
    truncated = len(found) > MAX_LIST_ENTRIES
    entries = [d for e in found[:MAX_LIST_ENTRIES] if (d := _describe_child(e, final, ctx)) is not None]
    entries.sort(key=lambda item: (0 if item["type"] == "folder" else 1, item["name"].casefold()))
    parent_dir = os.path.dirname(final)
    at_root = parent_dir == final or not filepolicy.is_inside_roots(parent_dir, ctx.resolved_roots)
    return {
        "path": final,
        "parent": None if at_root else parent_dir,
        "entries": entries,
        "truncated": truncated,
    }


# -------------------------------------------------------------------- stat


def stat(ctx: FileContext, path: object) -> dict[str, Any]:
    """Return metadata for a file or folder (folders include recursive item count up to 2001)."""
    with _open_read(path, ctx) as checked:
        if checked.is_dir:
            items = _count_items(checked.final, ctx, limit=MAX_STAT_ITEMS)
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
            entries = sorted(_scan_pinned(current, ctx), key=lambda e: e.name.casefold())
        except (OSError, PathNotAllowed, Blocked, FileChanged):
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


# ----------------------------------------------------------- write helpers


def _fs_path(path: str | os.PathLike[str]) -> str:
    """Add the Win32 extended-length prefix only when needed for long paths."""
    text = os.fspath(path)
    if os.name == "nt" and len(text) >= _LONG_PATH_THRESHOLD and not text.startswith("\\\\?\\"):
        return "\\\\?\\" + text.replace("/", "\\")
    return text


def _unlink_quiet(path: str | os.PathLike[str]) -> None:
    """Remove a temporary, backup or staging file, ignoring missing files."""
    for attempt in range(4):
        try:
            os.unlink(_fs_path(path))
            return
        except FileNotFoundError:
            return
        except OSError as e:
            if attempt == 3:
                log.warning("Geçici dosya silinemedi: %s (%s)", os.fspath(path), e)
                return
            time.sleep(0.05 * (attempt + 1))  # an antivirus or indexer may hold it briefly


def _check_lexical_root(path: object, ctx: FileContext) -> str:
    """Validate path syntax and lexical root containment with zero disk I/O."""
    checked_path = filepolicy.check_syntax(path)
    if not ctx.roots:
        raise PathNotAllowed("İzinli klasör (allowed_roots) tanımlı değil")
    if not (
        filepolicy.is_inside_roots(checked_path, ctx.roots)
        or filepolicy.is_inside_roots(checked_path, ctx.resolved_roots)
    ):
        raise PathNotAllowed("Yol izinli klasörlerin dışında")
    return checked_path


def _open_write_checked(
    path: object,
    ctx: FileContext,
    *,
    access: int = winfs.FILE_READ_ATTRIBUTES,
) -> filepolicy.CheckedFile:
    try:
        return filepolicy.open_checked(path, ctx, write=True, access=access)
    except (PathNotAllowed, Blocked):
        raise
    except OSError as e:
        raise _map_os_error(e) from e


@contextmanager
def _pin_and_judge(
    parent_path: str,
    ctx: FileContext,
    *,
    write: bool = True,
    missing_as_gone: bool = False,
) -> Iterator[tuple[winfs.Handle, str]]:
    """Pin ``parent_path`` against rename/swap and re-judge the pin's own final path."""
    try:
        pin = winfs.pin_folder(parent_path)
    except (PathNotAllowed, Blocked, FileError):
        raise
    except FileNotFoundError as e:
        raise (FileChanged("gone") if missing_as_gone else FileNotFound()) from e
    except OSError as e:
        raise _map_os_error(e) from e

    try:
        try:
            pinned_final = winfs.final_path(pin)
        except winfs.NonLocalFinalPath as e:
            raise PathNotAllowed("Ağ paylaşımı veya sürücü harfi olmayan yol engellendi") from e
        except OSError as e:
            raise _map_os_error(e) from e
        filepolicy.judge(pinned_final, ctx.resolved_roots, ctx.protected, write=write)
        yield pin, pinned_final
    finally:
        pin.close()


def _temp_name(parent: str, suffix: str) -> str:
    return os.path.join(parent, f"{_TEMP_PREFIX}{secrets.token_hex(12)}{suffix}")


def _choose_backup_path(parent: str) -> str:
    for _ in range(8):
        candidate = _temp_name(parent, ".bak")
        if not os.path.lexists(_fs_path(candidate)):
            return candidate
    return _temp_name(parent, ".bak")


def _validate_write_data(data: object, max_bytes: int) -> bytes | Path:
    if isinstance(data, (bytes, bytearray)):
        raw = bytes(data)
        if len(raw) > max_bytes:
            raise FileTooLarge(len(raw), max_bytes)
        return raw
    if isinstance(data, Path):
        try:
            st = os.stat(_fs_path(data))
        except OSError as e:
            raise _map_os_error(e) from e
        if not stat_mod.S_ISREG(st.st_mode):
            raise FileOperationFailed("io", "Kaynak dosya okunamadı")
        if st.st_size > max_bytes:
            raise FileTooLarge(st.st_size, max_bytes)
        return data
    raise ValueError("data bytes veya Path olmalı")


def _write_temp_file(parent: str, data: bytes | Path, max_bytes: int) -> tuple[str, int, str]:
    """Create a ``CREATE_NEW`` temp file in ``parent``, stream ``data``, flush and close.

    Returns ``(temp_path, size_bytes, "h:<sha256>")``. Always closes the handle
    and deletes the temp file on any error.
    """
    handle: winfs.Handle | None = None
    temp_path = ""
    for _ in range(8):
        candidate = _temp_name(parent, ".tmp")
        try:
            handle = winfs.open_handle(
                candidate,
                winfs.GENERIC_WRITE,
                0,
                winfs.CREATE_NEW,
                winfs.FILE_FLAG_SEQUENTIAL_SCAN,
            )
            temp_path = candidate
            break
        except FileExistsError:
            continue
        except OSError as e:
            if getattr(e, "winerror", None) in (80, winfs.ERROR_ALREADY_EXISTS):
                continue
            raise _map_os_error(e) from e
    if handle is None:
        raise FileOperationFailed("io", "Geçici dosya oluşturulamadı")

    hasher = hashlib.sha256()
    written = 0
    try:
        try:
            if isinstance(data, (bytes, bytearray)):
                raw = bytes(data)
                if len(raw) > max_bytes:
                    raise FileTooLarge(len(raw), max_bytes)
                if raw:
                    handle.write(raw)
                    hasher.update(raw)
                    written = len(raw)
            else:
                with open(_fs_path(data), "rb") as src:
                    while True:
                        chunk = src.read(_STREAM_CHUNK_BYTES)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > max_bytes:
                            raise FileTooLarge(written, max_bytes)
                        handle.write(chunk)
                        hasher.update(chunk)
            handle.flush()
        finally:
            handle.close()
    except FileError:
        _unlink_quiet(temp_path)
        raise
    except OSError as e:
        _unlink_quiet(temp_path)
        raise _map_os_error(e) from e
    except BaseException:
        _unlink_quiet(temp_path)
        raise

    return temp_path, written, f"h:{hasher.hexdigest()}"


def _hash_handle(handle: winfs.Handle) -> str:
    """Stream-hash an open handle from byte 0 without loading the file into memory."""
    handle.seek(0)
    hasher = hashlib.sha256()
    while True:
        chunk = handle.read(_STREAM_CHUNK_BYTES)
        if not chunk:
            break
        hasher.update(chunk)
    return f"h:{hasher.hexdigest()}"


def _compute_handle_version(handle: winfs.Handle, info: winfs.FileInfo, expected_version: str) -> str:
    """Recompute whichever version kind (``s:`` or ``h:``) the caller supplied."""
    if expected_version.startswith("s:"):
        return stat_version(info.size, info.mtime_ns)
    return _hash_handle(handle)


def _check_hard_links(final_path_str: str, info: winfs.FileInfo, ctx: FileContext, *, write: bool) -> None:
    if not info.is_dir and info.n_links > 1:
        for name in winfs.link_names(final_path_str):
            try:
                filepolicy.judge(name, ctx.resolved_roots, ctx.protected, write=write)
            except (PathNotAllowed, Blocked) as e:
                raise Blocked(filepolicy.BLOCKED_HARD_LINK) from e


def _restore_after_partial_replace(target: str, backup_path: str) -> None:
    """Restore ``target`` from ``backup_path`` after ReplaceFileW error 1176/1177."""
    if not os.path.lexists(_fs_path(backup_path)):
        return
    try:
        winfs.move_new(backup_path, target)
    except OSError:
        log.error(
            "ReplaceFileW başarısız oldu ve yedek dosya geri yüklenemedi; korundu: %s",
            backup_path,
        )


def _conflict_after_restore(target: str, base_version: str, ctx: FileContext) -> FileChanged:
    """Build a -32010 conflict error carrying the restored file's current version when available."""
    access = winfs.FILE_READ_ATTRIBUTES if base_version.startswith("s:") else winfs.GENERIC_READ
    try:
        with filepolicy.open_checked(target, ctx, write=True, access=access) as checked:
            if not checked.is_dir:
                info = winfs.file_info(checked.handle)
                ver = _compute_handle_version(checked.handle, info, base_version)
                return FileChanged(
                    "changed",
                    version=ver,
                    size=info.size,
                    modified_at=format_mtime(info.mtime_ns),
                )
    except Exception:
        pass
    return FileChanged("changed")


def _exists_conflict(target: str, ctx: FileContext) -> FileChanged:
    """Build a -32010 ``exists`` error, re-raising policy errors if a blocked/escaping entry appeared."""
    try:
        with filepolicy.open_checked(target, ctx, write=True, access=winfs.FILE_READ_ATTRIBUTES) as checked:
            if not checked.is_dir:
                return FileChanged(
                    "exists",
                    version=stat_version(checked.size, checked.mtime_ns),
                    size=checked.size,
                    modified_at=format_mtime(checked.mtime_ns),
                )
    except (PathNotAllowed, Blocked):
        raise
    except Exception:
        pass
    return FileChanged("exists")


# ------------------------------------------------------------- write_bytes


def _create_new_file(ctx: FileContext, checked_path: str, data: bytes | Path) -> dict[str, Any]:
    if checked_path.endswith(("\\", "/")):
        with _open_write_checked(checked_path, ctx, access=winfs.FILE_READ_ATTRIBUTES):
            raise FileOperationFailed("io", "Klasör üzerine dosya yazılamaz")

    # Verify policy and reject already-existing targets (including escaping links or hard links).
    try:
        with filepolicy.open_checked(
            checked_path,
            ctx,
            write=True,
            access=winfs.FILE_READ_ATTRIBUTES,
        ) as existing:
            if existing.is_dir:
                raise FileChanged("exists")
            raise FileChanged(
                "exists",
                version=stat_version(existing.size, existing.mtime_ns),
                size=existing.size,
                modified_at=format_mtime(existing.mtime_ns),
            )
    except (PathNotAllowed, Blocked, FileError):
        raise
    except FileNotFoundError:
        pass
    except OSError as e:
        raise _map_os_error(e) from e

    raw_parent, leaf = os.path.split(checked_path)
    if not leaf:
        raise FileOperationFailed("io", "Geçersiz dosya yolu")
    if not (
        filepolicy.is_inside_roots(raw_parent, ctx.roots)
        or filepolicy.is_inside_roots(raw_parent, ctx.resolved_roots)
    ):
        raise FileOperationFailed("io", "Kök klasör üzerine dosya oluşturulamaz")

    with _open_write_checked(raw_parent, ctx, access=winfs.FILE_READ_ATTRIBUTES) as parent_checked:
        if not parent_checked.is_dir:
            raise FileOperationFailed("io", "Üst yol bir klasör değil")
        parent_final = parent_checked.final

    temp_path: str | None = None
    with _pin_and_judge(parent_final, ctx, write=True) as (_pin, pinned_parent):
        target = os.path.join(pinned_parent, leaf)
        filepolicy.judge(target, ctx.resolved_roots, ctx.protected, write=True)
        temp_path, written_size, new_version = _write_temp_file(
            pinned_parent,
            data,
            ctx.max_transfer_bytes,
        )
        try:
            try:
                winfs.move_new(temp_path, target)
            except FileExistsError as e:
                raise _exists_conflict(target, ctx) from e
            except OSError as e:
                if getattr(e, "winerror", None) == winfs.ERROR_ALREADY_EXISTS:
                    raise _exists_conflict(target, ctx) from e
                raise _map_os_error(e) from e
            temp_path = None
        finally:
            if temp_path is not None:
                _unlink_quiet(temp_path)

    return {"path": target, "size": written_size, "version": new_version}


def _replace_existing_file(
    ctx: FileContext,
    checked_path: str,
    data: bytes | Path,
    base_version: str,
    require_hash: bool = False,
) -> dict[str, Any]:
    # Step 0: open_checked resolves links so a link's target is edited, not the link itself.
    try:
        with filepolicy.open_checked(
            checked_path,
            ctx,
            write=True,
            access=winfs.FILE_READ_ATTRIBUTES,
        ) as initial:
            if initial.is_dir:
                raise FileOperationFailed("io", "Klasör üzerine dosya yazılamaz")
            final_target = initial.final
    except (PathNotAllowed, Blocked, FileError):
        raise
    except FileNotFoundError as e:
        raise FileChanged("gone") from e
    except OSError as e:
        raise _map_os_error(e) from e

    final_parent, leaf = os.path.split(final_target)
    if not leaf:
        raise FileOperationFailed("io", "Geçersiz dosya yolu")

    temp_path: str | None = None
    with _pin_and_judge(final_parent, ctx, write=True, missing_as_gone=True) as (_pin, pinned_parent):
        target = os.path.join(pinned_parent, leaf)
        filepolicy.judge(target, ctx.resolved_roots, ctx.protected, write=True)

        # Step 1: create temp file with CREATE_NEW, write/stream, FlushFileBuffers, close.
        temp_path, written_size, new_version = _write_temp_file(
            pinned_parent,
            data,
            ctx.max_transfer_bytes,
        )
        try:
            # Step 2: open target for reading with READ|DELETE sharing and NO WRITE.
            try:
                held = winfs.open_handle(
                    target,
                    winfs.GENERIC_READ,
                    winfs.FILE_SHARE_READ | winfs.FILE_SHARE_DELETE,
                    winfs.OPEN_EXISTING,
                    winfs.FILE_FLAG_BACKUP_SEMANTICS | winfs.FILE_FLAG_SEQUENTIAL_SCAN,
                )
            except FileNotFoundError as e:
                raise FileChanged("gone") from e
            except OSError as e:
                raise _map_os_error(e) from e

            try:
                # Step 3: re-judge the held handle, check hard links, compute & compare version.
                try:
                    held_final = winfs.final_path(held)
                except winfs.NonLocalFinalPath as e:
                    raise PathNotAllowed("Ağ paylaşımı veya sürücü harfi olmayan yol engellendi") from e
                except OSError as e:
                    raise _map_os_error(e) from e

                filepolicy.judge(held_final, ctx.resolved_roots, ctx.protected, write=True)
                if os.path.normcase(held_final) != os.path.normcase(target):
                    raise FileChanged("changed")

                try:
                    info = winfs.file_info(held)
                    if info.is_dir:
                        raise FileOperationFailed("io", "Klasör üzerine dosya yazılamaz")
                    _check_hard_links(held_final, info, ctx, write=True)
                    # Size and time can both be kept by an edit; small files are compared by content.
                    weak = require_hash and base_version.startswith("s:") and info.size <= ctx.max_edit_bytes
                    current_version = _compute_handle_version(held, info, "h:" if weak else base_version)
                except (PathNotAllowed, Blocked, FileError):
                    raise
                except OSError as e:
                    raise _map_os_error(e) from e

                if current_version != base_version:
                    raise FileChanged(
                        "changed",
                        version=current_version,
                        size=info.size,
                        modified_at=format_mtime(info.mtime_ns),
                    )

                # Step 4: ReplaceFileW with backup while still holding the no-write handle.
                backup_path = _choose_backup_path(pinned_parent)
                try:
                    winfs.replace_file(target, temp_path, backup_path)
                except OSError as e:
                    winerror = getattr(e, "winerror", None)
                    is_ro = info.is_readonly
                    if winerror == winfs.ERROR_ACCESS_DENIED and not is_ro:
                        try:
                            is_ro = winfs.file_info(held).is_readonly
                        except OSError:
                            pass
                    held.close()
                    if winerror in (
                        winfs.ERROR_UNABLE_TO_MOVE_REPLACEMENT,
                        winfs.ERROR_UNABLE_TO_MOVE_REPLACEMENT_2,
                    ):
                        _restore_after_partial_replace(target, backup_path)
                        raise FileOperationFailed("io") from e
                    if winerror == winfs.ERROR_ACCESS_DENIED and is_ro:
                        raise FileOperationFailed("read_only") from e
                    if winerror in (winfs.ERROR_FILE_NOT_FOUND, winfs.ERROR_PATH_NOT_FOUND):
                        raise FileChanged("gone") from e
                    raise _map_os_error(e) from e

                # temp_path was moved onto target by ReplaceFileW.
                temp_path = None

                # Step 5: identity check — the held handle must now follow backup_path.
                try:
                    post_final = winfs.final_path(held)
                    matched = os.path.normcase(post_final) == os.path.normcase(backup_path)
                except OSError:
                    matched = False

                held.close()

                if not matched:
                    # Target was swapped between step 3 and step 4: put backup_path back.
                    try:
                        winfs.replace_file(target, backup_path, None)
                    except OSError as restore_err:
                        log.error(
                            "Dosya değişimi sonrası yedek geri yüklenemedi; korundu: %s",
                            backup_path,
                        )
                        raise FileOperationFailed("io") from restore_err
                    raise _conflict_after_restore(target, base_version, ctx)

                # Step 6: delete the backup now that identity is confirmed and handle is closed.
                _unlink_quiet(backup_path)
                return {
                    "path": target,
                    "size": written_size,
                    "version": new_version,
                }
            finally:
                held.close()
        finally:
            if temp_path is not None:
                _unlink_quiet(temp_path)


def write_bytes(
    ctx: FileContext,
    path: object,
    data: bytes | Path,
    base_version: str | None,
    *,
    require_hash: bool = False,
) -> dict[str, Any]:
    """Create or atomically replace ``path`` following TASARIM §4.2."""
    checked_path = _check_lexical_root(path, ctx)
    if base_version is not None and (not isinstance(base_version, str) or not base_version):
        raise ValueError("baseVersion geçerli bir sürüm metni veya null olmalı")
    validated_data = _validate_write_data(data, ctx.max_transfer_bytes)

    if base_version is None:
        return _create_new_file(ctx, checked_path, validated_data)
    return _replace_existing_file(ctx, checked_path, validated_data, base_version, require_hash)


# -------------------------------------------------------------- write_text


def write_text(
    ctx: FileContext,
    path: object,
    text: str,
    encoding: str,
    eol: str,
    base_version: str | None,
) -> dict[str, Any]:
    """Encode LF-only ``text`` and write it via :func:`write_bytes` within ``ctx.max_edit_bytes``."""
    _check_lexical_root(path, ctx)
    from . import textcodec

    try:
        raw = textcodec.encode(text, encoding, eol)
    except textcodec.EncodingError as e:
        raise FileOperationFailed("encoding") from e

    if len(raw) > ctx.max_edit_bytes:
        raise FileTooLarge(len(raw), ctx.max_edit_bytes)

    return write_bytes(ctx, path, raw, base_version, require_hash=True)


# ----------------------------------------------------------- create_folder


def create_folder(ctx: FileContext, path: object) -> dict[str, Any]:
    """Create one directory level under a pinned parent."""
    checked_path = _check_lexical_root(path, ctx)
    clean = checked_path[:-1] if len(checked_path) > 3 and checked_path[-1] in ("\\", "/") else checked_path

    # Judge target policy and reject already-existing entries before pinning.
    try:
        with filepolicy.open_checked(
            clean,
            ctx,
            write=True,
            access=winfs.FILE_READ_ATTRIBUTES,
        ):
            raise FileChanged("exists")
    except (PathNotAllowed, Blocked, FileError):
        raise
    except FileNotFoundError:
        pass
    except OSError as e:
        raise _map_os_error(e) from e

    raw_parent, leaf = os.path.split(clean)
    if not leaf:
        raise FileChanged("exists")
    if not (
        filepolicy.is_inside_roots(raw_parent, ctx.roots)
        or filepolicy.is_inside_roots(raw_parent, ctx.resolved_roots)
    ):
        raise FileChanged("exists")

    with _open_write_checked(raw_parent, ctx, access=winfs.FILE_READ_ATTRIBUTES) as parent_checked:
        if not parent_checked.is_dir:
            raise FileOperationFailed("io", "Üst yol bir klasör değil")
        parent_final = parent_checked.final

    with _pin_and_judge(parent_final, ctx, write=True) as (_pin, pinned_parent):
        target = os.path.join(pinned_parent, leaf)
        filepolicy.judge(target, ctx.resolved_roots, ctx.protected, write=True)
        try:
            winfs.create_dir(target)
        except FileExistsError as e:
            raise FileChanged("exists") from e
        except OSError as e:
            if getattr(e, "winerror", None) == winfs.ERROR_ALREADY_EXISTS:
                raise FileChanged("exists") from e
            raise _map_os_error(e) from e

    return {"path": target}


# ------------------------------------------------------------------ delete


def _is_lstat_link(st: os.stat_result) -> bool:
    return stat_mod.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) in _LINK_REPARSE_TAGS


def _check_link_names_for_delete(path: str, ctx: FileContext) -> None:
    """The same hard-link rule a direct delete of this file would meet."""
    try:
        with winfs.open_handle(
            path,
            winfs.FILE_READ_ATTRIBUTES,
            winfs.FILE_SHARE_ALL,
            winfs.OPEN_EXISTING,
            winfs.FILE_FLAG_OPEN_REPARSE_POINT,
        ) as handle:
            _check_hard_links(path, winfs.file_info(handle), ctx, write=True)
    except OSError as e:
        raise _map_os_error(e) from e


def _inspect_folder_for_delete(folder: str, ctx: FileContext) -> tuple[int, int]:
    """Walk ``folder`` without following links; refuse secrets, .git, protected paths, links,
    forbidden hard links, paths the bin cannot take or >2000 items.

    Returns ``(item_count, total_size_bytes)``.
    """
    item_count = 0
    total_size = 0
    stack = [folder]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(_fs_path(current)) as it:
                entries = list(it)
        except OSError as e:
            raise _map_os_error(e) from e

        for entry in entries:
            item_count += 1
            child_path = os.path.join(current, entry.name)
            filepolicy.judge(child_path, ctx.resolved_roots, ctx.protected, write=True)
            if winfs.path_units(child_path) >= winfs.RECYCLE_MAX_PATH:
                raise FileOperationFailed(
                    "no_recycle_bin",
                    "Klasörde yolu çok uzun bir öğe var; Geri Dönüşüm Kutusu'na taşınamaz, hiçbir şey silinmedi",
                )
            try:
                lstat = entry.stat(follow_symlinks=False)
            except OSError as e:
                raise _map_os_error(e) from e
            if _entry_is_link(entry, lstat) or _is_lstat_link(lstat):
                raise FileOperationFailed("io", "Bağlantı içeren klasör silinemez")
            if item_count > MAX_DELETE_ITEMS:
                raise FileOperationFailed("io", f"{MAX_DELETE_ITEMS}'den fazla öğe içeren klasör silinemez")
            attrs = getattr(lstat, "st_file_attributes", 0)
            if bool(attrs & winfs.FILE_ATTRIBUTE_DIRECTORY):
                stack.append(child_path)
            else:
                total_size += int(lstat.st_size)
                _check_link_names_for_delete(child_path, ctx)
    return item_count, total_size


def _verify_file_for_delete(target: str, expected_version: str, ctx: FileContext) -> int:
    """Re-judge ``target`` under a no-write handle, compare version, close and return byte size."""
    try:
        held = winfs.open_handle(
            target,
            winfs.GENERIC_READ,
            winfs.FILE_SHARE_READ | winfs.FILE_SHARE_DELETE,
            winfs.OPEN_EXISTING,
            winfs.FILE_FLAG_BACKUP_SEMANTICS | winfs.FILE_FLAG_SEQUENTIAL_SCAN,
        )
    except FileNotFoundError as e:
        raise FileNotFound() from e
    except OSError as e:
        raise _map_os_error(e) from e

    with held:
        try:
            held_final = winfs.final_path(held)
        except winfs.NonLocalFinalPath as e:
            raise PathNotAllowed("Ağ paylaşımı veya sürücü harfi olmayan yol engellendi") from e
        except OSError as e:
            raise _map_os_error(e) from e

        filepolicy.judge(held_final, ctx.resolved_roots, ctx.protected, write=True)
        if os.path.normcase(held_final) != os.path.normcase(target):
            raise FileChanged("changed")

        try:
            info = winfs.file_info(held)
            if info.is_dir:
                raise FileChanged("changed")
            _check_hard_links(held_final, info, ctx, write=True)
            current_version = _compute_handle_version(held, info, expected_version)
        except (PathNotAllowed, Blocked, FileError):
            raise
        except OSError as e:
            raise _map_os_error(e) from e

        if current_version != expected_version:
            raise FileChanged(
                "changed",
                version=current_version,
                size=info.size,
                modified_at=format_mtime(info.mtime_ns),
            )
        return info.size


def _verify_dir_handle_for_delete(target: str, ctx: FileContext) -> None:
    """Verify via handle that ``target`` is still an allowed directory at the pinned path."""
    try:
        held = winfs.open_handle(
            target,
            winfs.FILE_READ_ATTRIBUTES,
            winfs.FILE_SHARE_ALL,
            winfs.OPEN_EXISTING,
            winfs.FILE_FLAG_BACKUP_SEMANTICS,
        )
    except FileNotFoundError as e:
        raise FileNotFound() from e
    except OSError as e:
        raise _map_os_error(e) from e

    with held:
        try:
            held_final = winfs.final_path(held)
        except winfs.NonLocalFinalPath as e:
            raise PathNotAllowed("Ağ paylaşımı veya sürücü harfi olmayan yol engellendi") from e
        except OSError as e:
            raise _map_os_error(e) from e

        filepolicy.judge(held_final, ctx.resolved_roots, ctx.protected, write=True)
        if os.path.normcase(held_final) != os.path.normcase(target):
            raise FileChanged("changed")
        try:
            info = winfs.file_info(held)
        except OSError as e:
            raise _map_os_error(e) from e
        if not info.is_dir:
            raise FileChanged("changed")


def delete(
    ctx: FileContext,
    path: object,
    version: str | None = None,
    items: int | None = None,
) -> dict[str, Any]:
    """Send a file or folder to the Recycle Bin; never falls back to permanent deletion."""
    checked_path = _check_lexical_root(path, ctx)
    clean = checked_path[:-1] if len(checked_path) > 3 and checked_path[-1] in ("\\", "/") else checked_path

    # Judge through open_checked first so escaping links (-32001), secrets/.git/protected (-32011)
    # and hard links are caught before anything else.
    try:
        with filepolicy.open_checked(
            clean,
            ctx,
            write=True,
            access=winfs.FILE_READ_ATTRIBUTES,
        ) as initial:
            final_target = initial.final
            initial_is_dir = initial.is_dir
    except (PathNotAllowed, Blocked):
        raise
    except FileNotFoundError as e:
        # Broken link whose target lies inside allowed_roots: refuse as a link rather than missing.
        try:
            broken_st = os.lstat(_fs_path(clean))
        except OSError:
            raise FileNotFound() from e
        if _is_lstat_link(broken_st):
            raise FileOperationFailed("io", "Bağlantılar silinemez") from e
        raise FileNotFound() from e
    except OSError as e:
        raise _map_os_error(e) from e

    # Refuse deleting any symlink or junction directly, even when its target stays inside roots.
    try:
        req_lstat = os.lstat(_fs_path(clean))
    except FileNotFoundError as e:
        raise FileNotFound() from e
    except OSError as e:
        raise _map_os_error(e) from e
    if _is_lstat_link(req_lstat):
        raise FileOperationFailed("io", "Bağlantılar silinemez")

    # Refuse deleting any allowed root itself (or a drive root).
    final_n = os.path.normcase(final_target)
    root_norms = {os.path.normcase(r) for r in ctx.resolved_roots} | {
        os.path.normcase(os.path.normpath(r)) for r in ctx.roots
    }
    final_parent, leaf = os.path.split(final_target)
    if final_n in root_norms or not leaf or final_parent == final_target:
        raise FileOperationFailed("access_denied", "İzinli kök klasör silinemez")
    if not (
        filepolicy.is_inside_roots(final_parent, ctx.roots)
        or filepolicy.is_inside_roots(final_parent, ctx.resolved_roots)
    ):
        raise FileOperationFailed("access_denied", "İzinli kök klasör silinemez")

    # Require version for files and item count for folders.
    if initial_is_dir:
        if not _is_int(items) or items < 0:
            raise ValueError("Klasör silmek için negatif olmayan bir items değeri zorunludur")
    else:
        if not isinstance(version, str) or not version:
            raise ValueError("Dosya silmek için version zorunludur")

    # Pin parent, re-verify under the pin, close target handles, then recycle.
    with _pin_and_judge(final_parent, ctx, write=True) as (_pin, pinned_parent):
        target = os.path.join(pinned_parent, leaf)
        filepolicy.judge(target, ctx.resolved_roots, ctx.protected, write=True)

        try:
            pinned_lstat = os.lstat(_fs_path(target))
        except FileNotFoundError as e:
            raise FileNotFound() from e
        except OSError as e:
            raise _map_os_error(e) from e
        if _is_lstat_link(pinned_lstat):
            raise FileOperationFailed("io", "Bağlantılar silinemez")

        is_dir = bool(getattr(pinned_lstat, "st_file_attributes", 0) & winfs.FILE_ATTRIBUTE_DIRECTORY)
        if not is_dir:
            if not isinstance(version, str) or not version:
                raise FileChanged("changed")
            total_size = _verify_file_for_delete(target, version, ctx)
        else:
            if not _is_int(items) or items < 0:
                raise FileChanged("changed")
            _verify_dir_handle_for_delete(target, ctx)
            actual_items, total_size = _inspect_folder_for_delete(target, ctx)
            if actual_items != items:
                raise FileChanged("changed")

        try:
            winfs.recycle(target, total_size)
        except OSError as e:
            raise _map_os_error(e) from e

    return {"recycled": True}


# ----------------------------------------------------------------- Uploads


@dataclass
class _UploadSession:
    upload_id: str
    conn_id: str
    path: str
    declared_size: int
    base_version: str | None
    staged_path: Path
    received: int = 0
    hasher: Any = field(default_factory=hashlib.sha256)
    lock: threading.Lock = field(default_factory=threading.Lock)
    closed: bool = False


class Uploads:
    """Thread-safe, connection-bound staged file uploads committed via :func:`write_bytes`."""

    def __init__(self, ctx: FileContext, staging_dir: Path) -> None:
        self._ctx = ctx
        self._staging_dir = Path(staging_dir)
        self._lock = threading.Lock()
        self._sessions: dict[str, _UploadSession] = {}
        self._staging_dir.mkdir(parents=True, exist_ok=True)
        self._purge_staging_dir()

    def _purge_staging_dir(self) -> None:
        """Remove leftover staged upload files from previous runs on startup."""
        try:
            with os.scandir(self._staging_dir) as it:
                entries = list(it)
        except OSError:
            return
        for entry in entries:
            if not entry.name.startswith(_UPLOAD_FILE_PREFIX):
                continue
            try:
                if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                    continue
            except OSError:
                continue
            _unlink_quiet(entry.path)

    def _check_begin_target(self, checked_path: str, base_version: str | None) -> None:
        """Check target policy and optimistic-concurrency preconditions at upload begin."""
        if base_version is None:
            if checked_path.endswith(("\\", "/")):
                with _open_write_checked(checked_path, self._ctx, access=winfs.FILE_READ_ATTRIBUTES):
                    raise FileOperationFailed("io", "Klasör üzerine dosya yüklenemez")
            try:
                with filepolicy.open_checked(
                    checked_path,
                    self._ctx,
                    write=True,
                    access=winfs.FILE_READ_ATTRIBUTES,
                ) as existing:
                    if existing.is_dir:
                        raise FileChanged("exists")
                    raise FileChanged(
                        "exists",
                        version=stat_version(existing.size, existing.mtime_ns),
                        size=existing.size,
                        modified_at=format_mtime(existing.mtime_ns),
                    )
            except (PathNotAllowed, Blocked, FileError):
                raise
            except FileNotFoundError:
                pass
            except OSError as e:
                raise _map_os_error(e) from e

            raw_parent, leaf = os.path.split(checked_path)
            if not leaf or not (
                filepolicy.is_inside_roots(raw_parent, self._ctx.roots)
                or filepolicy.is_inside_roots(raw_parent, self._ctx.resolved_roots)
            ):
                raise FileOperationFailed("io", "Geçersiz dosya yolu")
            with _open_write_checked(raw_parent, self._ctx, access=winfs.FILE_READ_ATTRIBUTES) as parent_checked:
                if not parent_checked.is_dir:
                    raise FileOperationFailed("io", "Üst yol bir klasör değil")
                candidate = os.path.join(parent_checked.final, leaf)
            filepolicy.judge(candidate, self._ctx.resolved_roots, self._ctx.protected, write=True)
            return

        access = winfs.FILE_READ_ATTRIBUTES if base_version.startswith("s:") else winfs.GENERIC_READ
        try:
            with filepolicy.open_checked(checked_path, self._ctx, write=True, access=access) as checked:
                if checked.is_dir:
                    raise FileOperationFailed("io", "Klasör üzerine dosya yüklenemez")
                info = winfs.file_info(checked.handle)
                current_version = _compute_handle_version(checked.handle, info, base_version)
                if current_version != base_version:
                    raise FileChanged(
                        "changed",
                        version=current_version,
                        size=info.size,
                        modified_at=format_mtime(info.mtime_ns),
                    )
        except (PathNotAllowed, Blocked, FileError):
            raise
        except FileNotFoundError as e:
            raise FileChanged("gone") from e
        except OSError as e:
            raise _map_os_error(e) from e

    def begin(
        self,
        conn_id: str,
        path: object,
        size: object,
        base_version: str | None = None,
    ) -> dict[str, Any]:
        """Begin a staged upload bound to ``conn_id`` (at most 2 concurrent per connection)."""
        if not isinstance(conn_id, str) or not conn_id:
            raise ValueError("conn_id boş olmayan bir metin olmalı")
        checked_path = _check_lexical_root(path, self._ctx)
        if not _is_int(size) or size < 0:
            raise ValueError("size negatif olmayan bir tam sayı olmalı")
        assert isinstance(size, int)
        if base_version is not None and (not isinstance(base_version, str) or not base_version):
            raise ValueError("baseVersion geçerli bir sürüm metni veya null olmalı")
        if size > self._ctx.max_transfer_bytes:
            raise FileTooLarge(size, self._ctx.max_transfer_bytes)

        self._check_begin_target(checked_path, base_version)

        with self._lock:
            active_for_conn = sum(1 for s in self._sessions.values() if s.conn_id == conn_id)
            if active_for_conn >= MAX_UPLOADS_PER_CONNECTION:
                raise FileOperationFailed(
                    "busy",
                    f"Bu bağlantı için aynı anda en fazla {MAX_UPLOADS_PER_CONNECTION} yükleme yapılabilir",
                )
            upload_id = f"{_UPLOAD_FILE_PREFIX}{secrets.token_hex(16)}"
            staged_path = self._staging_dir / upload_id
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            try:
                self._staging_dir.mkdir(parents=True, exist_ok=True)
                fd = os.open(_fs_path(staged_path), flags, 0o600)
                os.close(fd)
            except OSError as e:
                raise _map_os_error(e) from e
            self._sessions[upload_id] = _UploadSession(
                upload_id=upload_id,
                conn_id=conn_id,
                path=checked_path,
                declared_size=size,
                base_version=base_version,
                staged_path=staged_path,
            )

        return {"uploadId": upload_id, "chunkBytes": self._ctx.chunk_bytes}

    def chunk(
        self,
        conn_id: str,
        upload_id: object,
        offset: object,
        data_base64: object,
    ) -> dict[str, Any]:
        """Append one sequential base64-encoded chunk to an active upload."""
        if not isinstance(conn_id, str) or not conn_id:
            raise ValueError("conn_id boş olmayan bir metin olmalı")
        if not isinstance(upload_id, str) or not upload_id:
            raise ValueError("uploadId boş olmayan bir metin olmalı")
        if not _is_int(offset):
            raise ValueError("offset bir tam sayı olmalı")
        assert isinstance(offset, int)
        if not isinstance(data_base64, str):
            raise ValueError("data bir base64 metni olmalı")
        try:
            raw = base64.b64decode(data_base64, validate=True)
        except (binascii.Error, ValueError) as e:
            raise ValueError("data geçerli bir base64 metni değil") from e
        if len(raw) > self._ctx.chunk_bytes:
            raise ValueError(f"Parça boyutu en fazla {self._ctx.chunk_bytes} bayt olabilir")

        with self._lock:
            session = self._sessions.get(upload_id)
            if session is None or session.conn_id != conn_id:
                raise FileNotFound("Yükleme oturumu bulunamadı")

        with session.lock:
            if session.closed:
                raise FileNotFound("Yükleme oturumu bulunamadı")
            if offset < 0 or offset != session.received:
                raise FileOperationFailed("bad_offset")
            if session.received + len(raw) > session.declared_size:
                raise FileOperationFailed("bad_offset", "Yüklenen veri bildirilen boyutu aşıyor")
            if raw:
                try:
                    with open(_fs_path(session.staged_path), "r+b") as f:
                        f.seek(session.received)
                        try:
                            f.write(raw)
                        except OSError:
                            try:
                                f.truncate(session.received)
                            except OSError:
                                pass
                            raise
                except FileNotFoundError as e:
                    raise FileNotFound("Yükleme oturumu bulunamadı") from e
                except OSError as e:
                    raise _map_os_error(e) from e
                session.hasher.update(raw)
                session.received += len(raw)
            return {"received": session.received}

    def commit(self, conn_id: str, upload_id: object, sha256: object) -> dict[str, Any]:
        """Verify size and SHA-256, then stream the staged file into the target via :func:`write_bytes`."""
        if not isinstance(conn_id, str) or not conn_id:
            raise ValueError("conn_id boş olmayan bir metin olmalı")
        if not isinstance(upload_id, str) or not upload_id:
            raise ValueError("uploadId boş olmayan bir metin olmalı")
        if not isinstance(sha256, str) or not sha256.strip():
            raise ValueError("sha256 boş olmayan bir metin olmalı")
        expected_hash = sha256.strip().lower()

        with self._lock:
            session = self._sessions.get(upload_id)
            if session is None or session.conn_id != conn_id:
                raise FileNotFound("Yükleme oturumu bulunamadı")

        remove_session = False
        try:
            with session.lock:
                if session.closed:
                    raise FileNotFound("Yükleme oturumu bulunamadı")
                if session.received != session.declared_size:
                    raise FileOperationFailed(
                        "bad_offset",
                        "Yükleme tamamlanmadı: alınan boyut bildirilen boyutla eşleşmiyor",
                    )
                if session.hasher.hexdigest() != expected_hash:
                    raise FileOperationFailed("bad_hash")
                try:
                    staged_size = os.stat(_fs_path(session.staged_path)).st_size
                except FileNotFoundError as e:
                    raise FileNotFound("Yükleme oturumu bulunamadı") from e
                except OSError as e:
                    raise _map_os_error(e) from e
                if staged_size != session.declared_size:
                    raise FileOperationFailed("io", "Geçici yükleme dosyası boyutu uyuşmuyor")

                remove_session = True
                try:
                    result = write_bytes(
                        self._ctx,
                        session.path,
                        session.staged_path,
                        session.base_version,
                    )
                finally:
                    session.closed = True
                    _unlink_quiet(session.staged_path)
        finally:
            if remove_session:
                with self._lock:
                    self._sessions.pop(upload_id, None)

        return result

    def _close_sessions(self, sessions: list[_UploadSession]) -> None:
        for session in sessions:
            with session.lock:
                session.closed = True
                _unlink_quiet(session.staged_path)

    def abort(self, conn_id: str, upload_id: object) -> dict[str, Any]:
        """Abort and remove one upload belonging to ``conn_id`` (idempotent)."""
        if not isinstance(conn_id, str) or not conn_id:
            raise ValueError("conn_id boş olmayan bir metin olmalı")
        if not isinstance(upload_id, str) or not upload_id:
            return {}
        with self._lock:
            session = self._sessions.get(upload_id)
            if session is None or session.conn_id != conn_id:
                return {}
            self._sessions.pop(upload_id, None)
        self._close_sessions([session])
        return {}

    def drop_connection(self, conn_id: str) -> None:
        """Abort and remove every active upload belonging to ``conn_id``."""
        with self._lock:
            dropped = [s for s in self._sessions.values() if s.conn_id == conn_id]
            for s in dropped:
                self._sessions.pop(s.upload_id, None)
        self._close_sessions(dropped)

    def drop_all(self) -> None:
        """Abort and remove every active upload (switch-off, token rotation, shutdown)."""
        with self._lock:
            dropped = list(self._sessions.values())
            self._sessions.clear()
        self._close_sessions(dropped)
