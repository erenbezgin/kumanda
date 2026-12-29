"""PC-only feature switches and terminal pairing key storage (TASARIM §1, §2).

Both switches default to off. Missing, unreadable or malformed ``switches.json``
files always fail closed (all off). ``save`` writes atomically and is only
called from the PC-side CLI (``__main__.py``) and the desktop app — never from
any WebSocket/RPC server module.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import secrets
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

SWITCHES_FILE_NAME = "switches.json"
TERMINAL_KEY_FILE_NAME = "terminal.key"
TERMINAL_KEY_BYTES = 32  # 256 bits of entropy
TERMINAL_QR_PREFIX = "kumanda-terminal:1:"

_MAX_SWITCHES_BYTES = 4096
_VALID_SWITCH_KEYS = frozenset({"files_write", "terminal"})
_KEY_ALPHABET = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


@dataclass(frozen=True)
class Switches:
    files_write: bool = False
    terminal: bool = False


def _atomic_write_text(path: Path, content: str, *, prefix: str) -> None:
    """Write ``content`` to a unique temp file in ``path.parent``, fsync, and atomically replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            fd = -1
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if fd >= 0:
            with suppress(OSError):
                os.close(fd)
        with suppress(OSError):
            tmp.unlink()
        raise
    try:
        os.chmod(path, 0o600)
    except OSError:  # best effort; Windows ignores most POSIX mode bits
        pass


def load(data_dir: Path) -> Switches:
    """Read ``<data_dir>/switches.json``; any problem returns both switches off."""
    path = data_dir / SWITCHES_FILE_NAME
    try:
        if path.stat().st_size > _MAX_SWITCHES_BYTES:
            return Switches()
        raw = path.read_bytes().decode("utf-8")
        data = json.loads(raw)
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):  # "[[[[…" recurses
        return Switches()
    if not isinstance(data, dict) or not set(data).issubset(_VALID_SWITCH_KEYS):
        return Switches()
    files_write = data.get("files_write", False)
    terminal = data.get("terminal", False)
    if not isinstance(files_write, bool) or not isinstance(terminal, bool):
        return Switches()
    return Switches(files_write=files_write, terminal=terminal)


def save(data_dir: Path, switches: Switches) -> None:
    """Atomically persist ``switches`` to ``<data_dir>/switches.json``."""
    if (
        not isinstance(switches, Switches)
        or not isinstance(switches.files_write, bool)
        or not isinstance(switches.terminal, bool)
    ):
        raise TypeError("switches must be a Switches instance with boolean fields")
    payload = json.dumps(
        {"files_write": switches.files_write, "terminal": switches.terminal},
        indent=2,
    ) + "\n"
    _atomic_write_text(data_dir / SWITCHES_FILE_NAME, payload, prefix=".switches-")


# --------------------------------------------------------------- terminal key


def generate_terminal_key() -> str:
    """Generate 32 random bytes encoded as unpadded base64url."""
    return secrets.token_urlsafe(TERMINAL_KEY_BYTES)


def _looks_like_terminal_key(value: str) -> bool:
    if not value or len(value) > 128:
        return False
    stripped = value.rstrip("=")
    if len(value) - len(stripped) > 2 or not stripped or not set(stripped) <= _KEY_ALPHABET:
        return False
    padded = stripped + "=" * (-len(stripped) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (binascii.Error, ValueError):
        return False
    return len(raw) == TERMINAL_KEY_BYTES


def read_terminal_key(data_dir: Path) -> str | None:
    """Return the saved terminal key, or None if missing, unreadable or invalid."""
    try:
        value = (data_dir / TERMINAL_KEY_FILE_NAME).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return value if _looks_like_terminal_key(value) else None


def load_or_create_terminal_key(data_dir: Path, *, rotate: bool = False) -> tuple[str, bool]:
    """Return ``(key, created)``; creates or replaces ``<data_dir>/terminal.key`` atomically."""
    if not rotate:
        existing = read_terminal_key(data_dir)
        if existing is not None:
            return existing, False
    key = generate_terminal_key()
    _atomic_write_text(data_dir / TERMINAL_KEY_FILE_NAME, key + "\n", prefix=".terminal-key-")
    return key, True


def delete_terminal_key(data_dir: Path) -> bool:
    """Delete ``<data_dir>/terminal.key`` if it exists; True if a file was removed."""
    try:
        (data_dir / TERMINAL_KEY_FILE_NAME).unlink()
        return True
    except FileNotFoundError:
        return False


def terminal_qr_payload(key: str) -> str:
    """Format the terminal pairing QR string ``kumanda-terminal:1:<key>``."""
    return f"{TERMINAL_QR_PREFIX}{key}"
