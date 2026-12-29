"""Bridge configuration: config.toml loading, allowed_roots checks, CLI discovery."""

from __future__ import annotations

import logging
import os
import re
import shutil
import stat
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:  # Python 3.10
    import tomli as tomllib

log = logging.getLogger(__name__)

BRIDGE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = BRIDGE_DIR / "config.toml"
EXAMPLE_CONFIG_PATH = BRIDGE_DIR / "config.example.toml"

DEFAULT_SETTING_SOURCES = ("user", "project", "local")
VALID_SETTING_SOURCES = frozenset(DEFAULT_SETTING_SOURCES)
# bypassPermissions is deliberately not allowed: it would skip every approval.
VALID_PERMISSION_MODES = frozenset({"default", "acceptEdits", "plan"})
# The Python SDK refuses to run batch shims on Windows (see FINDINGS.md).
BATCH_SUFFIXES = (".cmd", ".bat", ".ps1")
# folders/list returns at most this many subfolders.
MAX_FOLDER_ENTRIES = 500
# Approval modes, least to most automatic (PLAN.md, AŞAMA 5).
APPROVAL_MODES = ("ask", "edits", "all")
# Ports `tailscale serve` can publish HTTPS on.
TAILSCALE_HTTPS_PORTS = (443, 8443, 10000)
# A Tailscale login name: an e-mail address, or e.g. "name@github".
_LOGIN = re.compile(r"[^\s@]{1,128}@[^\s@]{1,128}")
TERMINAL_SHELLS = ("powershell", "pwsh")
# Keys someone might expect to turn a feature on. They are ignored: the switches
# live in <data_dir>/switches.json and only the PC can change them.
_NOT_A_SWITCH = (("files", "write_enabled", "files-write"), ("terminal", "enabled", "terminal"))


class ConfigError(ValueError):
    """Invalid or unusable configuration."""


class PathNotAllowed(PermissionError):
    """A session working directory is invalid or outside allowed_roots."""


@dataclass(frozen=True)
class Config:
    allowed_roots: tuple[str, ...] = ()
    host: str = "127.0.0.1"
    port: int = 8765
    cli_path: str | None = None
    setting_sources: tuple[str, ...] = DEFAULT_SETTING_SOURCES
    permission_mode: str = "default"
    permission_timeout_seconds: float = 600.0
    data_dir: Path = BRIDGE_DIR / ".data"
    replay_limit: int = 200
    source_path: Path | None = None
    codex_cli_path: str | None = None
    gemini_cli_path: str | None = None
    gemini_node_path: str | None = None
    antigravity_cli_path: str | None = None
    # [approvals]: the most automatic mode a session may use, and extra never-auto rules.
    max_approval_mode: str = "all"
    never_auto_commands: tuple[str, ...] = ()
    never_auto_paths: tuple[str, ...] = ()
    # [tailscale]: used with --tailscale (AŞAMA 6).
    tailscale_cli_path: str | None = None
    tailscale_https_port: int = 443
    tailscale_local_port: int = 8766
    # Empty: only this computer's own Tailscale account.
    tailscale_allowed_logins: tuple[str, ...] = ()
    tailscale_verify_peer: bool = True
    tailscale_wait_seconds: float = 60.0
    # [files]: limits only; whether file changes are allowed is a PC-side switch.
    files_max_transfer_mb: int = 100
    # [terminal]: limits only; whether the terminal is on is a PC-side switch.
    terminal_shell: str = "powershell"
    terminal_idle_minutes: int = 10
    terminal_max_tabs: int = 4
    terminal_scrollback_kb: int = 1024


# --------------------------------------------------------------------------- paths


def _expand(path: str) -> str:
    return os.path.expanduser(os.path.expandvars(path))


def normalize_path(path: str | os.PathLike[str]) -> str:
    """Resolve symlinks/junctions and '..', then normalise case (Windows)."""
    return os.path.normcase(os.path.realpath(_expand(os.fspath(path))))


def unchanged_roots(roots: Sequence[str]) -> list[str]:
    """The roots that still are where they were when the config was loaded (stored resolved).

    A root since replaced by a junction or link would otherwise move the fence with it.
    """
    return [r for r in roots if normalize_path(r) == os.path.normcase(os.path.abspath(r))]


def is_path_allowed(path: str | os.PathLike[str], roots: Sequence[str]) -> bool:
    """True if `path` is one of `roots` or inside one. Empty roots allow nothing.

    Compares whole path components (commonpath), never string prefixes, so
    ``C:/projects-evil`` is not inside ``C:/projects``.
    """
    if not roots:
        return False
    candidate = normalize_path(path)
    for root in roots:
        root_n = normalize_path(root)
        try:
            if os.path.commonpath([root_n, candidate]) == root_n:
                return True
        except ValueError:  # different drives
            continue
    return False


# ------------------------------------------------------------------ temp folders


def system_temp_dirs(env: Mapping[str, str] | None = None) -> list[str]:
    """This machine's temporary folders (%TEMP%, %TMP%, AppData\\Local\\Temp, Windows\\Temp)."""
    env = os.environ if env is None else env
    candidates = [tempfile.gettempdir(), env.get("TEMP"), env.get("TMP")]
    if env.get("LOCALAPPDATA"):
        candidates.append(os.path.join(env["LOCALAPPDATA"], "Temp"))
    if env.get("SystemRoot"):
        candidates.append(os.path.join(env["SystemRoot"], "Temp"))
    return [c for c in dict.fromkeys(candidates) if c]


_APPDATA_TEMP = re.compile(r"(^|[\\/])appdata[\\/]local[\\/]temp([\\/]|$)")


def is_temp_path(
    path: str | os.PathLike[str], temp_dirs: Sequence[str] | None = None, *, any_user_temp: bool = True
) -> bool:
    """True inside a temporary folder: this machine's, or any user's ``AppData\\Local\\Temp``.

    agy writes files there without asking (FINDINGS.md §5), so sessions must
    never run in one.
    """
    dirs = system_temp_dirs() if temp_dirs is None else temp_dirs
    if is_path_allowed(path, dirs):
        return True
    return any_user_temp and bool(_APPDATA_TEMP.search(normalize_path(path)))


# Tests replace this: pytest's own folders live under %TEMP%.
temp_check = is_temp_path


def resolve_session_cwd(cwd: object, roots: Sequence[str]) -> str:
    """Validate a requested session directory and return its real path."""
    if not roots:
        raise PathNotAllowed(
            "allowed_roots boş: config.toml'a en az bir klasör eklenmeden hiçbir oturum açılamaz"
        )
    if not isinstance(cwd, str) or not cwd.strip():
        raise PathNotAllowed("cwd boş olamaz")
    expanded = _expand(cwd.strip())
    if not os.path.isabs(expanded):
        raise PathNotAllowed("cwd mutlak bir yol olmalı")
    real = os.path.realpath(expanded)
    roots = unchanged_roots(roots)
    if not os.path.isdir(real):
        raise PathNotAllowed(f"klasör bulunamadı: {cwd}")
    if not is_path_allowed(real, roots):
        raise PathNotAllowed(f"klasör izinli kökler (allowed_roots) dışında: {cwd}")
    if temp_check(real):
        raise PathNotAllowed(f"geçici klasörlerde (TEMP) oturum açılamaz: {cwd}")
    return real


def _folder_name(path: str) -> str:
    return os.path.basename(path.rstrip("\\/")) or path  # a drive root like D:\ has no basename


def _is_hidden(entry: os.DirEntry[str]) -> bool:
    if entry.name.startswith("."):
        return True
    attributes = getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)  # Windows only
    return bool(attributes & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM))


def list_folders(path: object, roots: Sequence[str], limit: int = MAX_FOLDER_ENTRIES) -> dict[str, Any]:
    """Folders a client can pick for session/new (the ``folders/list`` extension).

    Without a path: the allowed roots themselves. With a path inside a root:
    its subfolders, sorted by name, without hidden ones and without links
    that lead outside the roots. ``parent`` is None at a root.
    """
    if path is None:
        folders = [{"name": _folder_name(root), "path": root} for root in roots]
        return {"path": None, "parent": None, "folders": folders, "truncated": False}
    real = resolve_session_cwd(path, roots)  # raises PathNotAllowed
    found: list[dict[str, str]] = []
    try:
        with os.scandir(real) as entries:
            for entry in entries:
                try:
                    if _is_hidden(entry) or not entry.is_dir():
                        continue
                except OSError:  # broken link, access denied
                    continue
                child = os.path.join(real, entry.name)
                if is_path_allowed(child, roots):
                    found.append({"name": entry.name, "path": child})
    except OSError as e:
        raise PathNotAllowed(f"klasör okunamadı: {path}") from e
    found.sort(key=lambda folder: folder["name"].casefold())
    parent = os.path.dirname(real)
    at_root = parent == real or not is_path_allowed(parent, roots)
    return {
        "path": real,
        "parent": None if at_root else parent,
        "folders": found[:limit],
        "truncated": len(found) > limit,
    }


# ----------------------------------------------------------------------- CLI path


def candidate_cli_paths(
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    is_windows: bool | None = None,
) -> list[Path]:
    """Native Claude Code executables to try, in FINDINGS.md order."""
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    windows = os.name == "nt" if is_windows is None else is_windows
    paths: list[Path] = []
    if windows:
        appdata = env.get("APPDATA")
        if appdata:
            paths.append(
                Path(appdata) / "npm" / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
            )
        paths.append(home / ".local" / "bin" / "claude.exe")
    else:
        paths.append(home / ".local" / "bin" / "claude")
        paths.append(home / ".claude" / "local" / "claude")
    return paths


def find_cli_path(
    configured: str | None,
    *,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    which: Callable[[str], str | None] = shutil.which,
    is_windows: bool | None = None,
) -> tuple[str | None, str]:
    """Return ``(path, source)``; source is config, auto, path or sdk (= let the SDK search)."""
    windows = os.name == "nt" if is_windows is None else is_windows
    if configured:
        path = Path(_expand(configured))
        if windows and path.suffix.lower() in BATCH_SUFFIXES:
            raise ConfigError(
                f"claude.cli_path bir {path.suffix} dosyası; SDK bunları Windows'ta çalıştırmaz. "
                "claude.exe yolunu verin."
            )
        if not path.is_file():
            raise ConfigError(f"claude.cli_path bulunamadı: {configured}")
        return str(path), "config"
    for candidate in candidate_cli_paths(env, home, windows):
        if candidate.is_file():
            return str(candidate), "auto"
    found = which("claude.exe" if windows else "claude")
    if found and Path(found).suffix.lower() not in BATCH_SUFFIXES:
        return found, "path"
    return None, "sdk"


# ------------------------------------------------------------------------ loading


def _table(raw: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    value = raw.get(name, {})
    if not isinstance(value, Mapping):
        raise ConfigError(f"[{name}] bir tablo olmalı")
    return value


def _number(table: Mapping[str, Any], key: str, default: float, *, integer: bool) -> Any:
    value = table.get(key, default)
    allowed = (int,) if integer else (int, float)
    if isinstance(value, bool) or not isinstance(value, allowed):
        raise ConfigError(f"{key} bir {'tam sayı' if integer else 'sayı'} olmalı")
    return value


def _string(table: Mapping[str, Any], key: str, default: str) -> str:
    value = table.get(key, default)
    if not isinstance(value, str):
        raise ConfigError(f"{key} bir metin olmalı")
    return value


def _bool(table: Mapping[str, Any], key: str, default: bool) -> bool:
    value = table.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"{key} true ya da false olmalı")
    return value


def _string_list(table: Mapping[str, Any], key: str, default: Sequence[str]) -> list[str]:
    value = table.get(key, list(default))
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{key} bir metin listesi olmalı")
    return value


def _ranged(table: Mapping[str, Any], section: str, key: str, default: int, low: int, high: int) -> int:
    value = _number(table, key, default, integer=True)
    if not low <= value <= high:
        raise ConfigError(f"{section}.{key} {low}-{high} arasında olmalı")
    return value


def parse_config(
    raw: Mapping[str, Any],
    *,
    base_dir: Path = BRIDGE_DIR,
    source_path: Path | None = None,
) -> Config:
    roots: list[str] = []
    for entry in _string_list(raw, "allowed_roots", []):
        expanded = _expand(entry)
        if not os.path.isabs(expanded):
            raise ConfigError(f"allowed_roots mutlak yollardan oluşmalı: {entry!r}")
        if not os.path.isdir(expanded):
            log.warning("allowed_roots: klasör yok, yok sayılıyor: %s", entry)
            continue
        real = os.path.realpath(expanded)
        if temp_check(real):
            raise ConfigError(
                f"allowed_roots geçici bir klasör (TEMP) olamaz: {entry!r}. Antigravity (agy) oradaki "
                "dosya yazmalarını onay sormadan yapıyor (FINDINGS.md §5); kalıcı bir proje klasörü verin."
            )
        if normalize_path(real) not in {normalize_path(r) for r in roots}:
            roots.append(real)

    server = _table(raw, "server")
    host = _string(server, "host", "127.0.0.1").strip()
    if not host:
        raise ConfigError("server.host boş olamaz")
    port = _number(server, "port", 8765, integer=True)
    if not 1 <= port <= 65535:
        raise ConfigError("server.port 1-65535 arasında olmalı")

    claude = _table(raw, "claude")
    cli_path = _string(claude, "cli_path", "").strip() or None
    setting_sources = _string_list(claude, "setting_sources", DEFAULT_SETTING_SOURCES)
    bad = [s for s in setting_sources if s not in VALID_SETTING_SOURCES]
    if bad:
        raise ConfigError(f"claude.setting_sources geçersiz: {bad} (geçerli: user, project, local)")
    permission_mode = _string(claude, "permission_mode", "default")
    if permission_mode not in VALID_PERMISSION_MODES:
        raise ConfigError(
            f"claude.permission_mode geçersiz: {permission_mode!r} "
            f"(geçerli: {', '.join(sorted(VALID_PERMISSION_MODES))})"
        )

    codex = _table(raw, "codex")
    codex_cli_path = _string(codex, "cli_path", "").strip() or None
    gemini = _table(raw, "gemini")
    gemini_cli_path = _string(gemini, "cli_path", "").strip() or None
    gemini_node_path = _string(gemini, "node_path", "").strip() or None
    antigravity = _table(raw, "antigravity")
    antigravity_cli_path = _string(antigravity, "cli_path", "").strip() or None

    approvals = _table(raw, "approvals")
    max_mode = _string(approvals, "max_mode", "all")
    if max_mode not in APPROVAL_MODES:
        raise ConfigError(f"approvals.max_mode geçersiz: {max_mode!r} (geçerli: {', '.join(APPROVAL_MODES)})")
    never_commands = _string_list(approvals, "never_auto_commands", [])
    for pattern in never_commands:
        try:
            re.compile(pattern)
        except re.error as e:
            raise ConfigError(f"approvals.never_auto_commands: geçersiz düzenli ifade {pattern!r}: {e}") from e
    never_paths = [p for p in _string_list(approvals, "never_auto_paths", []) if p.strip()]

    tailscale = _table(raw, "tailscale")
    ts_cli_path = _string(tailscale, "cli_path", "").strip() or None
    ts_https_port = _number(tailscale, "https_port", 443, integer=True)
    if ts_https_port not in TAILSCALE_HTTPS_PORTS:
        raise ConfigError(
            f"tailscale.https_port {ts_https_port} olamaz; tailscale serve yalnızca şunları kullanır: "
            f"{', '.join(map(str, TAILSCALE_HTTPS_PORTS))}"
        )
    ts_local_port = _number(tailscale, "local_port", 8766, integer=True)
    if not 1 <= ts_local_port <= 65535:
        raise ConfigError("tailscale.local_port 1-65535 arasında olmalı")
    if ts_local_port == port:
        raise ConfigError(
            f"tailscale.local_port ({ts_local_port}) server.port ile aynı olamaz: Tailscale'den gelen "
            "bağlantılar ayrı bir porttan alınır ki kimlik başlıkları yalnızca orada dikkate alınsın"
        )
    logins: list[str] = []
    for login in _string_list(tailscale, "allowed_logins", []):
        login = login.strip()
        if not login:
            continue
        if not _LOGIN.fullmatch(login):
            raise ConfigError(f"tailscale.allowed_logins: geçersiz hesap adı {login!r} (örn. ben@gmail.com)")
        if login.casefold() not in {x.casefold() for x in logins}:
            logins.append(login)
    ts_verify_peer = _bool(tailscale, "verify_peer", True)
    ts_wait = float(_number(tailscale, "wait_seconds", 60, integer=False))
    if ts_wait < 0:
        raise ConfigError("tailscale.wait_seconds negatif olamaz")

    permissions = _table(raw, "permissions")
    timeout = float(_number(permissions, "timeout_seconds", 600, integer=False))
    if timeout <= 0:
        raise ConfigError("permissions.timeout_seconds sıfırdan büyük olmalı")

    for section, key, switch in _NOT_A_SWITCH:
        if key in _table(raw, section):
            log.warning(
                "%s.%s ayarı yok sayılıyor, özellik bununla AÇILMAZ. Bu bilgisayarda "
                "'python -m kumanda_bridge switch %s on' komutunu kullanın.",
                section, key, switch,
            )
    files = _table(raw, "files")
    max_transfer_mb = _ranged(files, "files", "max_transfer_mb", 100, 1, 1024)
    terminal = _table(raw, "terminal")
    shell = _string(terminal, "shell", "powershell")
    if shell not in TERMINAL_SHELLS:
        raise ConfigError(f"terminal.shell geçersiz: {shell!r} (geçerli: {', '.join(TERMINAL_SHELLS)})")
    idle_minutes = _ranged(terminal, "terminal", "idle_minutes", 10, 1, 10)
    max_tabs = _ranged(terminal, "terminal", "max_tabs", 4, 1, 8)
    scrollback_kb = _ranged(terminal, "terminal", "scrollback_kb", 1024, 64, 4096)

    storage = _table(raw, "storage")
    data_dir = Path(_expand(_string(storage, "data_dir", ".data")))
    if not data_dir.is_absolute():
        data_dir = base_dir / data_dir
    replay_limit = _number(storage, "replay_limit", 200, integer=True)
    if replay_limit < 0:
        raise ConfigError("storage.replay_limit negatif olamaz")

    return Config(
        allowed_roots=tuple(roots),
        host=host,
        port=port,
        cli_path=cli_path,
        setting_sources=tuple(setting_sources),
        permission_mode=permission_mode,
        permission_timeout_seconds=timeout,
        data_dir=data_dir,
        replay_limit=replay_limit,
        source_path=source_path,
        codex_cli_path=codex_cli_path,
        gemini_cli_path=gemini_cli_path,
        gemini_node_path=gemini_node_path,
        antigravity_cli_path=antigravity_cli_path,
        max_approval_mode=max_mode,
        never_auto_commands=tuple(never_commands),
        never_auto_paths=tuple(never_paths),
        tailscale_cli_path=ts_cli_path,
        tailscale_https_port=ts_https_port,
        tailscale_local_port=ts_local_port,
        tailscale_allowed_logins=tuple(logins),
        tailscale_verify_peer=ts_verify_peer,
        tailscale_wait_seconds=ts_wait,
        files_max_transfer_mb=max_transfer_mb,
        terminal_shell=shell,
        terminal_idle_minutes=idle_minutes,
        terminal_max_tabs=max_tabs,
        terminal_scrollback_kb=scrollback_kb,
    )


def load_config(path: Path | None = None) -> Config:
    """Load config.toml. The default file is created from the example on first run."""
    if path is None:
        path = DEFAULT_CONFIG_PATH
        if not path.exists():
            shutil.copyfile(EXAMPLE_CONFIG_PATH, path)
            log.warning(
                "%s oluşturuldu. allowed_roots boş: oturum açabilmek için bu dosyaya klasör ekleyin.",
                path,
            )
    elif not path.exists():
        raise ConfigError(f"config dosyası bulunamadı: {path}")
    try:
        # utf-8-sig: Windows editors (and PowerShell 5.1) often write a BOM.
        raw = tomllib.loads(path.read_bytes().decode("utf-8-sig"))
    except UnicodeDecodeError as e:
        raise ConfigError(f"{path}: UTF-8 olarak okunamadı: {e}") from e
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: TOML okunamadı: {e}") from e
    return parse_config(raw, base_dir=path.parent, source_path=path)
