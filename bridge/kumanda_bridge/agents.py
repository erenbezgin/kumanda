"""The agents the bridge can run: where their CLIs are and whether they can work.

An agent (``claude``, ``codex``, ``gemini``) is a model family the app shows
as one entry; a *backend* is one program that runs it. Gemini has two:
Gemini CLI and the Antigravity CLI (``agy``). Each backend gets a status, and
the agent takes the status of its default backend (the first that can run):

- ``available``: installed and signed in, a session can start
- ``not_installed``: the CLI was not found
- ``not_logged_in``: the CLI is there but has no credentials

Status checks only look at files, environment variables and (for agy) the
Windows credential store, so that ``initialize`` stays fast; a session that
still fails to start reports why.
"""

from __future__ import annotations

import logging
import os
import shutil
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import BATCH_SUFFIXES, Config, ConfigError, find_cli_path

log = logging.getLogger(__name__)

CLAUDE = "claude"
CODEX = "codex"
GEMINI = "gemini"
AGENT_IDS = (CLAUDE, CODEX, GEMINI)
TITLES = {CLAUDE: "Claude Code", CODEX: "Codex", GEMINI: "Gemini"}

# Backends: the programs that run an agent.
CLAUDE_CODE = "claude-code"
CODEX_CLI = "codex-cli"
GEMINI_CLI = "gemini-cli"
ANTIGRAVITY = "antigravity"
BACKEND_TITLES = {
    CLAUDE_CODE: "Claude Code",
    CODEX_CLI: "Codex CLI",
    GEMINI_CLI: "Gemini CLI",
    ANTIGRAVITY: "Antigravity (agy)",
}
DEFAULT_BACKEND = {CLAUDE: CLAUDE_CODE, CODEX: CODEX_CLI, GEMINI: GEMINI_CLI}

AVAILABLE = "available"
NOT_INSTALLED = "not_installed"
NOT_LOGGED_IN = "not_logged_in"
_STATUS_RANK = {AVAILABLE: 0, NOT_LOGGED_IN: 1, NOT_INSTALLED: 2}

STATUS_CACHE_SECONDS = 30.0
_CODEX_PACKAGES_KEY = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
# agy keeps its Google sign-in in the Windows credential store under this name.
ANTIGRAVITY_CREDENTIAL = "gemini:antigravity"

Which = Callable[[str], "str | None"]
CredentialCheck = Callable[[str], bool]


@dataclass(frozen=True)
class Backend:
    """One program that can run an agent, and whether it can run here."""

    id: str
    title: str
    status: str
    message: str
    command: tuple[str, ...] = ()  # how to start it; not sent to clients

    @property
    def available(self) -> bool:
        return self.status == AVAILABLE

    def to_json(self) -> dict[str, Any]:
        return {"id": self.id, "title": self.title, "status": self.status, "message": self.message}


def _best(backends: Sequence[Backend]) -> Backend:
    """The first backend that can run; else the one closest to running."""
    return min(backends, key=lambda b: _STATUS_RANK.get(b.status, 3))


@dataclass(frozen=True)
class AgentStatus:
    """An agent as the app sees it. Without ``backends`` it is its own single backend."""

    id: str
    title: str
    status: str
    message: str
    command: tuple[str, ...] = ()
    backends: tuple[Backend, ...] = ()

    @property
    def available(self) -> bool:
        return self.status == AVAILABLE

    def all_backends(self) -> tuple[Backend, ...]:
        if self.backends:
            return self.backends
        backend_id = DEFAULT_BACKEND.get(self.id, self.id)
        return (Backend(backend_id, self.title, self.status, self.message, self.command),)

    def backend(self, backend_id: str | None = None) -> Backend | None:
        """The named backend, or the default one."""
        backends = self.all_backends()
        if backend_id is None:
            return _best(backends)
        return next((b for b in backends if b.id == backend_id), None)

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "message": self.message,
            "defaultBackend": _best(self.all_backends()).id,
            "backends": [b.to_json() for b in self.all_backends()],
        }


def agent_from_backends(agent: str, backends: Sequence[Backend]) -> AgentStatus:
    """The agent-level status is that of its default backend."""
    best = _best(backends)
    return AgentStatus(agent, TITLES.get(agent, agent), best.status, best.message, best.command, tuple(backends))


# ------------------------------------------------------------------ discovery


def _is_batch(path: str) -> bool:
    return os.name == "nt" and Path(path).suffix.lower() in BATCH_SUFFIXES


def _version_key(package_name: str) -> tuple[int, ...]:
    # OpenAI.Codex_26.1117.4957.0_x64__2p2nqsd0c76g0 -> (26, 1117, 4957, 0)
    parts = package_name.split("_")
    try:
        return tuple(int(p) for p in parts[1].split("."))
    except (IndexError, ValueError):
        return ()


def codex_desktop_candidates(home: Path) -> list[Path]:
    """codex.exe files shipped with the Codex desktop app, newest first.

    The app is an MSIX package under WindowsApps, which cannot be listed; the
    per-user package registry tells where each version is installed.
    """
    found: list[tuple[tuple[int, ...], Path]] = []
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _CODEX_PACKAGES_KEY) as packages:
                index = 0
                while True:
                    try:
                        name = winreg.EnumKey(packages, index)
                    except OSError:
                        break
                    index += 1
                    if not name.startswith("OpenAI.Codex_"):
                        continue
                    try:
                        with winreg.OpenKey(packages, name) as package:
                            root, _ = winreg.QueryValueEx(package, "PackageRootFolder")
                    except OSError:
                        continue
                    found.append((_version_key(name), Path(root) / "app" / "resources" / "codex.exe"))
        except OSError:
            pass
    found.sort(key=lambda item: item[0], reverse=True)
    # Older desktop builds kept their app-server binary here.
    return [path for _, path in found] + [home / ".codex" / "plugins" / ".plugin-appserver" / "codex.exe"]


def find_codex(
    configured: str | None,
    *,
    env: Mapping[str, str],
    home: Path,
    which: Which = shutil.which,
    desktop: Callable[[Path], list[Path]] = codex_desktop_candidates,
) -> tuple[str | None, str]:
    """Return ``(path, source)``: config, then PATH, then npm global, then the desktop app."""
    if configured:
        path = os.path.expandvars(os.path.expanduser(configured))
        if _is_batch(path):
            return None, "config_batch"
        return (path, "config") if os.path.isfile(path) else (None, "config_missing")
    on_path = which("codex.exe" if os.name == "nt" else "codex")
    if on_path and not _is_batch(on_path):
        return on_path, "path"
    appdata = env.get("APPDATA")
    if appdata:
        package = Path(appdata) / "npm" / "node_modules" / "@openai"
        if package.is_dir():
            for candidate in sorted(package.rglob("codex.exe")):
                return str(candidate), "npm"
    for candidate in desktop(home):
        if candidate.is_file():
            return str(candidate), "desktop"
    return None, "none"


def find_gemini(
    configured: str | None,
    node_configured: str | None,
    *,
    env: Mapping[str, str],
    which: Which = shutil.which,
) -> tuple[tuple[str, ...] | None, str]:
    """Return ``(argv, source)`` to start Gemini CLI without a cmd.exe shim.

    npm's gemini.cmd runs ``node gemini.js`` under cmd.exe, which leaves node
    behind when the agent is closed (FINDINGS.md); node is started directly.
    """
    script: str | None = None
    source = "none"
    if configured:
        path = os.path.expandvars(os.path.expanduser(configured))
        if _is_batch(path):
            return None, "config_batch"
        if not os.path.isfile(path):
            return None, "config_missing"
        if not path.lower().endswith((".js", ".mjs", ".cjs")):
            return (path,), "config"
        script, source = path, "config"
    else:
        appdata = env.get("APPDATA")
        roots: list[Path] = [Path(appdata) / "npm"] if appdata else []
        shim = which("gemini")
        if shim:
            roots.append(Path(shim).parent)
        for root in roots:
            candidate = root / "node_modules" / "@google" / "gemini-cli" / "bundle" / "gemini.js"
            if candidate.is_file():
                script, source = str(candidate), "npm"
                break
    if script is None:
        return None, source
    node = os.path.expandvars(os.path.expanduser(node_configured)) if node_configured else which("node")
    if not node or not os.path.isfile(node):
        return None, "no_node"
    return (node, script), source


def find_antigravity(
    configured: str | None,
    *,
    home: Path,
    which: Which = shutil.which,
) -> tuple[str | None, str]:
    """Return ``(path, source)``: config, then the installer's ``~/.gemini/bin/agy.exe``, then PATH."""
    if configured:
        path = os.path.expandvars(os.path.expanduser(configured))
        if _is_batch(path):
            return None, "config_batch"
        return (path, "config") if os.path.isfile(path) else (None, "config_missing")
    installed = home / ".gemini" / "bin" / ("agy.exe" if os.name == "nt" else "agy")
    if installed.is_file():
        return str(installed), "installer"
    on_path = which("agy.exe" if os.name == "nt" else "agy")
    if on_path and not _is_batch(on_path):
        return on_path, "path"
    return None, "none"


# ------------------------------------------------------------------ sign-in


def claude_signed_in(env: Mapping[str, str], home: Path) -> bool:
    if env.get("ANTHROPIC_API_KEY") or env.get("CLAUDE_CODE_OAUTH_TOKEN"):
        return True
    config_dir = Path(env["CLAUDE_CONFIG_DIR"]) if env.get("CLAUDE_CONFIG_DIR") else home / ".claude"
    return (config_dir / ".credentials.json").is_file()


def codex_signed_in(env: Mapping[str, str], home: Path) -> bool:
    if env.get("OPENAI_API_KEY") or env.get("CODEX_API_KEY"):
        return True
    codex_home = Path(env["CODEX_HOME"]) if env.get("CODEX_HOME") else home / ".codex"
    return (codex_home / "auth.json").is_file()


def gemini_signed_in(env: Mapping[str, str], home: Path) -> bool:
    """Gemini CLI over ACP works with an API key (or Vertex AI).

    Signing in with a personal Google account is refused for this client
    ("no longer supported for Gemini Code Assist for individuals"), so cached
    OAuth credentials do not count.
    """
    if env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY"):
        return True
    if env.get("GOOGLE_GENAI_USE_VERTEXAI", "").lower() == "true":
        return True
    dotenv = home / ".gemini" / ".env"
    try:
        text = dotenv.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return any(line.strip().startswith(("GEMINI_API_KEY=", "GOOGLE_API_KEY=")) for line in text.splitlines())


def windows_credential_exists(target: str) -> bool:
    """True if the Windows credential store has a generic credential named ``target``.

    Only its presence is checked; the secret is freed without being looked at.
    """
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    cred_read = advapi32.CredReadW
    cred_read.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    cred_read.restype = wintypes.BOOL
    cred_free = advapi32.CredFree
    cred_free.argtypes = [ctypes.c_void_p]
    pointer = ctypes.c_void_p()
    if not cred_read(target, 1, 0, ctypes.byref(pointer)):  # 1 = CRED_TYPE_GENERIC
        return False
    cred_free(pointer)
    return True


def antigravity_signed_in(env: Mapping[str, str], credential: CredentialCheck = windows_credential_exists) -> bool:
    """agy signs in with a Google account (kept in the credential store) or an API key."""
    if env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY"):
        return True
    try:
        return credential(ANTIGRAVITY_CREDENTIAL)
    except OSError:
        return False


# ------------------------------------------------------------------ registry


def check_agents(
    config: Config,
    *,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    which: Which = shutil.which,
    desktop: Callable[[Path], list[Path]] = codex_desktop_candidates,
    credential: CredentialCheck = windows_credential_exists,
) -> list[AgentStatus]:
    env = os.environ if env is None else env
    home = Path.home() if home is None else home

    def backend(backend_id: str, status: str, message: str, command: Sequence[str] = ()) -> Backend:
        return Backend(backend_id, BACKEND_TITLES[backend_id], status, message, tuple(command))

    try:
        claude_path, _ = find_cli_path(config.cli_path, env=env, home=home, which=which)
    except ConfigError:
        claude_path = None
    if not claude_path:
        claude = backend(CLAUDE_CODE, NOT_INSTALLED, "claude.exe bulunamadı. config.toml'da claude.cli_path ayarlayın.")
    elif not claude_signed_in(env, home):
        claude = backend(CLAUDE_CODE, NOT_LOGGED_IN,
                         "Giriş yapılmamış. Bilgisayarda bir kez 'claude' çalıştırıp giriş yapın.", (claude_path,))
    else:
        claude = backend(CLAUDE_CODE, AVAILABLE, "Hazır", (claude_path,))

    codex_path, codex_source = find_codex(config.codex_cli_path, env=env, home=home, which=which, desktop=desktop)
    if not codex_path:
        message = {
            "config_missing": "config.toml'daki codex.cli_path bulunamadı.",
            "config_batch": "codex.cli_path bir .cmd dosyası; codex.exe yolunu verin.",
        }.get(codex_source, "Codex bulunamadı. 'npm i -g @openai/codex' ile kurun ya da codex.cli_path ayarlayın.")
        codex = backend(CODEX_CLI, NOT_INSTALLED, message)
    elif not codex_signed_in(env, home):
        codex = backend(CODEX_CLI, NOT_LOGGED_IN, "Giriş yapılmamış. Bilgisayarda 'codex login' çalıştırın.",
                        (codex_path,))
    else:
        codex = backend(CODEX_CLI, AVAILABLE, "Hazır", (codex_path,))

    gemini_argv, gemini_source = find_gemini(config.gemini_cli_path, config.gemini_node_path, env=env, which=which)
    if not gemini_argv:
        message = {
            "config_missing": "config.toml'daki gemini.cli_path bulunamadı.",
            "config_batch": "gemini.cli_path bir .cmd dosyası; gemini.js yolunu verin.",
            "no_node": "node.exe bulunamadı. Node.js kurun ya da gemini.node_path ayarlayın.",
        }.get(gemini_source, "Gemini CLI bulunamadı. 'npm i -g @google/gemini-cli' ile kurun.")
        gemini_cli = backend(GEMINI_CLI, NOT_INSTALLED, message)
    elif not gemini_signed_in(env, home):
        gemini_cli = backend(GEMINI_CLI, NOT_LOGGED_IN,
                             "GEMINI_API_KEY ayarlanmamış. Google hesabıyla giriş bu istemcide artık "
                             "desteklenmiyor; köprüyü bir API anahtarıyla başlatın.", gemini_argv)
    else:
        gemini_cli = backend(GEMINI_CLI, AVAILABLE, "Hazır", gemini_argv)

    agy_path, agy_source = find_antigravity(config.antigravity_cli_path, home=home, which=which)
    if not agy_path:
        message = {
            "config_missing": "config.toml'daki antigravity.cli_path bulunamadı.",
            "config_batch": "antigravity.cli_path bir .cmd dosyası; agy.exe yolunu verin.",
        }.get(agy_source, "Antigravity CLI (agy) bulunamadı.")
        agy = backend(ANTIGRAVITY, NOT_INSTALLED, message)
    elif not antigravity_signed_in(env, credential):
        agy = backend(ANTIGRAVITY, NOT_LOGGED_IN,
                      "Giriş yapılmamış. Bilgisayarda bir kez 'agy' çalıştırıp Google hesabıyla giriş yapın.",
                      (agy_path,))
    else:
        agy = backend(ANTIGRAVITY, AVAILABLE, "Hazır", (agy_path,))

    return [
        agent_from_backends(CLAUDE, [claude]),
        agent_from_backends(CODEX, [codex]),
        agent_from_backends(GEMINI, [gemini_cli, agy]),
    ]


class AgentRegistry:
    """Agent statuses, re-checked at most every ``STATUS_CACHE_SECONDS``."""

    def __init__(self, config: Config, check: Callable[[Config], Sequence[AgentStatus]] = check_agents):
        self.config = config
        self._check = check
        self._cached: list[AgentStatus] = []
        self._checked_at = float("-inf")

    def statuses(self, *, fresh: bool = False) -> list[AgentStatus]:
        now = time.monotonic()
        if fresh or now - self._checked_at > STATUS_CACHE_SECONDS:
            self._cached = list(self._check(self.config))
            self._checked_at = now
        return list(self._cached)

    def get(self, agent: str, *, fresh: bool = False) -> AgentStatus | None:
        return next((s for s in self.statuses(fresh=fresh) if s.id == agent), None)

    def backends(self, *, fresh: bool = False) -> list[tuple[str, Backend]]:
        """Every ``(agent, backend)`` pair."""
        return [(status.id, b) for status in self.statuses(fresh=fresh) for b in status.all_backends()]
