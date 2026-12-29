"""Errors and audit rows of the file and terminal methods, in one place (TASARIM.md §3.3, §6).

Audit rows and log lines carry paths, sizes, counts, exit codes and reasons:
never file text, hashes, search text, terminal input or output, keys, nonces or
grants. Exception texts are not logged either, only their type.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from . import schema as s
from .config import PathNotAllowed
from .filepolicy import Blocked
from .files import FileError, FileOperationFailed
from .store import Store
from .termauth import TerminalDisabled, TerminalLocked
from .terminal import TerminalFailed, TerminalNotFound
from .textcodec import EncodingError

log = logging.getLogger(__name__)

_MAX_AUDIT_PATH = 1000
# Not refusals: bad parameters and plain "not found".
_UNLOGGED = frozenset({s.INVALID_PARAMS, s.FILE_NOT_FOUND, s.TERMINAL_NOT_FOUND})
_REFUSALS = frozenset({
    s.PATH_NOT_ALLOWED, s.FEATURE_DISABLED, s.FILE_CHANGED, s.FILE_BLOCKED, s.TOO_LARGE, s.NOT_TEXT,
    s.TERMINAL_LOCKED,
})


def to_rpc(error: Exception) -> s.RpcError:
    """The JSON-RPC error for an exception from the file or terminal layer."""
    if isinstance(error, s.RpcError):
        return error
    if isinstance(error, FileError):
        return s.RpcError(error.code, error.message, error.data)
    if isinstance(error, PathNotAllowed):
        return s.RpcError(s.PATH_NOT_ALLOWED, str(error))
    if isinstance(error, Blocked):
        return s.RpcError(s.FILE_BLOCKED, str(error), {"reason": error.reason})
    if isinstance(error, TerminalDisabled):
        return s.RpcError(s.FEATURE_DISABLED, str(error), {"feature": error.feature, "reason": error.reason})
    if isinstance(error, TerminalLocked):
        return s.RpcError(s.TERMINAL_LOCKED, str(error), {"reason": error.reason})
    if isinstance(error, TerminalNotFound):
        return s.RpcError(s.TERMINAL_NOT_FOUND, str(error.args[0]))
    if isinstance(error, TerminalFailed):
        return s.RpcError(s.TERMINAL_FAILED, str(error), {"reason": error.reason})
    if isinstance(error, EncodingError):
        return to_rpc(FileOperationFailed("encoding"))
    if isinstance(error, UnicodeError):  # its text would quote the data
        return s.RpcError(s.INVALID_PARAMS, "geçersiz metin")
    if isinstance(error, ValueError):
        return s.RpcError(s.INVALID_PARAMS, str(error))
    if isinstance(error, OSError):
        log.warning("file operation failed: %s", type(error).__name__)
        return to_rpc(FileOperationFailed("io"))
    log.error("request handler failed: %s", type(error).__name__)
    return s.RpcError(s.INTERNAL_ERROR, "internal error")


def _audit_path(path: object) -> str | None:
    if not isinstance(path, str):
        return None
    return path[:_MAX_AUDIT_PATH].encode("utf-8", "replace").decode("utf-8")


class Audit:
    """Writes on the event loop, like every ``Store`` call."""

    def __init__(self, store: Store):
        self._store = store

    def record(self, action: str, result: str, connection: str | None, path: object = None,
               detail: Mapping[str, Any] | None = None) -> None:
        """For what already happened; a failure is logged, not raised."""
        try:
            self._store.add_audit(action, result, connection=connection, path=_audit_path(path), detail=detail)
        except Exception as e:
            log.warning("audit row for %s could not be written: %s", action, type(e).__name__)

    def start(self, action: str, connection: str, path: object) -> int:
        """The ``started`` row written before a change; without it there is no change."""
        try:
            return self._store.start_audit(action, connection=connection, path=_audit_path(path))
        except Exception as e:
            log.warning("audit row for %s could not be written: %s", action, type(e).__name__)
            raise FileOperationFailed("io", "Denetim kaydı yazılamadı; işlem yapılmadı") from e

    def finish(self, row: int, result: str, path: object = None,
               detail: Mapping[str, Any] | None = None) -> None:
        try:
            self._store.update_audit(row, result, path=_audit_path(path), detail=detail)
        except Exception as e:
            log.warning("audit row %s could not be updated: %s", row, type(e).__name__)


class Operation:
    """One request being audited. Set ``path``/``detail``; call ``start`` before a change."""

    def __init__(self, audit: Audit, action: str, connection: str, path: object):
        self._audit, self.action, self.connection, self.path = audit, action, connection, path
        self.detail: dict[str, Any] | None = None
        self.row: int | None = None

    def start(self) -> None:
        self.row = self._audit.start(self.action, self.connection, self.path)

    def done(self, result: str) -> None:
        if self.row is not None:
            self._audit.finish(self.row, result, self.path, self.detail)
        else:
            self._audit.record(self.action, result, self.connection, self.path, self.detail)


@contextmanager
def operation(audit: Audit, action: str, connection: str, path: object = None, *,
              log_ok: bool = False) -> Iterator[Operation]:
    """Map exceptions to RPC errors and audit refusals, changes and, with ``log_ok``, successes."""
    current = Operation(audit, action, connection, path)
    try:
        yield current
    except Exception as e:
        error = to_rpc(e)
        if current.row is not None or error.code not in _UNLOGGED:
            reason = error.data.get("reason") if isinstance(error.data, dict) else None
            current.detail = {"code": error.code, **({"reason": reason} if reason else {})}
            current.done("refused" if error.code in _REFUSALS else "failed")
        raise error from e
    if log_ok or current.row is not None:
        current.done("ok")
