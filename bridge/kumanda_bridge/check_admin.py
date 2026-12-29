"""PC-only management of ``checks.json`` ("Kanıtlı Bitti"), used by the CLI.

Never import this from the server: no protocol method may define or change a
verification command.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Sequence
from pathlib import Path

from . import checks
from .config import normalize_path, resolve_session_cwd

log = logging.getLogger(__name__)


def warning_text(root: str, command: str, timeout_seconds: int) -> str:
    return (
        "Her tamamlanan agent turn'ünden sonra bu klasörde şu komut otomatik çalıştırılacak:\n"
        f"  Klasör:      {root}\n"
        f"  Komut:       {command}\n"
        f"  Zaman aşımı: {timeout_seconds} sn"
    )


def set_check(
    data_dir: Path,
    folder: str,
    command: str,
    *,
    allowed_roots: Sequence[str],
    timeout_seconds: int = checks.DEFAULT_TIMEOUT_SECONDS,
    by: str,
) -> checks.Check:
    """Validate and save a verification command. The caller has already asked the user."""
    real_root = resolve_session_cwd(folder, allowed_roots)
    validated_command = checks.validate_command(command)
    validated_timeout = checks.validate_timeout(timeout_seconds)
    current = checks.load(data_dir)
    target_norm = normalize_path(real_root)
    updated = {root: entry for root, entry in current.items() if normalize_path(root) != target_norm}
    entry = checks.Check(root=real_root, command=validated_command, timeout_seconds=validated_timeout)
    updated[real_root] = entry
    checks.save(data_dir, updated)
    _record(data_dir, "set", real_root, by=by, timeout_seconds=validated_timeout)
    return entry


def remove_check(data_dir: Path, folder: str, *, by: str) -> str | None:
    """Remove the check for ``folder`` if present; returns the removed root key or None."""
    current = checks.load(data_dir)
    target_norm = normalize_path(folder)
    removed_root: str | None = None
    updated: dict[str, checks.Check] = {}
    for root, entry in current.items():
        if removed_root is None and (root == folder or normalize_path(root) == target_norm):
            removed_root = root
            continue
        updated[root] = entry
    if removed_root is None:
        return None
    checks.save(data_dir, updated)
    _record(data_dir, "remove", removed_root, by=by)
    return removed_root


def _record(
    data_dir: Path,
    op: str,
    root: str,
    *,
    by: str,
    timeout_seconds: int | None = None,
) -> None:
    from .store import Store

    detail: dict[str, object] = {"op": op}
    if timeout_seconds is not None:
        detail["timeoutSeconds"] = timeout_seconds
    try:
        store = Store(data_dir / "kumanda.db")
        try:
            store.add_audit("check", "ok", connection=by, path=root, detail=detail)
        finally:
            store.close()
    except (OSError, sqlite3.Error) as e:
        log.warning("Denetim kaydı yazılamadı: %s", e)
