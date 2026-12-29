"""Turning the PC-only switches on and off (TASARIM §2): used by the CLI and the desktop app.

Never import this from the server: no protocol method may change a switch.
"""

from __future__ import annotations

import dataclasses
import logging
import sqlite3
from pathlib import Path

from . import switches

log = logging.getLogger(__name__)

FILES_WRITE = "files-write"
TERMINAL = "terminal"
_FIELDS = {FILES_WRITE: "files_write", TERMINAL: "terminal"}

# Shown before a switch is turned on; the user must agree.
WARNINGS = {
    FILES_WRITE: (
        "Telefondan dosya yazma ve silme açılacak.\n"
        "İzinli klasörlerde dosya değiştirebilmek (ör. package.json, .vscode/tasks.json, "
        "agent kancaları) o projede kod çalıştırmaya çok yakındır."
    ),
    TERMINAL: (
        "Telefondan terminal açılacak.\n"
        "Terminal klasör sınırı tanımaz. İzinli klasörler yalnızca başlangıç yerini belirler; "
        "buradaki komutlar bilgisayarda sizin yapabildiğiniz her şeyi yapabilir: her dosyayı "
        "okur, siler, program kurar. Bilgisayar kilitliyken de çalışır."
    ),
}


def turn_off(data_dir: Path, target: str, *, by: str) -> None:
    switches.save(data_dir, dataclasses.replace(switches.load(data_dir), **{_FIELDS[target]: False}))
    _record(data_dir, target, False, by=by)


def turn_on(data_dir: Path, target: str, *, by: str, new_key: bool = False) -> tuple[str | None, bool]:
    """Returns ``(terminal key or None, whether the key is new)``. The caller has already asked the user."""
    key, created = None, False
    if target == TERMINAL:
        key, created = switches.load_or_create_terminal_key(data_dir, rotate=new_key)
    switches.save(data_dir, dataclasses.replace(switches.load(data_dir), **{_FIELDS[target]: True}))
    _record(data_dir, target, True, by=by, new_key=created if target == TERMINAL else None)
    return key, created


def _record(data_dir: Path, target: str, enabled: bool, *, by: str, new_key: bool | None = None) -> None:
    from .store import Store

    detail: dict[str, object] = {"switch": target, "enabled": enabled}
    if new_key is not None:
        detail["new_key"] = new_key
    try:
        store = Store(data_dir / "kumanda.db")
        try:
            store.add_audit("switch", "ok", connection=by, detail=detail)
        finally:
            store.close()
    except (OSError, sqlite3.Error) as e:
        log.warning("Denetim kaydı yazılamadı: %s", e)
