"""PC-defined post-turn verification commands ("Kanıtlı Bitti").

Commands live in ``<data_dir>/checks.json`` as::

    {"<project root>": {"command": "<cmd>", "timeoutSeconds": 600}}

Missing, unreadable, oversized or malformed files always fail closed (no
commands). ``save`` writes atomically and is only called from PC-side helpers
(``check_admin.py`` / CLI), never from the server or any WebSocket RPC handler.
"""

from __future__ import annotations

import asyncio
import codecs
import json
import logging
import os
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from . import schema as s
from .config import normalize_path
from .proctree import ProcessTree
from .switches import _atomic_write_text

log = logging.getLogger(__name__)

CHECKS_FILE_NAME = "checks.json"
DEFAULT_TIMEOUT_SECONDS = 600
MIN_TIMEOUT_SECONDS = 10
MAX_TIMEOUT_SECONDS = 3600
MAX_OUTPUT_BYTES = 64 * 1024
TAIL_MAX_LINES = 40
TAIL_MAX_BYTES = 4 * 1024

_MAX_CHECKS_BYTES = 64 * 1024
_VALID_CHECK_KEYS = frozenset({"command", "timeoutSeconds"})
_READ_CHUNK_BYTES = 4096
_POLL_INTERVAL_SECONDS = 0.02
_POST_EXIT_DRAIN_SECONDS = 1.0
_CLEANUP_JOIN_SECONDS = 2.0

# Tool call kinds that can change files or execute commands (unknown/MCP "other" counts too).
MUTATING_TOOL_KINDS = frozenset({"edit", "delete", "move", "execute", "other"})

# Extra environment variable names registered by the bridge itself so child checks never see them.
_bridge_env_keys: set[str] = set()
_bridge_env_lock = threading.Lock()


@dataclass(frozen=True)
class Check:
    root: str
    command: str
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS


@dataclass(frozen=True)
class CheckOutcome:
    state: str
    command: str
    exit_code: int | None
    duration_ms: int
    tail: str

    def to_update(self) -> dict[str, Any]:
        return {
            "sessionUpdate": s.VERIFICATION,
            "state": self.state,
            "command": self.command,
            "exitCode": self.exit_code,
            "durationMs": self.duration_ms,
            "tail": self.tail,
        }

    def to_json(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "command": self.command,
            "exitCode": self.exit_code,
            "durationMs": self.duration_ms,
            "tail": self.tail,
        }


class CheckRunner(Protocol):
    def __call__(self, check: Check, *, cancel_event: threading.Event | None = None) -> CheckOutcome: ...


# ------------------------------------------------------------------ env guard


def record_bridge_env(name: str) -> None:
    """Remember an environment key set by the bridge so check commands do not inherit it."""
    key = name.strip()
    if not key:
        return
    with _bridge_env_lock:
        _bridge_env_keys.add(key.upper() if os.name == "nt" else key)


def sanitize_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Copy ``env`` without ``KUMANDA_*`` or any key recorded by the bridge."""
    source = os.environ if env is None else env
    with _bridge_env_lock:
        blocked = frozenset(_bridge_env_keys)
    cleaned: dict[str, str] = {}
    for key, value in source.items():
        upper = key.upper()
        if upper.startswith("KUMANDA_"):
            continue
        if (upper if os.name == "nt" else key) in blocked:
            continue
        cleaned[key] = value
    return cleaned


# ----------------------------------------------------------------- validation


def validate_command(command: object) -> str:
    if not isinstance(command, str) or not command.strip():
        raise ValueError("kontrol komutu boş olamaz")
    if any(ch in command for ch in ("\0", "\r", "\n")):
        raise ValueError("kontrol komutu satır sonu veya NUL karakteri içeremez")
    return command


def validate_timeout(timeout: object) -> int:
    if isinstance(timeout, bool) or not isinstance(timeout, int):
        raise ValueError("zaman aşımı tam sayı olmalı")
    if not MIN_TIMEOUT_SECONDS <= timeout <= MAX_TIMEOUT_SECONDS:
        raise ValueError(f"zaman aşımı {MIN_TIMEOUT_SECONDS}-{MAX_TIMEOUT_SECONDS} saniye arasında olmalı")
    return timeout


def _valid_root(root: object) -> bool:
    return isinstance(root, str) and bool(root.strip()) and "\0" not in root and os.path.isabs(root)


# -------------------------------------------------------------------- storage


def load(data_dir: Path) -> dict[str, Check]:
    """Read ``<data_dir>/checks.json``; any problem returns an empty mapping."""
    path = data_dir / CHECKS_FILE_NAME
    try:
        if path.stat().st_size > _MAX_CHECKS_BYTES:
            return {}
        raw = path.read_bytes().decode("utf-8")
        data = json.loads(raw)
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):  # "[[[[…" recurses
        return {}
    if not isinstance(data, dict):
        return {}
    result: dict[str, Check] = {}
    seen: set[str] = set()
    for root, entry in data.items():
        if not _valid_root(root):
            return {}
        norm = normalize_path(root)
        if norm in seen:
            return {}
        seen.add(norm)
        if not isinstance(entry, dict) or not set(entry).issubset(_VALID_CHECK_KEYS):
            return {}
        try:
            command = validate_command(entry.get("command"))
            timeout = validate_timeout(entry.get("timeoutSeconds", DEFAULT_TIMEOUT_SECONDS))
        except ValueError:
            return {}
        result[root] = Check(root=root, command=command, timeout_seconds=timeout)
    return result


def save(data_dir: Path, checks: Mapping[str, Check]) -> None:
    """Atomically persist ``checks`` to ``<data_dir>/checks.json``."""
    payload_map: dict[str, dict[str, Any]] = {}
    seen: set[str] = set()
    for key, check in checks.items():
        if not isinstance(check, Check) or key != check.root or not _valid_root(check.root):
            raise ValueError("geçersiz kontrol kaydı")
        norm = normalize_path(check.root)
        if norm in seen:
            raise ValueError("aynı klasör için birden fazla kontrol kaydı olamaz")
        seen.add(norm)
        command = validate_command(check.command)
        timeout = validate_timeout(check.timeout_seconds)
        payload_map[check.root] = {"command": command, "timeoutSeconds": timeout}
    payload = json.dumps(payload_map, indent=2, ensure_ascii=False) + "\n"
    _atomic_write_text(data_dir / CHECKS_FILE_NAME, payload, prefix=".checks-")


def match_root(cwd: str, checks: Mapping[str, Check]) -> Check | None:
    """Return the check whose root contains ``cwd`` (longest normalized match wins)."""
    if not cwd or not checks:
        return None
    cwd_n = normalize_path(cwd)
    best: Check | None = None
    best_len = -1
    for check in checks.values():
        root_n = normalize_path(check.root)
        try:
            if os.path.commonpath([root_n, cwd_n]) != root_n:
                continue
        except ValueError:
            continue
        if len(root_n) > best_len:
            best = check
            best_len = len(root_n)
    return best


# -------------------------------------------------------------- output buffer


class _TailBuffer:
    """Thread-safe bounded byte buffer keeping only the last ``max_bytes`` bytes."""

    def __init__(self, max_bytes: int = MAX_OUTPUT_BYTES):
        self._max_bytes = max_bytes
        self._lock = threading.Lock()
        self._buf = bytearray()
        self.truncated = False

    def append(self, chunk: bytes) -> None:
        if not chunk:
            return
        with self._lock:
            if len(chunk) >= self._max_bytes:
                self._buf[:] = chunk[-self._max_bytes :]
                self.truncated = True
                return
            self._buf.extend(chunk)
            overflow = len(self._buf) - self._max_bytes
            if overflow > 0:
                del self._buf[:overflow]
                self.truncated = True

    def snapshot(self) -> tuple[bytes, bool]:
        with self._lock:
            return bytes(self._buf), self.truncated


def default_oem_encoding() -> str:
    """This machine's Windows OEM console code page (e.g. ``cp857``), or a safe fallback."""
    if os.name == "nt":
        try:
            import ctypes

            cp = int(ctypes.windll.kernel32.GetOEMCP())
            if cp and cp != 65001:
                name = f"cp{cp}"
                codecs.lookup(name)
                return name
        except (AttributeError, LookupError, OSError, ValueError):
            pass
    return "cp857" if os.name == "nt" else "latin-1"


def decode_output(raw: bytes, *, oem_encoding: str | None = None, truncated: bool = False) -> str:
    """Decode bounded command output as valid text (UTF-8 first, then OEM code page)."""
    if not raw:
        return ""
    candidate = raw
    if truncated:
        skip = 0
        # A 64 KB slice can begin mid-character in UTF-8; skip up to 3 continuation bytes.
        while skip < min(3, len(candidate)) and (candidate[skip] & 0xC0) == 0x80:
            skip += 1
        candidate = candidate[skip:]
    try:
        text = candidate.decode("utf-8")
    except UnicodeDecodeError:
        encoding = oem_encoding or default_oem_encoding()
        text = raw.decode(encoding, errors="replace")
    return text.replace("\x00", "")


def tail_output(
    raw: bytes,
    *,
    max_lines: int = TAIL_MAX_LINES,
    max_bytes: int = TAIL_MAX_BYTES,
    oem_encoding: str | None = None,
    truncated: bool = False,
) -> str:
    """Return the last ``max_lines`` lines and at most ``max_bytes`` UTF-8 bytes of valid text."""
    text = decode_output(raw, oem_encoding=oem_encoding, truncated=truncated)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.splitlines()
    tail = "\n".join(lines[-max_lines:]) if lines else ""
    encoded = tail.encode("utf-8", errors="replace")
    if len(encoded) > max_bytes:
        encoded = encoded[-max_bytes:]
        start = 0
        while start < len(encoded) and (encoded[start] & 0xC0) == 0x80:
            start += 1
        tail = encoded[start:].decode("utf-8", errors="replace")
    return tail


# -------------------------------------------------------------------- runner


def _cmd_executable() -> str:
    system_root = os.environ.get("SystemRoot")
    if system_root:
        candidate = os.path.join(system_root, "System32", "cmd.exe")
        if os.path.isfile(candidate):
            return candidate
    return os.environ.get("COMSPEC") or "cmd.exe"


def run_check(
    check: Check,
    *,
    cancel_event: threading.Event | None = None,
    timeout_seconds: float | None = None,
    oem_encoding: str | None = None,
    clock: Callable[[], float] = time.monotonic,
    env: Mapping[str, str] | None = None,
) -> CheckOutcome:
    """Run ``check.command`` once with ``cmd.exe /d /s /c`` inside ``ProcessTree(breakaway=False)``.

    Output is kept only in a 64 KB bounded tail buffer and never logged.
    """
    started = clock()

    def elapsed_ms() -> int:
        return max(0, int((clock() - started) * 1000))

    if cancel_event is not None and cancel_event.is_set():
        return CheckOutcome(s.VERIFICATION_CANCELLED, check.command, None, elapsed_ms(), "")
    if not os.path.isdir(check.root):
        return CheckOutcome(
            s.VERIFICATION_ERROR,
            check.command,
            None,
            elapsed_ms(),
            f"Klasör bulunamadı: {check.root}",
        )

    timeout = float(check.timeout_seconds if timeout_seconds is None else timeout_seconds)
    clean_env = sanitize_env(env)
    buffer = _TailBuffer(MAX_OUTPUT_BYTES)

    if os.name == "nt":
        comspec = _cmd_executable()
        # Pass a raw command line string so list2cmdline does not mangle inner quotes for cmd.exe.
        popen_kwargs: dict[str, Any] = {
            "args": f'"{comspec}" /d /s /c "{check.command}"',
            "executable": comspec,
            "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
        }
    else:
        popen_kwargs = {"args": ["/bin/sh", "-c", check.command]}

    try:
        proc = subprocess.Popen(
            cwd=check.root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=clean_env,
            shell=False,
            **popen_kwargs,
        )
    except OSError as e:
        detail = f"{type(e).__name__}: {e.strerror}" if e.strerror else type(e).__name__
        return CheckOutcome(s.VERIFICATION_ERROR, check.command, None, elapsed_ms(), f"Komut başlatılamadı: {detail}")

    tree: ProcessTree | None = None
    reader: threading.Thread | None = None
    state = s.VERIFICATION_ERROR
    exit_code: int | None = None
    try:
        tree = ProcessTree(proc.pid, breakaway=False)

        def _drain_stdout() -> None:
            stream = proc.stdout
            if stream is None:
                return
            read_fn = getattr(stream, "read1", stream.read)
            try:
                while True:
                    chunk = read_fn(_READ_CHUNK_BYTES)
                    if not chunk:
                        break
                    buffer.append(chunk)
            except (OSError, ValueError):
                pass

        reader = threading.Thread(target=_drain_stdout, name="kumanda-check-reader", daemon=True)
        reader.start()

        deadline = started + timeout
        while True:
            if cancel_event is not None and cancel_event.is_set():
                state = s.VERIFICATION_CANCELLED
                tree.kill()
                break
            rc = proc.poll()
            if rc is not None:
                if cancel_event is not None and cancel_event.is_set():
                    state = s.VERIFICATION_CANCELLED
                else:
                    exit_code = rc
                    state = s.VERIFICATION_PASSED if rc == 0 else s.VERIFICATION_FAILED
                break
            remaining = deadline - clock()
            if remaining <= 0:
                state = s.VERIFICATION_TIMEOUT
                tree.kill()
                break
            step = min(_POLL_INTERVAL_SECONDS, remaining)
            if cancel_event is not None:
                cancel_event.wait(step)
            else:
                time.sleep(step)

        if state in (s.VERIFICATION_PASSED, s.VERIFICATION_FAILED):
            # Drain buffered pipe output before finally kills any straggler and closes the job handle.
            reader.join(timeout=_POST_EXIT_DRAIN_SECONDS)
    except Exception as e:
        state = s.VERIFICATION_ERROR
        exit_code = None
        if tree is not None:
            tree.kill()
        return CheckOutcome(state, check.command, None, elapsed_ms(), f"Kontrol hatası: {type(e).__name__}")
    finally:
        if tree is not None:
            tree.kill()
        with suppress(subprocess.TimeoutExpired, OSError):
            proc.wait(timeout=_CLEANUP_JOIN_SECONDS)
        if reader is not None:
            reader.join(timeout=_CLEANUP_JOIN_SECONDS)
        if proc.stdout is not None and (reader is None or not reader.is_alive()):
            with suppress(OSError):
                proc.stdout.close()

    raw, truncated = buffer.snapshot()
    tail = tail_output(raw, oem_encoding=oem_encoding, truncated=truncated)
    return CheckOutcome(state, check.command, exit_code, elapsed_ms(), tail)


# --------------------------------------------------------------- coordinator


@dataclass
class _ActiveRun:
    session_id: str
    root_key: str
    cancel_event: threading.Event
    cancel_async: asyncio.Event
    task: asyncio.Task[CheckOutcome] | None = None


class VerificationManager:
    """Schedules verification runs: at most one running check per project root."""

    def __init__(
        self,
        emit: Callable[[str, Mapping[str, Any]], Any],
        *,
        runner: CheckRunner = run_check,
    ):
        self._emit = emit
        self._runner = runner
        self._active: dict[str, _ActiveRun] = {}
        self._root_locks: dict[str, asyncio.Lock] = {}

    def start(self, session_id: str, check: Check) -> asyncio.Task[CheckOutcome]:
        """Cancel any existing run for ``session_id`` and start ``check`` asynchronously."""
        previous = self._active.get(session_id)
        if previous is not None:
            previous.cancel_event.set()
            previous.cancel_async.set()
        run = _ActiveRun(
            session_id=session_id,
            root_key=normalize_path(check.root),
            cancel_event=threading.Event(),
            cancel_async=asyncio.Event(),
        )
        lock = self._root_locks.setdefault(run.root_key, asyncio.Lock())
        task = asyncio.create_task(self._execute(run, check, lock, previous))
        run.task = task
        self._active[session_id] = run
        return task

    async def run(self, session_id: str, check: Check) -> CheckOutcome:
        return await self.start(session_id, check)

    def trigger_cancel(self, session_id: str) -> None:
        """Signal cancellation without awaiting (safe from synchronous lifecycle paths)."""
        run = self._active.get(session_id)
        if run is not None:
            run.cancel_event.set()
            run.cancel_async.set()

    async def cancel(self, session_id: str) -> None:
        run = self._active.get(session_id)
        if run is None:
            return
        run.cancel_event.set()
        run.cancel_async.set()
        if run.task is not None:
            await asyncio.gather(run.task, return_exceptions=True)

    async def cancel_all(self) -> None:
        runs = list(self._active.values())
        for run in runs:
            run.cancel_event.set()
            run.cancel_async.set()
        tasks = [run.task for run in runs if run.task is not None]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _execute(
        self,
        run: _ActiveRun,
        check: Check,
        lock: asyncio.Lock,
        previous: _ActiveRun | None,
    ) -> CheckOutcome:
        acquired = False
        try:
            if previous is not None and previous.task is not None:
                with suppress(Exception, asyncio.CancelledError):
                    await previous.task
            if run.cancel_event.is_set():
                return CheckOutcome(s.VERIFICATION_CANCELLED, check.command, None, 0, "")

            waiter = asyncio.create_task(lock.acquire())
            canceller = asyncio.create_task(run.cancel_async.wait())
            try:
                _done, pending = await asyncio.wait({waiter, canceller}, return_when=asyncio.FIRST_COMPLETED)
                for p in pending:
                    p.cancel()
                for p in pending:
                    with suppress(asyncio.CancelledError):
                        await p
                if waiter.done() and not waiter.cancelled():
                    acquired = True
            except BaseException:
                if not waiter.done():
                    waiter.cancel()
                if not canceller.done():
                    canceller.cancel()
                with suppress(asyncio.CancelledError):
                    await waiter
                with suppress(asyncio.CancelledError):
                    await canceller
                if waiter.done() and not waiter.cancelled():
                    acquired = True
                raise

            if not acquired or run.cancel_event.is_set():
                return CheckOutcome(s.VERIFICATION_CANCELLED, check.command, None, 0, "")

            self._emit(
                run.session_id,
                {
                    "sessionUpdate": s.VERIFICATION,
                    "state": s.VERIFICATION_RUNNING,
                    "command": check.command,
                    "exitCode": None,
                    "durationMs": 0,
                    "tail": "",
                },
            )
            try:
                outcome = await asyncio.to_thread(self._runner, check, cancel_event=run.cancel_event)
            except Exception as e:
                outcome = CheckOutcome(
                    s.VERIFICATION_ERROR,
                    check.command,
                    None,
                    0,
                    f"Kontrol hatası: {type(e).__name__}",
                )
            self._emit(run.session_id, outcome.to_update())
            return outcome
        finally:
            if acquired:
                lock.release()
            if self._active.get(run.session_id) is run:
                self._active.pop(run.session_id, None)
