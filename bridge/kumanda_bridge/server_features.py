"""What the file and terminal methods share: switches, uploads, terminals, cleanup.

One ``Features`` per app. It owns the per-connection state and everything that
has to end when a connection drops, a switch goes off, the token is rotated or
the bridge stops (TASARIM.md §2, §5.3).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import shutil
import threading
from collections.abc import Callable, Hashable
from contextlib import suppress
from typing import TYPE_CHECKING, Any, TypeVar

from . import files
from . import schema as s
from . import switches
from .filepolicy import FileContext
from .hub import Connection
from .presence import Presence
from .server_common import Audit
from .termauth import TerminalAuth, TerminalDisabled, check_transport
from .terminal import TerminalManager, is_elevated

if TYPE_CHECKING:
    from .server import Bridge

log = logging.getLogger(__name__)

# How often switches.json and terminal.key are checked for a change made on the PC.
SWITCH_WATCH_SECONDS = 1.0
DISK_WORKERS = 4
UPLOADS_DIR_NAME = "uploads"

T = TypeVar("T")


class Features:
    def __init__(self, bridge: Bridge):
        self.bridge = bridge
        config = bridge.config
        self.ctx = FileContext.from_config(config)
        self.elevated = is_elevated() if bridge.elevated is None else bridge.elevated
        self.audit = Audit(bridge.store)
        self.presence = Presence(self._broadcast_presence, **bridge.presence_options)
        self.connections: dict[str, Connection] = {}
        self.searches: dict[str, threading.Event] = {}  # the running search per connection
        self.uploading: dict[str, dict[str, str]] = {}  # connection -> uploadId -> target path
        # Every upload call, including the cleanups, runs under this lock.
        self.upload_lock = asyncio.Lock()
        self.git_lock = asyncio.Lock()
        self._disk_slots = asyncio.Semaphore(DISK_WORKERS)
        self._uploads: Any = None
        self._tasks: list[asyncio.Task[None]] = []
        self.auth = TerminalAuth(self._terminal_key, config.terminal_idle_minutes * 60)
        options: dict[str, Any] = {"elevated": self.elevated, **bridge.terminal_options}
        self.terminals = TerminalManager(
            self.auth,
            enabled=lambda: self.switches().terminal,
            roots=config.allowed_roots,
            send=self._send_terminal,
            queued=self._queued,
            on_closed=self._terminal_closed,
            shell=config.terminal_shell,
            max_tabs=config.terminal_max_tabs,
            scrollback_kb=config.terminal_scrollback_kb,
            **options,
        )

    # ------------------------------------------------------------- switches

    def switches(self) -> switches.Switches:
        """Read from disk every time, so "off" on the PC blocks the very next call."""
        return switches.load(self.bridge.config.data_dir)

    def require_file_changes(self, peer_host: str | None) -> None:
        if not self.switches().files_write:
            raise files.FeatureDisabled("files_write", "switched_off")
        try:
            check_transport(peer_host, elevated=self.elevated)
        except TerminalDisabled as e:  # the same rule for both features
            raise files.FeatureDisabled("files_write", e.reason) from None

    def _terminal_key(self) -> bytes | None:
        text = switches.read_terminal_key(self.bridge.config.data_dir)
        if text is None:
            return None
        text = text.rstrip("=")
        try:
            key = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
        except ValueError:  # binascii.Error too
            return None
        return key if len(key) == switches.TERMINAL_KEY_BYTES else None

    def state(self) -> dict[str, Any]:
        """The ``features`` object of initialize and features/changed."""
        current = self.switches()
        return {
            "files": {
                "write": current.files_write,
                "maxEditBytes": self.ctx.max_edit_bytes,
                "maxTransferBytes": self.ctx.max_transfer_bytes,
                "chunkBytes": self.ctx.chunk_bytes,
            },
            "terminal": {
                "enabled": current.terminal,
                "paired": self.auth.paired,
                "idleSeconds": int(self.auth.idle_seconds),
                "maxTabs": self.terminals.max_tabs,
            },
        }

    # ----------------------------------------------------------------- disk

    async def disk(self, work: Callable[[], T]) -> T:
        async with self._disk_slots:
            return await asyncio.to_thread(work)

    @property
    def uploads(self) -> Any:
        if self._uploads is None:
            factory = getattr(files, "Uploads", None)
            if factory is None:
                raise files.FileOperationFailed("io", "Bu köprü sürümünde dosya yükleme yok")
            self._uploads = factory(self.ctx, self.bridge.config.data_dir / UPLOADS_DIR_NAME)
        return self._uploads

    # ---------------------------------------------------------- connections

    def connect(self, conn: Connection, peer_host: str | None) -> None:
        self.connections[conn.id] = conn
        self.terminals.connect(conn.id, peer_host)

    async def disconnect(self, conn_id: str) -> None:
        """Terminals only detach; this connection's presence, search and uploads end."""
        self.connections.pop(conn_id, None)
        self.presence.drop_connection(conn_id)
        self.terminals.drop_connection(conn_id)
        search = self.searches.pop(conn_id, None)
        if search is not None:
            search.set()
        async with self.upload_lock:
            self.uploading.pop(conn_id, None)
            if self._uploads is not None:
                await asyncio.to_thread(self._uploads.drop_connection, conn_id)

    def _broadcast_presence(self, at_pc: bool) -> None:
        self.bridge.hub.broadcast(s.notification(s.N_PRESENCE_CHANGED, {"atPc": at_pc}))

    def _send_terminal(self, conn_id: Hashable, method: str, params: dict[str, Any]) -> None:
        connection = str(conn_id)
        if method == s.N_TERMINAL_LOCKED:
            self.audit.record("terminal/lock", "ok", connection, detail={"reason": params.get("reason")})
        conn = self.connections.get(connection)
        if conn is not None:
            conn.send(s.notification(method, params))

    def _terminal_closed(self, reason: str, exit_code: int | None) -> None:
        """Every ended tab, attached or not ("terminal/close" rows of clients add who asked)."""
        self.audit.record("terminal/exit", "ok", None, detail={"reason": reason, "exitCode": exit_code})

    def _queued(self, conn_id: Hashable) -> int:
        conn = self.connections.get(str(conn_id))
        return conn.queue.qsize() if conn is not None else 0

    # -------------------------------------------------------------- endings

    async def end_uploads(self) -> None:
        async with self.upload_lock:
            self.uploading.clear()
            if self._uploads is not None:
                await asyncio.to_thread(self._uploads.drop_all)

    async def token_rotated(self) -> None:
        """Before the clients are cut: no shell and no staged file survives the old token."""
        try:
            await self.terminals.close_all("token_rotated")
        finally:
            await self.end_uploads()

    async def check_switches(self, last: dict[str, Any]) -> dict[str, Any]:
        """One watcher step: end what was switched off and tell the clients."""
        # Closing comes first and depends on the switch alone, not on the rest of state().
        try:
            enabled = self.switches().terminal
        except Exception:
            log.exception("switches could not be read; treating the terminal as off")
            enabled = False
        if not enabled and (self.terminals.tab_count or last["terminal"]["enabled"]):
            await self.terminals.close_all("switched_off")
        now = self.state()
        if now != last:
            self.bridge.hub.broadcast(s.notification(s.N_FEATURES_CHANGED, {"features": now}))
        if not now["files"]["write"] and any(self.uploading.values()):
            await self.end_uploads()  # waits for an upload call that is running
        return now

    async def _watch_switches(self, last: dict[str, Any]) -> None:
        while True:
            await asyncio.sleep(SWITCH_WATCH_SECONDS)
            try:
                last = await self.check_switches(last)
            except Exception as e:
                log.warning("switch watcher failed: %s", type(e).__name__)

    async def start(self) -> None:
        # Files staged by an earlier run (a crash) are never committed: remove them.
        await asyncio.to_thread(
            shutil.rmtree, self.bridge.config.data_dir / UPLOADS_DIR_NAME, ignore_errors=True)
        self._tasks = [
            asyncio.create_task(self._watch_switches(self.state())),
            asyncio.create_task(self.terminals.watch()),
        ]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        self._tasks = []
        self.presence.stop()
        for search in self.searches.values():
            search.set()
        try:
            await self.terminals.close_all("shutdown")
        finally:
            await self.end_uploads()
