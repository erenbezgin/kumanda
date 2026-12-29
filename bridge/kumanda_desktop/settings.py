"""Safe config.toml editing (comment-preserving, atomic, validated) and root checks."""

from __future__ import annotations

import dataclasses
import json
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from kumanda_bridge.config import (
    Config,
    ConfigError,
    is_temp_path,
    load_config,
    normalize_path,
    system_temp_dirs,
)

if sys.version_info >= (3, 11):
    import tomllib
else:  # Python 3.10
    import tomli as tomllib

_ALLOWED_ROOTS_KEY = re.compile(r"^([ \t]*allowed_roots[ \t]*=)(.*)$")
_TABLE_HEADER = re.compile(r"^[ \t]*\[")
_FALLBACK_EXAMPLE_CONFIG = """\
# kumanda köprüsü ayarları.
allowed_roots = []

[server]
host = "127.0.0.1"
port = 8765

[storage]
data_dir = ".data"
"""


def ensure_config(config_path: Path, example_path: Path | None = None) -> Path:
    """Create config.toml from the example template if it does not exist yet."""
    if config_path.exists():
        return config_path
    config_path.parent.mkdir(parents=True, exist_ok=True)
    if example_path is not None and example_path.is_file():
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{config_path.name}.", suffix=".tmp", dir=config_path.parent
        )
        os.close(fd)
        try:
            shutil.copyfile(example_path, tmp_name)
            os.replace(tmp_name, config_path)
        except BaseException:
            _remove_quietly(tmp_name)
            raise
    else:
        _atomic_write_text(config_path, _FALLBACK_EXAMPLE_CONFIG)
    return config_path


def _remove_quietly(path: str | os.PathLike[str]) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def _atomic_write_text(path: Path, content: str) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        _remove_quietly(tmp_name)
        raise


def _atomic_copy(src: Path, dst: Path) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dst.name}.", suffix=".tmp", dir=dst.parent)
    os.close(fd)
    try:
        shutil.copy2(src, tmp_name)
        os.replace(tmp_name, dst)
    except BaseException:
        _remove_quietly(tmp_name)
        raise


def _is_same_or_inside(path: str, base: str) -> bool:
    cand_n = normalize_path(path)
    base_n = normalize_path(base)
    try:
        return os.path.commonpath([base_n, cand_n]) == base_n
    except ValueError:  # different drives
        return False


def _is_drive_root(path: str) -> bool:
    _drive, tail = os.path.splitdrive(path)
    return not tail.strip("\\/")


def _env_temp_dirs(env: Mapping[str, str]) -> list[str]:
    candidates = [env.get("TEMP"), env.get("TMP")]
    if env.get("LOCALAPPDATA"):
        candidates.append(os.path.join(env["LOCALAPPDATA"], "Temp"))
    if env.get("SystemRoot"):
        candidates.append(os.path.join(env["SystemRoot"], "Temp"))
    return [c for c in dict.fromkeys(candidates) if c]


def _protected_system_dirs(env: Mapping[str, str], *, use_defaults: bool) -> tuple[list[str], list[str]]:
    windows_dirs = [env.get("SystemRoot"), env.get("WINDIR")]
    if use_defaults and os.name == "nt" and not any(windows_dirs):
        windows_dirs.append(r"C:\Windows")
    program_dirs = [
        env.get("ProgramFiles"),
        env.get("ProgramFiles(x86)"),
        env.get("ProgramW6432"),
    ]
    return (
        [d for d in dict.fromkeys(windows_dirs) if d],
        [d for d in dict.fromkeys(program_dirs) if d],
    )


def _profile_roots(env: Mapping[str, str], home: str | os.PathLike[str] | None) -> list[str]:
    roots: list[str] = []
    if home is not None:
        roots.append(os.fspath(home))
    if env.get("USERPROFILE"):
        roots.append(env["USERPROFILE"])
    if home is None and not env.get("USERPROFILE"):
        roots.append(str(Path.home()))
    return list(dict.fromkeys(roots))


def check_allowed_root(
    path: object,
    *,
    env: Mapping[str, str] | None = None,
    home: str | os.PathLike[str] | None = None,
    temp_dirs: Sequence[str] | None = None,
    any_user_temp: bool = True,
    must_exist: bool = True,
) -> str | None:
    """Validate a candidate ``allowed_roots`` folder.

    Returns ``None`` if acceptable, or a Turkish explanation if rejected.
    """
    if not isinstance(path, str) or not path.strip():
        return "Klasör yolu boş olamaz."
    expanded = os.path.expanduser(os.path.expandvars(path.strip()))
    if not os.path.isabs(expanded):
        return f"Klasör yolu mutlak olmalı: {path}"
    if _is_drive_root(expanded):
        return "Sürücü kökü (ör. C:\\) izinli klasör olarak eklenemez; bir proje klasörü seçin."
    if must_exist and not os.path.isdir(expanded):
        return f"Klasör bulunamadı: {path}"

    real = os.path.realpath(expanded)
    if _is_drive_root(real):
        return "Sürücü kökü (ör. C:\\) izinli klasör olarak eklenemez; bir proje klasörü seçin."

    use_real_env = env is None
    eff_env = os.environ if env is None else env

    real_n = normalize_path(real)
    for profile in _profile_roots(eff_env, home):
        if real_n == normalize_path(profile):
            return (
                "Kullanıcı ana klasörünün kökü eklenemez; bunun yerine içindeki "
                "bir proje klasörünü seçin."
            )

    windows_dirs, program_dirs = _protected_system_dirs(eff_env, use_defaults=use_real_env)
    for win_dir in windows_dirs:
        if _is_same_or_inside(real, win_dir):
            return "Windows sistem klasörü izinli klasör olarak eklenemez."
    for prog_dir in program_dirs:
        if _is_same_or_inside(real, prog_dir):
            return "Program Files klasörü izinli klasör olarak eklenemez."

    eff_temp_dirs = (
        list(temp_dirs)
        if temp_dirs is not None
        else (system_temp_dirs() if use_real_env else _env_temp_dirs(eff_env))
    )
    if is_temp_path(real, eff_temp_dirs, any_user_temp=any_user_temp):
        return (
            "Geçici (TEMP) klasörler eklenemez: Antigravity (agy) oralarda dosya "
            "yazmalarını onay sormadan yapar."
        )
    return None


def read_raw_allowed_roots(config_path: Path) -> list[str]:
    """Read ``allowed_roots`` verbatim from config.toml (keeps missing entries)."""
    try:
        raw: Any = tomllib.loads(config_path.read_bytes().decode("utf-8-sig"))
    except OSError as e:
        raise ConfigError(f"{config_path}: okunamadı: {e}") from e
    except UnicodeDecodeError as e:
        raise ConfigError(f"{config_path}: UTF-8 olarak okunamadı: {e}") from e
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{config_path}: TOML okunamadı: {e}") from e
    roots = raw.get("allowed_roots", [])
    if not isinstance(roots, list) or not all(isinstance(r, str) for r in roots):
        raise ConfigError("allowed_roots bir metin listesi olmalı")
    return list(roots)


def _format_toml_string(value: str) -> str:
    # Prefer TOML literal single-quoted strings for clean Windows paths.
    if "'" not in value and not any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        return f"'{value}'"
    return json.dumps(value, ensure_ascii=False)


def _format_allowed_roots(roots: Sequence[str], eol: str) -> str:
    if not roots:
        return "allowed_roots = []"
    lines = ["allowed_roots = ["]
    for root in roots:
        lines.append(f"    {_format_toml_string(root)},")
    lines.append("]")
    return eol.join(lines)


def _scan_bracket_depth(line: str, state: dict[str, Any]) -> tuple[int, int | None]:
    """Scan one TOML line tracking quotes, comments, and array bracket depth.

    Returns ``(updated_depth, close_index)`` where ``close_index`` is the
    character index of the ``]`` that returned depth from >=1 back to 0.
    """
    depth: int = state["depth"]
    quote: str | None = state["quote"]
    i = 0
    n = len(line)
    close_idx: int | None = None
    while i < n:
        ch = line[i]
        if quote is not None:
            if quote == '"' and ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch == "#":
            break
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                close_idx = i
                i += 1
                break
        i += 1
    state["depth"] = depth
    state["quote"] = quote
    return depth, close_idx


def _advance_multiline_quote(line: str, active: str | None) -> str | None:
    """Track ``\"\"\"`` and ``'''`` multi-line strings while finding top-level keys."""
    i = 0
    n = len(line)
    while i < n:
        if active is not None:
            if active == '"""' and line[i] == "\\":
                i += 2
                continue
            if line.startswith(active, i):
                active = None
                i += 3
                continue
            i += 1
            continue
        ch = line[i]
        if ch == "#":
            break
        if line.startswith('"""', i):
            active = '"""'
            i += 3
            continue
        if line.startswith("'''", i):
            active = "'''"
            i += 3
            continue
        if ch in ("'", '"'):
            end = i + 1
            while end < n:
                if ch == '"' and line[end] == "\\":
                    end += 2
                    continue
                if line[end] == ch:
                    end += 1
                    break
                end += 1
            i = end
            continue
        i += 1
    return active


def _split_trailing_comment(tail: str) -> str:
    """Return any trailing whitespace + ``# comment`` after a single-line value."""
    quote: str | None = None
    i = 0
    while i < len(tail):
        ch = tail[i]
        if quote is not None:
            if quote == '"' and ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "#":
            prefix = tail[:i]
            ws = prefix[len(prefix.rstrip(" \t")):]
            return ws + tail[i:].rstrip("\r\n")
        i += 1
    return ""


def _split_eol(line: str) -> tuple[str, str]:
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith("\n"):
        return line[:-1], "\n"
    return line, ""


def update_allowed_roots_text(text: str, roots: Sequence[str]) -> str:
    """Replace or insert top-level ``allowed_roots`` while keeping comments and other keys."""
    if text.startswith("\ufeff"):
        text = text[1:]
    eol = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    formatted = _format_allowed_roots(roots, eol)

    active_ml: str | None = None
    first_table_idx: int | None = None
    idx = 0
    while idx < len(lines):
        raw_line = lines[idx]
        body, line_eol = _split_eol(raw_line)
        if active_ml is not None:
            active_ml = _advance_multiline_quote(body, active_ml)
            idx += 1
            continue
        if _TABLE_HEADER.match(body):
            first_table_idx = idx
            break
        match = _ALLOWED_ROOTS_KEY.match(body)
        if match:
            tail = match.group(2)
            stripped = tail.lstrip(" \t")
            end_idx = idx
            trailing_comment = ""
            if stripped.startswith("["):
                scan_state: dict[str, Any] = {"depth": 0, "quote": None}
                depth, close_idx = _scan_bracket_depth(tail, scan_state)
                if depth == 0 and close_idx is not None:
                    trailing_comment = _split_trailing_comment(tail[close_idx + 1:])
                    line_eol_out = line_eol
                else:
                    line_eol_out = line_eol
                    while end_idx + 1 < len(lines) and depth > 0:
                        end_idx += 1
                        next_body, line_eol_out = _split_eol(lines[end_idx])
                        depth, close_idx = _scan_bracket_depth(next_body, scan_state)
                        if depth == 0 and close_idx is not None:
                            trailing_comment = _split_trailing_comment(next_body[close_idx + 1:])
                    if depth != 0:
                        raise ConfigError("config.toml: allowed_roots dizisi kapatılmamış ('[' / ']').")
            else:
                trailing_comment = _split_trailing_comment(tail)
                line_eol_out = line_eol
            leading = body[: len(body) - len(body.lstrip(" \t"))]
            replacement = f"{leading}{formatted}{trailing_comment}{line_eol_out}"
            return "".join(lines[:idx]) + replacement + "".join(lines[end_idx + 1:])

        active_ml = _advance_multiline_quote(body, active_ml)
        idx += 1

    # Not present at top level: insert before the first [table] section or at EOF.
    if first_table_idx is not None:
        prefix = "".join(lines[:first_table_idx])
        suffix = "".join(lines[first_table_idx:])
        sep = "" if (not prefix or prefix.endswith(eol + eol)) else eol
        return f"{prefix}{formatted}{eol}{sep}{suffix}"
    if not text:
        return f"{formatted}{eol}"
    sep = "" if text.endswith(eol) else eol
    return f"{text}{sep}{formatted}{eol}"


def backup_path(config_path: Path) -> Path:
    return config_path.with_name(config_path.name + ".bak")


def write_allowed_roots(
    config_path: Path,
    roots: Sequence[str],
    *,
    validate_entries: bool = False,
) -> Config:
    """Update ``allowed_roots`` atomically with backup and ``load_config`` validation."""
    if not config_path.exists():
        raise ConfigError(f"config dosyası bulunamadı: {config_path}")
    cleaned = [r.strip() for r in roots if r.strip()]
    if validate_entries:
        for root in cleaned:
            reason = check_allowed_root(root, must_exist=False)
            if reason is not None:
                raise ConfigError(f"{root}: {reason}")
    old_text = config_path.read_bytes().decode("utf-8-sig")
    new_text = update_allowed_roots_text(old_text, cleaned)

    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{config_path.name}.", suffix=".tmp", dir=config_path.parent
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(new_text)
            f.flush()
            os.fsync(f.fileno())
        validated = load_config(tmp_path)
        _atomic_copy(config_path, backup_path(config_path))
        os.replace(tmp_path, config_path)
    except BaseException:
        _remove_quietly(tmp_path)
        raise
    return dataclasses.replace(validated, source_path=config_path)
