"""The one place that decides whether an approval request may be answered automatically.

A session has an approval mode (PLAN.md, AŞAMA 5):

- ``ask``: everything goes to the phone (the default)
- ``edits``: file edits, reads and searches inside the session folder are approved
- ``all``: everything is approved

Some requests are **never** approved automatically, whatever the mode:
paths outside the session folder (``..``, junctions and links included),
secret files, ``.git`` internals, mass deletes, force pushes, ``git reset
--hard``, disk and system tools, the registry, shutdown, download-and-run,
encoded PowerShell, plus the patterns from ``[approvals]`` in config.toml.

Codex runs without a sandbox (FINDINGS.md §4), so it never gets ``all``, and
in ``edits`` only its file-change approvals are automatic: every shell
command is asked, even one that only writes a file.

``evaluate`` is pure (it only reads the file system to resolve paths), so it
is tested on its own in tests/test_rules.py.
"""

from __future__ import annotations

import fnmatch
import os
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import config as _config
from .config import APPROVAL_MODES, Config, normalize_path

MODE_ASK, MODE_EDITS, MODE_ALL = APPROVAL_MODES
MODE_RANK = {mode: rank for rank, mode in enumerate(APPROVAL_MODES)}
CODEX = "codex"

# Rule ids. Auto: ``auto:<id>`` in permission_resolved.decidedBy.
AUTO_EDITS = "edits_in_folder"
AUTO_READ = "read_in_folder"
AUTO_ALL = "all"
# Reasons to ask anyway.
ASK_MODE = "mode_ask"
NEVER_OUTSIDE = "outside_folder"
NEVER_UNKNOWN_TARGET = "unknown_target"
NEVER_SECRET = "secret_file"
NEVER_GIT_INTERNALS = "git_internals"
NEVER_MASS_DELETE = "mass_delete"
NEVER_FORCE_PUSH = "git_force_push"
NEVER_RESET_HARD = "git_reset_hard"
NEVER_DISK = "disk_or_system"
NEVER_REGISTRY = "registry"
NEVER_SHUTDOWN = "shutdown"
NEVER_DOWNLOAD_EXEC = "download_exec"
NEVER_ENCODED = "encoded_command"
NEVER_PERMISSIONS = "permission_request"
NEVER_BRIDGE_FILES = "bridge_files"
NEVER_CONFIG_COMMAND = "config_command"
NEVER_CONFIG_PATH = "config_path"
ASK_CODEX_SHELL = "codex_shell"
ASK_NOT_AN_EDIT = "not_an_edit"

REASONS = {
    ASK_MODE: "Her şeyi sor modu",
    NEVER_OUTSIDE: "oturum klasörü dışında bir yol",
    NEVER_UNKNOWN_TARGET: "hangi dosyaya dokunduğu belli değil",
    NEVER_SECRET: "gizli bir dosya (.env, anahtar, kimlik bilgisi)",
    NEVER_GIT_INTERNALS: ".git klasörünün içi",
    NEVER_MASS_DELETE: "toplu silme",
    NEVER_FORCE_PUSH: "git push --force",
    NEVER_RESET_HARD: "git reset --hard",
    NEVER_DISK: "disk ya da sistem aracı",
    NEVER_REGISTRY: "registry değişikliği",
    NEVER_SHUTDOWN: "bilgisayarı kapatma/yeniden başlatma",
    NEVER_DOWNLOAD_EXEC: "indirip çalıştırma",
    NEVER_ENCODED: "kodlanmış (encoded) PowerShell komutu",
    NEVER_PERMISSIONS: "ek izin isteği",
    NEVER_BRIDGE_FILES: "köprü dosyaları, ayarları veya anahtar komutları",
    NEVER_CONFIG_COMMAND: "config.toml'daki never_auto_commands kuralı",
    NEVER_CONFIG_PATH: "config.toml'daki never_auto_paths kuralı",
    ASK_CODEX_SHELL: "Codex'in shell komutları her zaman sorulur",
    ASK_NOT_AN_EDIT: "dosya düzenlemesi değil",
    AUTO_EDITS: "oturum klasöründe dosya düzenlemesi",
    AUTO_READ: "oturum klasöründe okuma/arama",
    AUTO_ALL: "Hepsini otomatik onayla modu",
}


@dataclass(frozen=True)
class Verdict:
    auto: bool
    rule: str
    deny: bool = False  # refused by the bridge itself; the phone is not asked

    @property
    def reason(self) -> str:
        return REASONS.get(self.rule, self.rule)

    @property
    def decided_by(self) -> str:
        return f"{'rule' if self.deny else 'auto'}:{self.rule}"


def base_protected_paths() -> tuple[str, ...]:
    """Bridge install and Python runtime paths always protected from auto-approval (TASARIM §4.3)."""
    raw: list[str | os.PathLike[str]] = [_config.BRIDGE_DIR, sys.prefix, sys.base_prefix]
    if getattr(sys, "frozen", False):
        raw.append(Path(sys.executable).parent)
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            raw.append(meipass)
    return tuple(dict.fromkeys(normalize_path(p) for p in raw if p))


def protected_paths_for_config(config: Config) -> tuple[str, ...]:
    """All protected bridge paths for ``config``: base install/runtime paths, config.toml and data_dir."""
    extra: list[str | os.PathLike[str]] = []
    if config.source_path is not None:
        extra.append(config.source_path)
    if config.data_dir is not None:
        extra.append(config.data_dir)
    return tuple(dict.fromkeys((*base_protected_paths(), *(normalize_path(p) for p in extra))))


@dataclass(frozen=True)
class RuleSet:
    """Extra never-auto rules from config.toml, plus protected bridge paths."""

    commands: tuple[re.Pattern[str], ...] = ()
    paths: tuple[str, ...] = ()
    protected_paths: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.protected_paths:
            normalized = tuple(dict.fromkeys(normalize_path(p) for p in self.protected_paths if p))
            object.__setattr__(self, "protected_paths", normalized)

    @classmethod
    def from_config(
        cls,
        commands: Iterable[str],
        paths: Iterable[str],
        protected_paths: Iterable[str | os.PathLike[str]] = (),
    ) -> RuleSet:
        return cls(
            tuple(re.compile(c, re.IGNORECASE) for c in commands),
            tuple(p.lower() for p in paths),
            tuple(os.fspath(p) for p in protected_paths if p),
        )


def modes_for(agent: str, max_mode: str) -> list[str]:
    """Modes a session of ``agent`` may use under the config's ``max_mode``."""
    modes = [m for m in APPROVAL_MODES if MODE_RANK[m] <= MODE_RANK.get(max_mode, 0)]
    return [m for m in modes if not (agent == CODEX and m == MODE_ALL)]


# ------------------------------------------------------------------ paths

_PATH_KEYS = ("file_path", "notebook_path", "path", "Path", "absolute_path", "filePath", "TargetFile", "target_file",
              "AbsolutePath", "dir_path", "directory", "DirectoryPath", "SearchPath", "cwd", "Cwd", "destination", "uri", "filename")

SECRET_NAMES = (
    ".env", ".env.*", ".envrc", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.kdbx",
    "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "*.ppk", "credentials", "credentials.*", "*credentials*.json",
    ".git-credentials", ".netrc", "_netrc", ".npmrc", ".pypirc", ".pgpass", "secrets.*", "*.secret", "*.secrets",
    "token", "*.token", "known_hosts", "authorized_keys", "service-account*.json", "kumanda.db",
)
SECRET_DIRS = (".ssh", ".aws", ".gnupg", ".azure", ".kube", ".docker", ".data")


def _windows_name(part: str) -> str:
    # Windows ignores trailing dots and spaces: ".env. " opens ".env".
    return part.rstrip(". ").lower()


def is_secret(path: str) -> bool:
    parts = [_windows_name(p) for p in re.split(r"[\\/]+", path) if p]
    if not parts:
        return False
    if any(p in SECRET_DIRS for p in parts[:-1]) or parts[-1] in SECRET_DIRS:
        return True
    return any(fnmatch.fnmatchcase(parts[-1], pattern) for pattern in SECRET_NAMES)


def _inside(path: str, folder: str) -> bool:
    try:
        return os.path.commonpath([folder, path]) == folder
    except ValueError:  # another drive
        return False


def _is_protected(resolved: str, rules: RuleSet) -> bool:
    return any(_inside(resolved, p) for p in (*base_protected_paths(), *rules.protected_paths))


def resolve_target(raw: str, cwd: str) -> str | None:
    """The real, normalised path of ``raw`` (relative to ``cwd``); None when it cannot be checked.

    Device paths (``\\\\?\\``, ``\\\\.\\``), UNC paths and alternate data
    streams (``file.txt:stream``) are not resolved: they are treated as
    outside the folder.
    """
    text = raw.strip().strip('"').strip("'")
    if not text or "\0" in text:
        return None
    if text.startswith("file:///"):
        text = text[len("file:///"):]
    if re.match(r"^/[A-Za-z]:[\\/]", text):  # agy writes /C:/Users/...
        text = text[1:]
    if text.startswith(("\\\\", "//")):
        return None
    if ":" in text[2:] or (":" in text[:2] and not re.match(r"^[A-Za-z]:", text)):
        return None
    if re.match(r"^[A-Za-z]:(?![\\/])", text):  # "C:foo" is relative to C:'s current directory
        return None
    if re.search(r"%\w+%|\$env:|\$\{?\w+", text, re.IGNORECASE) or text.startswith("~"):
        return None  # depends on the environment: cannot be checked here
    full = text if os.path.isabs(text) else os.path.join(cwd, text)
    return normalize_path(full)


def tool_paths(tool_call: Mapping[str, Any]) -> list[str]:
    """Every file path a tool call names: locations, known input keys, diffs and Codex changes."""
    found: list[str] = []
    for location in tool_call.get("locations") or []:
        if isinstance(location, Mapping) and isinstance(location.get("path"), str):
            found.append(location["path"])
    raw = tool_call.get("rawInput")
    if isinstance(raw, Mapping):
        for key in _PATH_KEYS:
            value = raw.get(key)
            if isinstance(value, str) and value:
                found.append(value)
        for key in ("paths", "files", "file_paths"):
            values = raw.get(key)
            if isinstance(values, list):
                found += [v for v in values if isinstance(v, str)]
        changes = raw.get("changes")
        if isinstance(changes, list):
            found += [c["path"] for c in changes if isinstance(c, Mapping) and isinstance(c.get("path"), str)]
        elif isinstance(changes, Mapping):
            found += [k for k in changes if isinstance(k, str)]
        edits = raw.get("edits")
        if isinstance(edits, list):  # MultiEdit-like inputs
            found += [e["file_path"] for e in edits if isinstance(e, Mapping) and isinstance(e.get("file_path"), str)]
    for item in tool_call.get("content") or []:
        if isinstance(item, Mapping) and item.get("type") == "diff" and isinstance(item.get("path"), str):
            found.append(item["path"])
    return list(dict.fromkeys(p for p in found if p.strip()))


def tool_command(tool_call: Mapping[str, Any]) -> str | None:
    raw = tool_call.get("rawInput")
    if not isinstance(raw, Mapping):
        return None
    for key in ("command", "CommandLine", "commandLine", "cmd", "script"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            return value
        if isinstance(value, list) and value:
            return " ".join(str(v) for v in value)
    return None


def _path_rule(paths: Sequence[str], cwd: str, rules: RuleSet) -> str | None:
    folder = normalize_path(cwd)
    for raw in paths:
        resolved = resolve_target(raw, cwd)
        if resolved is None:
            return NEVER_OUTSIDE
        if _is_protected(resolved, rules):
            return NEVER_BRIDGE_FILES
        if not _inside(resolved, folder):
            return NEVER_OUTSIDE
        relative = os.path.relpath(resolved, folder)
        if is_secret(relative) or is_secret(raw):
            return NEVER_SECRET
        if any(_windows_name(p) == ".git" for p in re.split(r"[\\/]+", relative)):
            return NEVER_GIT_INTERNALS
        name = os.path.basename(resolved)
        for pattern in rules.paths:
            if fnmatch.fnmatchcase(name, pattern) or fnmatch.fnmatchcase(relative.replace("\\", "/"), pattern):
                return NEVER_CONFIG_PATH
    return None


# --------------------------------------------------------------- commands


def normalize_command(command: str) -> str:
    """Lower case, PowerShell/cmd escapes and quotes removed, dashes unified, spaces collapsed.

    ``R`e`move-Item``, ``r^m^dir`` and ``Remove-Item –Recurse`` (en dash, which
    PowerShell accepts) all read like the plain command.
    """
    text = _unescape(command).replace('"', " ").replace("'", " ")
    return re.sub(r"\s+", " ", text).strip().lower()


def _unescape(command: str) -> str:
    text = command.replace("`", "").replace("^", "")
    return re.sub(r"[\u2010-\u2015\u2212]", "-", text)  # en/em dashes, minus sign


_QUOTED = re.compile(r'"([^"]*)"|\'([^\']*)\'')
_ABSOLUTE_START = re.compile(r"\s*(?:[A-Za-z]:[\\/]|\\\\)")


def quoted_absolute_paths(command: str) -> tuple[list[str], str]:
    """Absolute paths written in quotes (they may contain spaces) and the command without them.

    ``type "C:\\My Project\\a.py"`` must be checked as one path; split at the
    space it would look like ``c:\\my`` plus a stray word. Unclosed quotes are
    left alone, so such a command is judged as before (stricter, not looser).
    """
    found: list[str] = []

    def take(match: re.Match[str]) -> str:
        value = match.group(1) if match.group(1) is not None else match.group(2)
        if not _ABSOLUTE_START.match(value):
            return match.group(0)
        found.append(value.strip())
        return " "

    return found, _QUOTED.sub(take, _unescape(command))


_SEG = r"[^|;&\n]*"  # within one command of a pipeline or chain
_RM_ALIASES = r"(?:remove-item|ri|rm|del|erase|rd|rmdir)"
COMMAND_RULES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (rule, re.compile(pattern)) for rule, pattern in (
        # rm -r / -rf / -fr / --recursive, rm -R
        (NEVER_MASS_DELETE, rf"\brm\b{_SEG}\s(?:-[a-z]*r[a-z]*|--recursive)\b"),
        # PowerShell Remove-Item and its aliases with -Recurse (any abbreviation: -r, -rec, -recu…)
        (NEVER_MASS_DELETE, rf"\b{_RM_ALIASES}\b{_SEG}\s-r(?:e(?:c(?:u(?:r(?:s(?:e)?)?)?)?)?)?\b"),
        # cmd: del /s, rd /s, rmdir /s (any flag order, /S or /s)
        (NEVER_MASS_DELETE, rf"\b(?:del|erase|rd|rmdir)\b{_SEG}\s/s\b"),
        # wildcards: del *, rm *.py, Remove-Item .\*
        (NEVER_MASS_DELETE, rf"\b{_RM_ALIASES}\b{_SEG}[*?]"),
        # piping into a delete: gci -r | Remove-Item, ls | rm, xargs rm
        (NEVER_MASS_DELETE, rf"\|\s*{_RM_ALIASES}\b|\bxargs\s+{_RM_ALIASES}\b"),
        (NEVER_MASS_DELETE, rf"\bfind\b{_SEG}\s-delete\b|\brmtree\b|\bgit\s+clean\b{_SEG}\s-[a-z]*f"),
        # git push --force / -f / -uf / --force-with-lease / +refspec / --mirror / --delete
        (NEVER_FORCE_PUSH, rf"\bgit\b{_SEG}\bpush\b{_SEG}(?:\s--force\S*|\s-[a-z]*f[a-z]*\b|\s\+\S|\s--mirror\b"
                           rf"|\s--delete\b|\s-d\b|\s:\S)"),
        (NEVER_RESET_HARD, rf"\bgit\b{_SEG}\breset\b{_SEG}\s--hard\b"),
        (NEVER_DISK, r"\bformat(?:\.com)?\s+[a-z]:|\bformat-volume\b|\bdiskpart\b|\bclear-disk\b|\binitialize-disk\b"
                     r"|\bremove-partition\b|\bmkfs\b|\bdd\b[^|;&\n]*\bof=|\bbcdedit\b|\bvssadmin\b|\bcipher\b[^|;&\n]*\s/w"
                     r"|\bwevtutil\b[^|;&\n]*\scl\b|\bfsutil\b|\bsfc\b|\bdism\b"),
        (NEVER_REGISTRY, r"\breg(?:\.exe)?\s+(?:add|delete|import|load|unload|restore|copy|save|export)\b|\bregedit\b"
                         r"|\b(?:hklm|hkcu|hkcr|hku|hkcc)\b|\bhkey_[a-z_]+|\bregistry::"
                         r"|\b(?:set|new|remove|rename|clear)-itemproperty\b"),
        (NEVER_SHUTDOWN, r"\bshutdown\b|\b(?:restart|stop)-computer\b|\blogoff\b|\bpowrprof\b|\bsuspend-bitlocker\b"),
        (NEVER_ENCODED, r"\b(?:powershell|pwsh)(?:\.exe)?\b[^|;&\n]*\s-(?:e|ec|en\w*)\b"),
        # Bridge switches, token rotation and verification checks: never let an agent change PC-only settings.
        (NEVER_BRIDGE_FILES, r"\bkumanda_bridge\b.*\b(?:switch|switches|rotate-token|check\b[^|;&\n]*\b(?:set|remove))\b"),
        (NEVER_BRIDGE_FILES, r"\bkumanda(?:\.exe)?\b.*--bridge\b.*\b(?:switch|rotate-token|check\b[^|;&\n]*\b(?:set|remove))\b"),
    )
)
# The bridge or its app named together with anything that changes switches, keys or checks,
# in either order; and any way of starting the desktop app (it can switch features on).
_BRIDGE_NAME = re.compile(r"\bkumanda_bridge\b|\bkumanda_desktop\b|\bkumanda\.exe\b")
_BRIDGE_SETTING = re.compile(r"\bswitch\w*|\bturn_on\b|terminal\.key|\bchecks\b|\bcheck\b[^|;&]*\b(?:set|remove)\b"
                             r"|\brotate\w*")
_START_DESKTOP = re.compile(r"(?:-m\s*|\bimport\s+|\bfrom\s+|run_module\W+)kumanda_desktop\b"
                            r"|\bkumanda_desktop[\\/.](?:__main__|app|entrypoint)\b|\brun_kumanda\b|\bkumanda\.exe\b")
_DOWNLOAD = re.compile(r"\b(?:curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod|start-bitstransfer|bitsadmin"
                       r"|certutil)\b|downloadstring|downloadfile|downloaddata|net\.webclient|\bhttps?://")
_EXECUTE = re.compile(r"\b(?:iex|invoke-expression)\b|\|\s*(?:sh|bash|zsh|dash|python\S*|py|node|cmd|powershell|pwsh"
                      r"|iex|invoke-expression)\b|&\s*\(\s*\[scriptblock\]|\[scriptblock\]::create")
_ALWAYS_DOWNLOAD_EXEC = re.compile(r"\bcertutil\b[^|;&\n]*-urlcache|\bmshta\b|\bregsvr32\b[^|;&\n]*https?:"
                                   r"|\bbitsadmin\b[^|;&\n]*/transfer")

_ABSOLUTE_IN_COMMAND = re.compile(r"(?<![\w.:/\\-])(?:[a-z]:[\\/][^\s|;&<>,()]*|\\\\[^\s|;&<>,()]+)")
_ENV_PATH = re.compile(r"%(?:userprofile|homepath|homedrive|appdata|localappdata|temp|tmp|systemroot|windir|programdata"
                       r"|programfiles|public|onedrive)%|\$env:\w+|\$home\b|(?<![\w])~(?=[\\/\s]|$)")


def _command_rule(command: str, cwd: str, rules: RuleSet) -> str | None:
    text = normalize_command(command)
    for pattern in rules.commands:
        if pattern.search(command) or pattern.search(text):
            return NEVER_CONFIG_COMMAND
    for rule, pattern in COMMAND_RULES:
        if pattern.search(text):
            return rule
    if _START_DESKTOP.search(text) or (_BRIDGE_NAME.search(text) and _BRIDGE_SETTING.search(text)):
        return NEVER_BRIDGE_FILES
    if _ALWAYS_DOWNLOAD_EXEC.search(text) or (_DOWNLOAD.search(text) and _EXECUTE.search(text)):
        return NEVER_DOWNLOAD_EXEC
    if _ENV_PATH.search(text):
        return NEVER_OUTSIDE
    folder = normalize_path(cwd)
    if _is_protected(folder, rules):
        return NEVER_BRIDGE_FILES
    quoted, rest = quoted_absolute_paths(command)
    for raw in quoted:
        resolved = resolve_target(raw, cwd)
        if resolved is None:
            return NEVER_OUTSIDE
        if _is_protected(resolved, rules):
            return NEVER_BRIDGE_FILES
        if not _inside(resolved, folder):
            return NEVER_OUTSIDE
        relative = os.path.relpath(resolved, folder)
        if is_secret(relative) or is_secret(raw):
            return NEVER_SECRET
        if any(_windows_name(p) == ".git" for p in re.split(r"[\\/]+", relative)):
            return NEVER_GIT_INTERNALS
    # The remaining checks look at the command without the quoted paths just checked.
    text = normalize_command(rest)
    for match in _ABSOLUTE_IN_COMMAND.finditer(text):
        resolved = resolve_target(match.group(0), cwd)
        if resolved is None:
            return NEVER_OUTSIDE
        if _is_protected(resolved, rules):
            return NEVER_BRIDGE_FILES
        if not _inside(resolved, folder):
            return NEVER_OUTSIDE
    for token in re.split(r"[\s|;&<>,()=]+", text):
        if not token:
            continue
        # "\windows" (root of the current drive), "/etc/passwd" or "/c/users" (Git Bash);
        # a single "/x" is a cmd switch, not a path.
        if (token.startswith("\\") and not token.startswith("\\\\")) or re.match(r"^/[^/\s]+/", token):
            return NEVER_OUTSIDE
        if ".." in re.split(r"[\\/]", token):
            resolved = resolve_target(token, cwd)
            if resolved is None:
                return NEVER_OUTSIDE
            if _is_protected(resolved, rules):
                return NEVER_BRIDGE_FILES
            if not _inside(resolved, folder):
                return NEVER_OUTSIDE
        else:
            resolved = resolve_target(token, cwd)
            if resolved is not None and _is_protected(resolved, rules):
                return NEVER_BRIDGE_FILES
        # Any component, the last one too: "rmdir .git" and "mv .git x" target the folder itself.
        if is_secret(token) or any(_windows_name(p) == ".git" for p in re.split(r"[\\/]+", token)):
            return NEVER_SECRET if is_secret(token) else NEVER_GIT_INTERNALS
    return None


# --------------------------------------------------------------- verdict

# The PC-only settings and keys in data_dir: a phone must not be able to approve a change.
_SETTINGS_FILES = frozenset({"switches.json", "checks.json", "token", "terminal.key", "config.toml"})
# These names mean nothing else, so a path that cannot be checked is refused too.
_OWN_NAMES = re.compile(r"(?:^|[\\/])(?:switches\.json|checks\.json|terminal\.key)[ .]*(?::|$)", re.IGNORECASE)


def refused(tool_call: Mapping[str, Any], cwd: str, rules: RuleSet = RuleSet()) -> Verdict | None:
    """A verdict when the bridge must say no by itself (any mode), else None."""
    if tool_call.get("kind") in ("read", "search"):
        return None
    folders = {*base_protected_paths(), *rules.protected_paths}
    for raw in tool_paths(tool_call):
        resolved = resolve_target(raw, cwd)
        if resolved is None:
            if _OWN_NAMES.search(raw.strip().strip("\"'")):
                return Verdict(False, NEVER_BRIDGE_FILES, deny=True)
            continue
        folder, name = os.path.split(resolved)
        if _windows_name(name) in _SETTINGS_FILES and folder in folders:
            return Verdict(False, NEVER_BRIDGE_FILES, deny=True)
    return None


def never_rule(tool_call: Mapping[str, Any], extra: Mapping[str, Any] | None, cwd: str, rules: RuleSet) -> str | None:
    """The first never-auto rule this request breaks, or None."""
    extra = extra or {}
    if tool_call.get("toolName") == "Permissions":
        return NEVER_PERMISSIONS
    if extra.get("blockedPath"):
        return NEVER_OUTSIDE
    found = _path_rule(tool_paths(tool_call), cwd, rules)
    if found:
        return found
    command = tool_command(tool_call)
    if command is not None:
        return _command_rule(command, cwd, rules)
    return None


def evaluate(
    tool_call: Mapping[str, Any],
    extra: Mapping[str, Any] | None = None,
    *,
    agent: str,
    mode: str,
    cwd: str,
    rules: RuleSet = RuleSet(),
) -> Verdict:
    """Whether to approve ``tool_call`` (from ``agent``'s session in ``cwd``) without asking."""
    if mode not in (MODE_EDITS, MODE_ALL):
        return Verdict(False, ASK_MODE)
    if agent == CODEX and mode == MODE_ALL:
        mode = MODE_EDITS  # never offered; treat a stray "all" as edits
    blocked = never_rule(tool_call, extra, cwd, rules)
    if blocked:
        return Verdict(False, blocked)
    kind = tool_call.get("kind")
    command = tool_command(tool_call)
    if agent == CODEX and (kind == "execute" or command is not None):
        return Verdict(False, ASK_CODEX_SHELL)
    if mode == MODE_ALL:
        return Verdict(True, AUTO_ALL)
    # edits: file changes (and reads/searches) whose every path is known and inside the folder
    paths = tool_paths(tool_call)
    if kind in ("edit", "delete", "move"):
        if not paths or command is not None:
            return Verdict(False, NEVER_UNKNOWN_TARGET if not paths else ASK_NOT_AN_EDIT)
        return Verdict(True, AUTO_EDITS)
    if kind in ("read", "search") and paths and command is None:
        return Verdict(True, AUTO_READ)
    return Verdict(False, ASK_NOT_AN_EDIT)
