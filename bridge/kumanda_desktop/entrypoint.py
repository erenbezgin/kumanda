"""Frozen executable dispatcher: desktop tray, ``--bridge``, or ``--uninstall``."""

from __future__ import annotations

import _thread
import multiprocessing
import os
import signal
import sys
import threading
from collections.abc import Sequence

from .paths import CONFIG_FILE_NAME, default_app_data_dir, bundled_resource, EXAMPLE_CONFIG_NAME
from .runner import STOP_EVENT_ENV


def _start_stop_event_watcher() -> None:
    """Translate the parent's named stop event into ``SIGBREAK`` on the main thread.

    A PyInstaller GUI-subsystem exe (``console=False``) has no console even when
    spawned with ``CREATE_NO_WINDOW``, so a named event lets the tray app ask
    ``kumanda.exe --bridge`` to run its normal ``SIGBREAK`` shutdown path.
    """
    event_name = os.environ.pop(STOP_EVENT_ENV, "").strip()
    if not event_name or os.name != "nt":
        return
    from .win32 import open_stop_event

    event = open_stop_event(event_name)
    if event is None:
        return

    def wait_and_interrupt() -> None:
        try:
            if event.wait():
                sig = getattr(signal, "SIGBREAK", signal.SIGINT)
                _thread.interrupt_main(sig)
        finally:
            event.close()

    threading.Thread(target=wait_and_interrupt, name="stop-event-watcher", daemon=True).start()


def _needs_default_config(rest: Sequence[str]) -> bool:
    for arg in rest:
        if arg in ("--config", "--help", "-h", "--version"):
            return False
        if arg.startswith("--config="):
            return False
    return True


def _run_bridge(rest: list[str]) -> int:
    _start_stop_event_watcher()
    if _needs_default_config(rest):
        from .settings import ensure_config

        config_path = default_app_data_dir(frozen=True) / CONFIG_FILE_NAME
        ensure_config(config_path, bundled_resource(EXAMPLE_CONFIG_NAME))
        rest = ["--config", str(config_path), *rest]
    from kumanda_bridge import __main__ as bridge_main

    return int(bridge_main.main(rest) or 0)


def main(argv: Sequence[str] | None = None) -> int:
    multiprocessing.freeze_support()
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "--bridge":
        return _run_bridge(args[1:])
    if args and args[0] == "--uninstall":
        from .installer import main as installer_main

        return installer_main(args)
    from .app import main as desktop_main

    return desktop_main(args)
