"""Terminal tabs behind the ``terminal/*`` methods (TASARIM.md 5).

``TerminalManager`` knows nothing about WebSockets: the server registers each
connection and gives two callbacks, ``send(conn_id, method, params)`` and
``queued(conn_id)`` (messages still waiting to go out on that connection). All
manager methods run on the event loop; each tab has one reader and one writer
thread for the blocking PTY calls.

``open`` and ``attach`` only schedule output, so a handler that returns their
result without awaiting anything else sends the response first. ``input`` is a
plain function: the data is queued before the handler can yield, which keeps
keystrokes in order.

Terminal input, output, keys, nonces and grants are never logged.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import signal
import threading
import time
from collections import deque
from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

from .config import resolve_session_cwd
from .proctree import ProcessTree
from .termauth import NONCE_SECONDS, TerminalAuth, TerminalDisabled, TerminalLocked, check_transport

log = logging.getLogger(__name__)

CHUNK_BYTES = 16 * 1024  # one terminal/output notification
WINDOW_BYTES = 256 * 1024  # sent but not acknowledged, per tab
MAX_QUEUED_MESSAGES = 50  # output waits while the connection has more than this to send
MAX_INPUT_BYTES = 64 * 1024  # one terminal/input
MAX_PENDING_INPUT_BYTES = 256 * 1024  # accepted but not yet written to the PTY
UNUSED_SECONDS = 60 * 60  # a tab nobody is attached to for this long is closed
CLOSE_SECONDS = 5.0
_RETRY_SECONDS = 0.05
COLS = (20, 500)
ROWS = (5, 200)

# What an emulator answers by itself to a program's query (device attributes, status, cursor
# position, window size, mode, focus, OSC and DCS replies). Written to the shell, but nobody
# touched the phone. Only a whole match counts: a reply mixed with typed text is use.
_AUTO_REPLY = re.compile(
    r"(?:\x1b\[[?>=]?[\d;]*(?:[cnRt]|\$y)"
    r"|\x1b\[[IO]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1bP[^\x1b]*\x1b\\)+"
)

Send = Callable[[Hashable, str, dict[str, Any]], None]
Queued = Callable[[Hashable], int]


class TerminalNotFound(KeyError):
    """-32016."""


class TerminalFailed(RuntimeError):
    """-32017; ``reason`` is ``start``, ``max_tabs`` or ``input_full``."""

    MESSAGES = {
        "start": "terminal başlatılamadı",
        "max_tabs": "en fazla sekme sayısına ulaşıldı; önce bir sekmeyi kapatın",
        "input_full": "program girdiyi okumuyor; biraz sonra tekrar deneyin",
    }

    def __init__(self, reason: str):
        super().__init__(self.MESSAGES[reason])
        self.reason = reason


class InvalidTerminalParams(ValueError):
    """-32602."""


# ------------------------------------------------------------------------- PTY


class PtyLike(Protocol):
    pid: int

    def read(self) -> str:
        """Block for output. Empty string or an exception once the process is gone."""

    def write(self, data: str) -> None: ...

    def set_size(self, cols: int, rows: int) -> None: ...

    def isalive(self) -> bool: ...

    def get_exitstatus(self) -> int | None: ...

    def close(self) -> None: ...


def _enable_ctrl_c() -> None:
    """Undo an inherited "ignore Ctrl+C", which every shell would inherit in turn.

    A process started in its own process group (background launchers do this)
    carries that flag; with it Ctrl+C typed in the terminal stops nothing.
    Seen on Windows 11: ``ping -t`` kept running until this call.
    """
    import ctypes

    ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)


class ConPty:
    """``winpty.PTY`` on the ConPTY backend (pywinpty 3.1.2).

    Seen on Windows 11: a blocking read releases the GIL and returns "" when the
    process exits or is killed; ``cancel_io`` does not wake it, so only ending
    the process does. A write blocks while the program does not read.
    """

    def __init__(self, argv: Sequence[str], cwd: str, cols: int, rows: int):
        import subprocess

        import winpty  # Windows only, and only needed once a terminal is opened

        _enable_ctrl_c()
        pty = winpty.PTY(cols, rows, backend=winpty.Backend.ConPTY)
        # The leading space stands in for argv[0], as in pywinpty's own PtyProcess.
        cmdline = " " + subprocess.list2cmdline(argv[1:]) if len(argv) > 1 else None
        if not pty.spawn(argv[0], cmdline=cmdline, cwd=cwd):
            raise OSError("ConPTY spawn failed")
        self._pty: Any = pty
        self.pid: int = pty.pid

    def read(self) -> str:
        pty = self._pty
        return pty.read(blocking=True) if pty is not None else ""

    def write(self, data: str) -> None:
        pty = self._pty
        if pty is not None:
            pty.write(data)

    def set_size(self, cols: int, rows: int) -> None:
        pty = self._pty
        if pty is not None:
            pty.set_size(cols, rows)

    def isalive(self) -> bool:
        pty = self._pty
        return pty is not None and pty.isalive()

    def get_exitstatus(self) -> int | None:
        pty = self._pty
        return pty.get_exitstatus() if pty is not None else None

    def close(self) -> None:
        self._pty = None  # dropping the object closes the pseudoconsole


def shell_path(shell: str, env: dict[str, str] | None = None) -> str:
    """Absolute path of the configured shell; never searched in the current folder."""
    env = dict(os.environ) if env is None else env
    if shell == "powershell":
        root = env.get("SystemRoot") or r"C:\Windows"
        return os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    folders = [os.path.join(env["ProgramFiles"], "PowerShell", "7")] if env.get("ProgramFiles") else []
    folders += env.get("PATH", "").split(os.pathsep)
    for folder in folders:
        candidate = os.path.join(folder, "pwsh.exe")
        if os.path.isabs(folder) and os.path.isfile(candidate):
            return candidate
    raise FileNotFoundError("pwsh.exe")


def is_elevated() -> bool:
    if os.name != "nt":
        return os.geteuid() == 0
    import ctypes

    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def _terminal_tree(pid: int) -> ProcessTree:
    return ProcessTree(pid, breakaway=False)


def _terminate(pid: int) -> None:
    os.kill(pid, signal.SIGTERM)  # TerminateProcess on Windows: this process only


# ----------------------------------------------------------------- ring buffer


@dataclass(frozen=True)
class Chunk:
    offset: int
    end: int
    data: bytes
    gap: int  # bytes between the requested offset and ``offset`` that are gone


def _is_continuation(byte: int) -> bool:
    return byte & 0xC0 == 0x80


class RingBuffer:
    """The last ``capacity`` bytes of UTF-8 output, addressed by total offset.

    ``append`` takes whole characters; neither trimming nor reading splits one.
    Safe to append from the reader thread while the loop reads.
    """

    def __init__(self, capacity: int):
        self.capacity = capacity
        self._data = bytearray()
        self._start = 0
        self._lock = threading.Lock()

    @property
    def start(self) -> int:
        with self._lock:
            return self._start

    @property
    def end(self) -> int:
        with self._lock:
            return self._start + len(self._data)

    def append(self, data: bytes) -> None:
        with self._lock:
            self._data += data
            cut = len(self._data) - self.capacity
            if cut > 0:
                while cut < len(self._data) and _is_continuation(self._data[cut]):
                    cut += 1
                del self._data[:cut]
                self._start += cut

    def read(self, offset: int, limit: int) -> Chunk:
        with self._lock:
            size = len(self._data)
            first = min(max(offset - self._start, 0), size)
            while first < size and _is_continuation(self._data[first]):
                first += 1
            last = min(first + limit, size)
            while first < last < size and _is_continuation(self._data[last]):
                last -= 1
            begin = self._start + first
            return Chunk(begin, self._start + last, bytes(self._data[first:last]), max(begin - offset, 0))


# ------------------------------------------------------------------------ tabs


class _Tab:
    def __init__(self, tab_id: str, cwd: str, pty: PtyLike, tree: Any, cols: int, rows: int, capacity: int):
        self.id = tab_id
        self.cwd = cwd
        self.created_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        self.pty = pty
        self.tree = tree
        self.cols = cols
        self.rows = rows
        self.ring = RingBuffer(capacity)
        self.exited = False
        self.exit_code: int | None = None
        self.close_reason: str | None = None  # set once: no more input, gone from the list
        self.notify: set[Hashable] = set()  # who hears terminal/exited after a close
        # Output to the attached connection.
        self.conn: Hashable | None = None
        self.sent = 0
        self.in_flight: deque[tuple[int, int]] = deque()  # (end offset, bytes) not yet acknowledged
        self.unacked = 0
        self.exit_sent = False
        self.detached_since = 0.0
        self.pump_scheduled = False
        self.retry_scheduled = False
        self.reader_done = asyncio.Event()
        # Input, written by the writer thread.
        self.writes: deque[tuple[str, int]] = deque()
        self.write_bytes = 0
        self.write_ready = threading.Condition()
        self.writing = True

    def attach(self, conn_id: Hashable, offset: int) -> None:
        self.conn = conn_id
        self.sent = offset
        self.in_flight.clear()
        self.unacked = 0
        self.exit_sent = False

    def detach(self, now: float) -> None:
        self.conn = None
        self.in_flight.clear()
        self.unacked = 0
        self.detached_since = now

    def kill_tree(self) -> None:
        """Once only: a second ProcessTree.kill() would run taskkill on a pid Windows may have reused."""
        tree, self.tree = self.tree, None
        if tree is not None:
            tree.kill()

    def stop_writer(self) -> None:
        with self.write_ready:
            self.writing = False
            self.writes.clear()
            self.write_bytes = 0
            self.write_ready.notify()


def _integer(value: object, name: str, low: int, high: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < low or (high is not None and value > high):
        limits = f"{low}-{high}" if high is not None else f"en az {low}"
        raise InvalidTerminalParams(f"{name} bir tam sayı olmalı ({limits})")
    return value


class TerminalManager:
    def __init__(
        self,
        auth: TerminalAuth,
        *,
        enabled: Callable[[], bool],
        roots: Sequence[str],
        send: Send,
        queued: Queued,
        shell: str = "powershell",
        max_tabs: int = 4,
        scrollback_kb: int = 1024,
        spawn: Callable[[Sequence[str], str, int, int], PtyLike] = ConPty,
        tree: Callable[[int], Any] = _terminal_tree,
        terminate: Callable[[int], None] = _terminate,
        elevated: bool | None = None,
        clock: Callable[[], float] = time.monotonic,
        on_closed: Callable[[str, int | None], None] | None = None,  # (reason, exit code) per tab
    ):
        self.auth = auth
        self._on_closed = on_closed
        self.shell = shell
        self.max_tabs = max_tabs
        self._enabled = enabled
        self._roots = tuple(roots)
        self._send = send
        self._queued = queued
        self._capacity = scrollback_kb * 1024
        self._spawn = spawn
        self._tree = tree
        self._terminate = terminate
        self._elevated = is_elevated() if elevated is None else elevated
        self._clock = clock
        self._peers: dict[Hashable, str | None] = {}
        self._grants: dict[Hashable, str] = {}  # connection -> the grant it unlocked with
        self._tabs: dict[str, _Tab] = {}
        self._closing: set[asyncio.Task[None]] = set()
        self._shut_down = False

    @property
    def tab_count(self) -> int:
        return len(self._tabs)

    # ------------------------------------------------------------ connections

    def connect(self, conn_id: Hashable, peer_host: str | None) -> None:
        """Register a connection with its TCP peer; an unregistered one cannot unlock."""
        self._peers[conn_id] = peer_host

    def drop_connection(self, conn_id: Hashable) -> None:
        """Detach its tabs; they keep running and the grant keeps its idle clock."""
        self._peers.pop(conn_id, None)
        self._grants.pop(conn_id, None)
        self.auth.drop_connection(conn_id)
        for tab in self._tabs.values():
            if tab.conn == conn_id:
                tab.detach(self._clock())

    # ----------------------------------------------------------------- checks

    def _switched_on(self) -> bool:
        try:
            return bool(self._enabled())
        except Exception:
            log.exception("terminal switch could not be read; treating it as off")
            return False

    def _require_enabled(self) -> None:
        if not self._switched_on():
            self._switch_off()
            raise TerminalDisabled("switched_off")

    def _require_transport(self, conn_id: Hashable) -> None:
        check_transport(self._peers.get(conn_id), elevated=self._elevated)

    def _require_grant(self, conn_id: Hashable) -> str:
        grant = self._grants.get(conn_id)
        if grant is None:
            raise TerminalLocked("unlock_required")
        try:
            self.auth.check(grant)
        except TerminalLocked:
            self._sweep()  # lock the screen and detach the tabs now, not at the next tick
            raise
        return grant

    def _tab(self, terminal_id: object) -> _Tab:
        tab = self._tabs.get(terminal_id) if isinstance(terminal_id, str) else None
        if tab is None or tab.close_reason is not None:
            raise TerminalNotFound("terminal bulunamadı")
        return tab

    # ----------------------------------------------------------------- unlock

    def challenge(self, conn_id: Hashable) -> dict[str, Any]:
        self._require_transport(conn_id)
        self._require_enabled()
        return {"nonce": self.auth.challenge(conn_id), "expiresInSeconds": NONCE_SECONDS}

    def unlock(self, conn_id: Hashable, nonce: object = None, mac: object = None,
               grant: object = None) -> dict[str, Any]:
        self._require_transport(conn_id)
        self._require_enabled()
        if grant is not None:
            self.auth.resume(grant)
            value = str(grant)
        else:
            value = self.auth.unlock(conn_id, nonce, mac)
        self._grants[conn_id] = value
        return {"grant": value, "idleSeconds": int(self.auth.idle_seconds)}

    def _lock(self, conn_id: Hashable, reason: str) -> None:
        self._grants.pop(conn_id, None)
        for tab in self._tabs.values():
            if tab.conn == conn_id:
                tab.detach(self._clock())
        self._send(conn_id, "terminal/locked", {"reason": reason})

    def _sweep(self) -> None:
        dead = set(self.auth.expire())
        if not dead:
            return
        # No key any more means rotate-token removed it.
        reason = "idle" if self.auth.paired else "token_rotated"
        for conn_id, grant in list(self._grants.items()):
            if grant in dead:
                self._lock(conn_id, reason)

    # ------------------------------------------------------------------- tabs

    def open(self, conn_id: Hashable, cwd: object, cols: object, rows: object) -> dict[str, Any]:
        self._require_enabled()
        grant = self._require_grant(conn_id)
        cols = _integer(cols, "cols", *COLS)
        rows = _integer(rows, "rows", *ROWS)
        folder = resolve_session_cwd(cwd, self._roots)  # raises PathNotAllowed
        if self._shut_down:
            raise TerminalFailed("start")
        running = [t for t in self._tabs.values() if not t.exited and t.close_reason is None]
        if len(running) >= self.max_tabs:
            raise TerminalFailed("max_tabs")
        tab = self._start(folder, cols, rows)
        tab.attach(conn_id, 0)
        self._tabs[tab.id] = tab
        loop = asyncio.get_running_loop()
        for target in (self._read_loop, self._write_loop):
            threading.Thread(target=target, args=(tab, loop), daemon=True, name=f"{tab.id}{target.__name__}").start()
        log.info("%s opened (pid %s)", tab.id, tab.pty.pid)
        self.auth.use(grant)  # last: the tab is registered whatever this says
        return {"terminalId": tab.id, "shell": self.shell, "cwd": folder, "cols": cols, "rows": rows}

    def _start(self, folder: str, cols: int, rows: int) -> _Tab:
        try:
            pty = self._spawn([shell_path(self.shell), "-NoLogo"], folder, cols, rows)
        except Exception as e:
            log.warning("terminal did not start: %s", type(e).__name__)
            raise TerminalFailed("start") from e
        tree = None
        try:
            tree = self._tree(pty.pid)
        except Exception as e:
            log.warning("terminal job object failed: %s", type(e).__name__)
        if tree is None or not tree.has_job:
            # Without a job the tree could not be ended for sure: no terminal at all.
            # Not tree.kill(), which would fall back to taskkill.
            try:
                self._terminate(pty.pid)
            except OSError:
                log.warning("pid %s of a refused terminal was already gone", pty.pid)
            pty.close()
            raise TerminalFailed("start")
        return _Tab(f"term_{secrets.token_hex(8)}", folder, pty, tree, cols, rows, self._capacity)

    def list_terminals(self, conn_id: Hashable) -> dict[str, Any]:
        self._require_enabled()
        self._require_grant(conn_id)
        return {"terminals": [
            {
                "terminalId": tab.id,
                "cwd": tab.cwd,
                "createdAt": tab.created_at,
                "state": "exited" if tab.exited else "running",
                "exitCode": tab.exit_code,
                "start": tab.ring.start,
                "end": tab.ring.end,
            }
            for tab in self._tabs.values()
            if tab.close_reason is None
        ]}

    def attach(self, conn_id: Hashable, terminal_id: object, from_offset: object = None) -> dict[str, Any]:
        self._require_enabled()
        self._require_grant(conn_id)
        tab = self._tab(terminal_id)
        if from_offset is None:
            offset = tab.ring.start  # everything still kept; nothing was "skipped"
        else:
            offset = min(_integer(from_offset, "fromOffset", 0), tab.ring.end)
        tab.attach(conn_id, offset)  # one connection per tab: the newest takes over
        self._schedule(tab)
        return {"start": tab.ring.start, "end": tab.ring.end, "cols": tab.cols, "rows": tab.rows}

    def detach(self, conn_id: Hashable, terminal_id: object) -> dict[str, Any]:
        self._require_enabled()
        self._require_grant(conn_id)
        tab = self._tab(terminal_id)
        if tab.conn == conn_id:
            tab.detach(self._clock())
        return {}

    def _attached_tab(self, conn_id: Hashable, terminal_id: object) -> _Tab:
        tab = self._tab(terminal_id)
        if tab.conn != conn_id:
            raise TerminalNotFound("terminal bu bağlantıya bağlı değil")
        return tab

    def input(self, conn_id: Hashable, terminal_id: object, data: object,
              auto: object = None) -> dict[str, Any]:
        """``auto``: the emulator answered by itself; written, but it is not use."""
        self._require_enabled()
        grant = self._require_grant(conn_id)
        tab = self._attached_tab(conn_id, terminal_id)
        if auto is not None and not isinstance(auto, bool):
            raise InvalidTerminalParams("auto true veya false olmalı")
        if tab.exited:
            raise TerminalNotFound("terminal kapandı")
        try:
            size = len(data.encode("utf-8")) if isinstance(data, str) else -1
        except UnicodeEncodeError:
            size = -1
        if not 0 <= size <= MAX_INPUT_BYTES:
            raise InvalidTerminalParams(f"data en fazla {MAX_INPUT_BYTES} baytlık bir metin olmalı")
        if not size:
            return {}
        with tab.write_ready:
            if tab.write_bytes + size > MAX_PENDING_INPUT_BYTES:
                raise TerminalFailed("input_full")
            if not auto and not _AUTO_REPLY.fullmatch(str(data)):
                self.auth.use(grant)
            tab.writes.append((str(data), size))
            tab.write_bytes += size
            tab.write_ready.notify()
        return {}

    def ack(self, conn_id: Hashable, terminal_id: object, offset: object) -> None:
        """A notification: anything wrong with it is ignored."""
        tab = self._tabs.get(terminal_id) if isinstance(terminal_id, str) else None
        if tab is None or tab.conn != conn_id or isinstance(offset, bool) or not isinstance(offset, int):
            return
        while tab.in_flight and tab.in_flight[0][0] <= offset:
            tab.unacked -= tab.in_flight.popleft()[1]
        self._schedule(tab)

    def resize(self, conn_id: Hashable, terminal_id: object, cols: object, rows: object) -> dict[str, Any]:
        self._require_enabled()
        self._require_grant(conn_id)
        tab = self._attached_tab(conn_id, terminal_id)
        tab.cols, tab.rows = _integer(cols, "cols", *COLS), _integer(rows, "rows", *ROWS)
        if not tab.exited:
            try:
                tab.pty.set_size(tab.cols, tab.rows)
            except Exception as e:  # the shell ended just now
                log.debug("%s resize failed: %s", tab.id, type(e).__name__)
        return {}

    # ---------------------------------------------------------------- closing

    async def close(self, conn_id: Hashable, terminal_id: object) -> dict[str, Any]:
        self._require_enabled()  # off ends every tab, as "switched_off"
        self._require_grant(conn_id)
        tab = self._tab(terminal_id)
        task = self._begin_close(tab, "client", {conn_id})
        await asyncio.wait({task}, timeout=CLOSE_SECONDS)
        return {}

    async def close_all(self, reason: str) -> None:
        """``switched_off``, ``token_rotated`` or ``shutdown``: every tab and grant goes."""
        if reason == "shutdown":
            self._shut_down = True
        self._begin_close_all(reason)
        if self._closing:
            await asyncio.wait(set(self._closing), timeout=CLOSE_SECONDS)

    def _switch_off(self) -> None:
        self._begin_close_all("switched_off")

    def _begin_close_all(self, reason: str) -> None:
        quiet = reason == "shutdown"  # the clients are going away with the bridge
        for tab in list(self._tabs.values()):
            if tab.close_reason is None:
                self._begin_close(tab, reason, set(), quiet=quiet)
        for conn_id in list(self._grants):
            if quiet:
                self._grants.pop(conn_id)
            else:
                self._lock(conn_id, reason)
        self.auth.revoke_all()

    def _begin_close(self, tab: _Tab, reason: str, also: set[Hashable], *, quiet: bool = False) -> asyncio.Task[None]:
        """Refuses input and kills the tree at once; the rest finishes in a task."""
        tab.close_reason = reason
        if not quiet and not tab.exit_sent:
            tab.notify = also | ({tab.conn} if tab.conn is not None else set())
        tab.stop_writer()
        tab.kill_tree()
        task = asyncio.get_running_loop().create_task(self._finish_close(tab))
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)
        return task

    async def _finish_close(self, tab: _Tab) -> None:
        try:
            await asyncio.wait_for(tab.reader_done.wait(), CLOSE_SECONDS - 1)
        except asyncio.TimeoutError:
            log.warning("%s: output did not end after the kill", tab.id)
        self._pump(tab, draining=True)
        self._drop_pty(tab)
        self._tabs.pop(tab.id, None)
        for conn_id in tab.notify:
            self._send_exited(tab, conn_id, tab.close_reason or "client")
        log.info("%s closed (%s, exit code %s)", tab.id, tab.close_reason, tab.exit_code)
        if self._on_closed is not None and not tab.exited:  # a shell that exited was reported then
            self._on_closed(tab.close_reason or "client", tab.exit_code)

    @staticmethod
    def _drop_pty(tab: _Tab) -> None:
        # Before Windows 11 24H2 closing a pseudoconsole can block: never on the loop.
        threading.Thread(target=tab.pty.close, daemon=True, name=f"{tab.id}_close").start()

    def _send_exited(self, tab: _Tab, conn_id: Hashable, reason: str) -> None:
        self._send(conn_id, "terminal/exited", {"terminalId": tab.id, "exitCode": tab.exit_code, "reason": reason})

    def _on_eof(self, tab: _Tab, exit_code: int | None) -> None:
        tab.exit_code = exit_code
        tab.reader_done.set()
        if tab.close_reason is not None or tab.exited:
            return
        # The shell ended by itself: end whatever it left running.
        tab.exited = True
        tab.stop_writer()
        tab.kill_tree()
        self._drop_pty(tab)
        log.info("%s exited (exit code %s)", tab.id, exit_code)
        if self._on_closed is not None:
            self._on_closed("exited", exit_code)
        # Exited tabs stay listed, with their output, but only so many of them.
        finished = [t for t in self._tabs.values() if t.exited and t.close_reason is None]
        for old in finished[: max(len(finished) - self.max_tabs, 0)]:
            if old.conn is None:
                self._tabs.pop(old.id)
        self._pump(tab)

    # ------------------------------------------------------------ housekeeping

    def tick(self) -> None:
        """Switch-off, idle expiry, unused tabs and stalled output."""
        if not self._switched_on():
            self._switch_off()
            return
        self._sweep()
        now = self._clock()
        for tab in list(self._tabs.values()):
            if tab.close_reason is not None:
                continue
            if tab.conn is None and now - tab.detached_since >= UNUSED_SECONDS:
                self._begin_close(tab, "unused", set())
            else:
                self._pump(tab)

    async def watch(self, interval: float = 0.5) -> None:
        """Run ``tick`` until cancelled; half a second keeps switch-off well under 2 s."""
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("terminal housekeeping failed")
            await asyncio.sleep(interval)

    # ----------------------------------------------------------------- output

    def _schedule(self, tab: _Tab) -> None:
        asyncio.get_running_loop().call_soon(self._pump, tab)

    def _retry(self, tab: _Tab) -> None:
        tab.retry_scheduled = False
        self._pump(tab)

    def _pump(self, tab: _Tab, draining: bool = False) -> None:
        tab.pump_scheduled = False  # before reading the ring, so no append is missed
        conn_id = tab.conn
        if conn_id is None or (tab.close_reason is not None and not draining):
            return
        grant = self._grants.get(conn_id)
        if grant is None or not self.auth.live(grant):  # one key read per wake-up
            self._sweep()  # no output past the idle limit or a changed key, tick or no tick
            return
        while tab.sent < tab.ring.end:
            room = WINDOW_BYTES - tab.unacked
            if room < 4:  # the longest UTF-8 character; an ack starts us again
                return
            if self._queued(conn_id) > MAX_QUEUED_MESSAGES:
                if not tab.retry_scheduled:
                    tab.retry_scheduled = True
                    asyncio.get_running_loop().call_later(_RETRY_SECONDS, self._retry, tab)
                return
            chunk = tab.ring.read(tab.sent, min(CHUNK_BYTES, room))
            if not chunk.data:
                return
            self._send(conn_id, "terminal/output", {
                "terminalId": tab.id,
                "offset": chunk.offset,
                "end": chunk.end,
                "data": chunk.data.decode("utf-8", "replace"),
                "gap": chunk.gap,
            })
            tab.sent = chunk.end
            tab.in_flight.append((chunk.end, len(chunk.data)))
            tab.unacked += len(chunk.data)
        if tab.exited and tab.close_reason is None and not tab.exit_sent:
            tab.exit_sent = True
            self._send_exited(tab, conn_id, "exited")

    # ---------------------------------------------------------------- threads

    def _read_loop(self, tab: _Tab, loop: asyncio.AbstractEventLoop) -> None:
        exit_code = None
        try:
            while True:
                text = tab.pty.read()
                if text:
                    tab.ring.append(text.encode("utf-8", "replace"))
                    if not tab.pump_scheduled:  # one wake-up for many reads
                        tab.pump_scheduled = True
                        loop.call_soon_threadsafe(self._pump, tab)
                elif not tab.pty.isalive():
                    break
                else:
                    time.sleep(0.015)
        except Exception as e:  # end of file
            log.debug("%s read ended: %s", tab.id, type(e).__name__)
        try:
            exit_code = tab.pty.get_exitstatus()
        except Exception as e:
            log.debug("%s has no exit status: %s", tab.id, type(e).__name__)
        try:
            loop.call_soon_threadsafe(self._on_eof, tab, exit_code)
        except RuntimeError:  # the loop is already closed
            pass

    def _write_loop(self, tab: _Tab, loop: asyncio.AbstractEventLoop) -> None:
        while True:
            with tab.write_ready:
                while tab.writing and not tab.writes:
                    tab.write_ready.wait()
                if not tab.writing:
                    return
                text, size = tab.writes.popleft()
            try:
                tab.pty.write(text)  # blocks while the program does not read
            except Exception as e:  # the process is gone; never log the text
                log.debug("%s write failed: %s", tab.id, type(e).__name__)
            with tab.write_ready:
                tab.write_bytes = max(tab.write_bytes - size, 0)
