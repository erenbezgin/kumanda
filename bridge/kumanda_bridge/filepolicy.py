"""File access policy: syntax checks, protected bridge paths, judgement and ``open_checked``.

Every file operation goes through ``open_checked``: syntax check (no disk I/O),
lexical root check (no disk I/O), Win32 open + ``GetFinalPathNameByHandleW``,
``judge()`` on the final path, and hard-link enumeration whenever
``nNumberOfLinks > 1``.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from . import config as config_module
from . import rules
from . import winfs
from .config import Config, PathNotAllowed

# Blocked reasons (TASARIM.md §4.3, §4.4).
BLOCKED_SECRET = rules.NEVER_SECRET
BLOCKED_GIT = rules.NEVER_GIT_INTERNALS
BLOCKED_BRIDGE = "bridge_files"
BLOCKED_TEMP = "temp"
BLOCKED_HARD_LINK = "hard_link"
BLOCKED_OUTSIDE = "outside"

BLOCKED_MESSAGES: dict[str, str] = {
    BLOCKED_SECRET: "Gizli dosyalara erişilemez",
    BLOCKED_GIT: ".git klasörüne erişilemez",
    BLOCKED_BRIDGE: "Köprü dosyalarına erişilemez",
    BLOCKED_TEMP: "Geçici klasörlere (TEMP) erişilemez",
    BLOCKED_HARD_LINK: "İzin verilmeyen bir konuma sabit bağlantısı olan dosyaya erişilemez",
    BLOCKED_OUTSIDE: "İzinli klasörlerin dışına çıkan bağlantıya erişilemez",
}

MAX_PATH_CHARS = 1000
MAX_COMPONENT_CHARS = 255
DEFAULT_MAX_EDIT_BYTES = 524_288
DEFAULT_MAX_TRANSFER_BYTES = 104_857_600
DEFAULT_CHUNK_BYTES = 262_144

_FORBIDDEN_CHARS = frozenset('<>"|?*')
_DEVICE_DIGITS = "0123456789\u00b9\u00b2\u00b3"  # 0-9 and superscript ¹²³
_DEVICE_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "CONIN$",
        "CONOUT$",
        *(f"COM{d}" for d in _DEVICE_DIGITS),
        *(f"LPT{d}" for d in _DEVICE_DIGITS),
    }
)
_SPLIT_SEPS = re.compile(r"[\\/]")
_SPLIT_MULTI_SEPS = re.compile(r"[\\/]+")


class Blocked(Exception):
    """Path lies inside allowed_roots but is blocked by file policy (JSON-RPC -32011)."""

    def __init__(self, reason: str, message: str | None = None) -> None:
        self.reason = reason
        super().__init__(message or BLOCKED_MESSAGES.get(reason, "Dosya erişimi engellendi"))


@dataclass(frozen=True)
class Protected:
    """Normalised paths the file API must not read/touch or must not modify."""

    no_access: tuple[str, ...] = ()
    no_write: tuple[str, ...] = ()


@dataclass(frozen=True)
class FileContext:
    """Policy inputs shared by every file operation."""

    roots: tuple[str, ...]
    protected: Protected = field(default_factory=Protected)
    max_edit_bytes: int = DEFAULT_MAX_EDIT_BYTES
    max_transfer_bytes: int = DEFAULT_MAX_TRANSFER_BYTES
    chunk_bytes: int = DEFAULT_CHUNK_BYTES
    resolved_roots: tuple[str, ...] = field(init=False)

    def __post_init__(self) -> None:
        roots_tuple = tuple(self.roots)
        object.__setattr__(self, "roots", roots_tuple)
        object.__setattr__(self, "resolved_roots", tuple(os.path.realpath(r) for r in roots_tuple))

    @classmethod
    def from_config(cls, cfg: Config) -> FileContext:
        max_mb = getattr(cfg, "files_max_transfer_mb", 100)
        return cls(
            roots=cfg.allowed_roots,
            protected=protected_paths(cfg),
            max_transfer_bytes=int(max_mb) * 1024 * 1024,
        )


@dataclass
class CheckedFile:
    """An open, policy-verified handle and its handle-derived metadata."""

    handle: winfs.Handle
    final: str
    size: int
    mtime_ns: int
    is_dir: bool = False
    attributes: int = 0
    n_links: int = 1

    def close(self) -> None:
        self.handle.close()

    def __enter__(self) -> CheckedFile:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


# ------------------------------------------------------------------ syntax


def _is_ascii_letter(ch: str) -> bool:
    return ("A" <= ch <= "Z") or ("a" <= ch <= "z")


def check_syntax(path: object) -> str:
    """Validate path syntax with zero disk access; refuses, never repairs."""
    if not isinstance(path, str) or not path:
        raise PathNotAllowed("Geçersiz dosya yolu")
    if len(path) > MAX_PATH_CHARS:
        raise PathNotAllowed("Dosya yolu çok uzun")
    # Refuse NUL, ASCII control characters (0x00-0x1F, 0x7F) and forbidden characters.
    for ch in path:
        code = ord(ch)
        if code < 0x20 or code == 0x7F or ch in _FORBIDDEN_CHARS:
            raise PathNotAllowed("Dosya yolu geçersiz karakter içeriyor")
    # Refuse UNC, device prefixes (\\?\, \\.\) and any doubled/mixed separators.
    if "\\\\" in path or "//" in path or "\\/" in path or "/\\" in path:
        raise PathNotAllowed("Dosya yolu geçersiz biçimde")
    # Must begin with an ASCII drive letter, colon and separator (X:\...).
    if len(path) < 3 or not _is_ascii_letter(path[0]) or path[1] != ":" or path[2] not in ("\\", "/"):
        raise PathNotAllowed("Dosya yolu mutlak bir Windows yolu olmalı")
    # No second colon after the drive letter (blocks ADS and ::$DATA).
    if ":" in path[2:]:
        raise PathNotAllowed("Dosya yolu geçersiz ':' karakteri içeriyor")

    rest = path[3:]
    if not rest:
        return path
    if rest.endswith(("\\", "/")):
        rest = rest[:-1]
    for part in _SPLIT_SEPS.split(rest):
        if not part:
            raise PathNotAllowed("Dosya yolu boş bileşen içeriyor")
        if len(part) > MAX_COMPONENT_CHARS:
            raise PathNotAllowed("Dosya veya klasör adı çok uzun")
        if part in (".", ".."):
            raise PathNotAllowed("Dosya yolu '.' veya '..' içeremez")
        if part.endswith((".", " ")):
            raise PathNotAllowed("Dosya veya klasör adı nokta veya boşlukla bitemez")
        stem = part.partition(".")[0].rstrip(" ").upper()
        if stem in _DEVICE_NAMES:
            raise PathNotAllowed("Aygıt adları dosya yolu olarak kullanılamaz")
    return path


# --------------------------------------------------------------- protected


def _norm_lexical(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.normpath(os.fspath(path)))


def _norm_real(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.realpath(os.fspath(path)))


def _unique_norm_paths(paths: Sequence[str | os.PathLike[str]]) -> tuple[str, ...]:
    out: list[str] = []
    seen: set[str] = set()
    for p in paths:
        for norm in (_norm_real(p), _norm_lexical(os.path.abspath(os.fspath(p)))):
            if norm and norm not in seen:
                seen.add(norm)
                out.append(norm)
    return tuple(out)


def protected_paths(config: Config) -> Protected:
    """Paths that must never be accessed (config/data_dir) or modified (bridge/Python runtime)."""
    no_access_raw: list[str | os.PathLike[str]] = [config.data_dir, config_module.DEFAULT_CONFIG_PATH]
    if config.source_path is not None:
        no_access_raw.append(config.source_path)

    no_write_raw: list[str | os.PathLike[str]] = [
        config_module.BRIDGE_DIR,
        sys.prefix,
        sys.base_prefix,
    ]
    if getattr(sys, "frozen", False):
        no_write_raw.append(Path(sys.executable).resolve().parent)
        meipass = getattr(sys, "_MEIPASS", None)
        if isinstance(meipass, str) and meipass:
            no_write_raw.append(meipass)

    return Protected(
        no_access=_unique_norm_paths(no_access_raw),
        no_write=_unique_norm_paths(no_write_raw),
    )


# ------------------------------------------------------------------- judge


def _is_inside_norm(candidate_n: str, base_n: str) -> bool:
    try:
        return os.path.commonpath([base_n, candidate_n]) == base_n
    except ValueError:  # different drives
        return False


def _inside_any_lexical(path: str, bases: Sequence[str]) -> bool:
    candidate_n = _norm_lexical(path)
    return any(_is_inside_norm(candidate_n, _norm_lexical(b)) for b in bases)


def is_inside_roots(path: str, roots: Sequence[str]) -> bool:
    """True when ``path`` lies inside one of ``roots`` (normalised lexical comparison)."""
    return _inside_any_lexical(path, roots)


def _has_git_component(path: str) -> bool:
    return any(rules._windows_name(p) == ".git" for p in _SPLIT_MULTI_SEPS.split(path) if p)


def _is_secret_under_root(final: str, final_n: str, root_n: str) -> bool:
    if rules.is_secret(final):
        return True
    rel = os.path.relpath(final_n, root_n)
    if rel == ".":
        return False
    parts = [p for p in _SPLIT_MULTI_SEPS.split(rel) if p and p != "."]
    # Judge every root-relative parent so files inside e.g. credentials/ are blocked too.
    for i in range(1, len(parts) + 1):
        if rules.is_secret("\\".join(parts[:i])):
            return True
    return False


def judge(final: str, roots: Sequence[str], protected: Protected, *, write: bool = False) -> None:
    """Judge an already-resolved final path; raises ``PathNotAllowed`` or ``Blocked``."""
    if not roots:
        raise PathNotAllowed("İzinli klasör (allowed_roots) tanımlı değil")

    final_n = _norm_lexical(final)
    matched_roots: list[str] = []
    for root in roots:
        # Roots are resolved once, at startup. One that has since become a link elsewhere
        # no longer counts.
        root_n = _norm_lexical(root)
        if _is_inside_norm(final_n, root_n) and _norm_real(root) == root_n:
            matched_roots.append(root_n)
    if not matched_roots:
        raise PathNotAllowed("Yol izinli klasörlerin dışında")

    # Always called through the config module so tests can replace config.temp_check.
    if config_module.temp_check(final):
        raise Blocked(BLOCKED_TEMP)

    if any(_is_inside_norm(final_n, p) for p in protected.no_access):
        raise Blocked(BLOCKED_BRIDGE)

    if _has_git_component(final):
        raise Blocked(BLOCKED_GIT)

    for root_n in matched_roots:
        if _is_secret_under_root(final, final_n, root_n):
            raise Blocked(BLOCKED_SECRET)

    if write and any(_is_inside_norm(final_n, p) for p in protected.no_write):
        raise Blocked(BLOCKED_BRIDGE, "Köprü veya çalışma ortamı dosyaları değiştirilemez")


# ------------------------------------------------------------ open_checked


def _strip_extended_or_none(path: str) -> str | None:
    if path[:8].upper() == "\\\\?\\UNC\\":
        return None
    stripped = path[4:] if path.startswith("\\\\?\\") else path
    if len(stripped) < 3 or not _is_ascii_letter(stripped[0]) or stripped[1:3] != ":\\":
        return None
    return stripped


def _judge_missing_or_denied(checked_path: str, ctx: FileContext, *, write: bool, denied: bool) -> None:
    """Ensure missing/locked paths behind escaping links or blocked folders return the right verdict."""
    # If CreateFileW failed with access/sharing error, an attribute-only handle may still resolve it.
    if denied:
        try:
            with winfs.open_handle(
                checked_path,
                winfs.FILE_READ_ATTRIBUTES,
                winfs.FILE_SHARE_ALL,
                winfs.OPEN_EXISTING,
                winfs.FILE_FLAG_BACKUP_SEMANTICS,
            ) as attr_h:
                try:
                    final = winfs.final_path(attr_h)
                except winfs.NonLocalFinalPath as e:
                    raise PathNotAllowed("Ağ paylaşımı veya sürücü harfi olmayan yol engellendi") from e
                judge(final, ctx.resolved_roots, ctx.protected, write=write)
                info = winfs.file_info(attr_h)
                if not info.is_dir and info.n_links > 1:
                    for name in winfs.link_names(final):
                        try:
                            judge(name, ctx.resolved_roots, ctx.protected, write=write)
                        except (PathNotAllowed, Blocked) as e:
                            raise Blocked(BLOCKED_HARD_LINK) from e
                return
        except (PathNotAllowed, Blocked):
            raise
        except OSError:
            pass

    # Walk up to the nearest existing ancestor, resolve its final path, and judge ancestor + tail.
    cur = checked_path.rstrip("\\/") if len(checked_path) > 3 else checked_path
    tail: list[str] = []
    while True:
        parent, leaf = os.path.split(cur)
        if not leaf or parent == cur:
            break
        tail.append(leaf)
        cur = parent
        try:
            with winfs.open_handle(
                cur,
                winfs.FILE_READ_ATTRIBUTES,
                winfs.FILE_SHARE_ALL,
                winfs.OPEN_EXISTING,
                winfs.FILE_FLAG_BACKUP_SEMANTICS,
            ) as ancestor_h:
                try:
                    ancestor_final = winfs.final_path(ancestor_h)
                except winfs.NonLocalFinalPath as e:
                    raise PathNotAllowed("Ağ paylaşımı veya sürücü harfi olmayan yol engellendi") from e
        except (PathNotAllowed, Blocked):
            raise
        except OSError:
            continue
        candidate = os.path.join(ancestor_final, *reversed(tail))
        judge(candidate, ctx.resolved_roots, ctx.protected, write=write)
        break

    # Also catch broken links whose target points outside roots or to a blocked location.
    try:
        real = os.path.realpath(checked_path)
    except OSError:
        return
    stripped = _strip_extended_or_none(real)
    if stripped is None:
        raise PathNotAllowed("Ağ paylaşımı veya sürücü harfi olmayan yol engellendi")
    judge(stripped, ctx.resolved_roots, ctx.protected, write=write)


def open_checked(
    path: object,
    ctx: FileContext,
    *,
    write: bool = False,
    access: int = winfs.GENERIC_READ,
    share: int = winfs.FILE_SHARE_ALL,
    flags: int = 0,
) -> CheckedFile:
    """Open ``path`` safely and judge its final path and every hard link name."""
    # 1. Syntax check (no disk access).
    checked_path = check_syntax(path)

    # 2. Lexical root containment before touching the disk.
    if not ctx.roots:
        raise PathNotAllowed("İzinli klasör (allowed_roots) tanımlı değil")
    if not (_inside_any_lexical(checked_path, ctx.roots) or _inside_any_lexical(checked_path, ctx.resolved_roots)):
        raise PathNotAllowed("Yol izinli klasörlerin dışında")

    # 3. Open following links and resolve final path from the handle.
    try:
        handle = winfs.open_handle(
            checked_path,
            access,
            share,
            winfs.OPEN_EXISTING,
            winfs.FILE_FLAG_BACKUP_SEMANTICS | flags,
        )
    except FileNotFoundError:
        _judge_missing_or_denied(checked_path, ctx, write=write, denied=False)
        raise
    except PermissionError:
        _judge_missing_or_denied(checked_path, ctx, write=write, denied=True)
        raise

    try:
        try:
            final = winfs.final_path(handle)
        except winfs.NonLocalFinalPath as e:
            raise PathNotAllowed("Ağ paylaşımı veya sürücü harfi olmayan yol engellendi") from e

        # 4. Judge the resolved final path.
        judge(final, ctx.resolved_roots, ctx.protected, write=write)

        # 5. Stat from this handle; if hard-linked, every link name must also be allowed.
        info = winfs.file_info(handle)
        if not info.is_dir and info.n_links > 1:
            for name in winfs.link_names(final):
                try:
                    judge(name, ctx.resolved_roots, ctx.protected, write=write)
                except (PathNotAllowed, Blocked) as e:
                    raise Blocked(BLOCKED_HARD_LINK) from e

        return CheckedFile(
            handle=handle,
            final=final,
            size=info.size,
            mtime_ns=info.mtime_ns,
            is_dir=info.is_dir,
            attributes=info.attributes,
            n_links=info.n_links,
        )
    except BaseException:
        handle.close()
        raise
