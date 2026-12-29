"""Command-line builders for the bridge, doctor, and autostart entry.

Tokens and ``--show-url`` are intentionally never accepted here so they can
never appear on a process command line.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from .paths import is_frozen


def resolve_console_python(executable: str) -> str:
    """Prefer python.exe over pythonw.exe for child console processes.

    With ``CREATE_NO_WINDOW``, python.exe gets a hidden console so Windows
    can deliver ``CTRL_BREAK_EVENT`` cleanly without showing any window.
    """
    exe = Path(executable)
    if exe.name.lower() == "pythonw.exe":
        sibling = exe.with_name("python.exe")
        if sibling.is_file():
            return str(sibling)
    return str(exe)


def resolve_windowless_python(executable: str) -> str:
    """Prefer pythonw.exe over python.exe when launching the tray at logon."""
    exe = Path(executable)
    if exe.name.lower() == "python.exe":
        sibling = exe.with_name("pythonw.exe")
        if sibling.is_file():
            return str(sibling)
    return str(exe)


def _bridge_prefix(*, frozen: bool, executable: str) -> list[str]:
    if frozen:
        return [executable, "--bridge"]
    return [resolve_console_python(executable), "-m", "kumanda_bridge"]


def build_bridge_command(
    config_path: Path,
    *,
    tailscale: bool,
    log_file: Path,
    log_level: str = "info",
    host: str | None = None,
    port: int | None = None,
    frozen: bool | None = None,
    executable: str | None = None,
) -> list[str]:
    """Build argv for running the kumanda bridge subprocess."""
    use_frozen = is_frozen() if frozen is None else frozen
    exe = executable or sys.executable
    args = [*_bridge_prefix(frozen=use_frozen, executable=exe), "--config", str(config_path)]
    if host:
        args.extend(["--host", host])
    if port is not None:
        args.extend(["--port", str(port)])
    if tailscale:
        args.append("--tailscale")
    args.extend(["--log-level", log_level, "--log-file", str(log_file)])
    return args


def build_doctor_command(
    config_path: Path,
    *,
    tailscale: bool = False,
    frozen: bool | None = None,
    executable: str | None = None,
) -> list[str]:
    """Build argv for ``kumanda_bridge doctor --json``."""
    use_frozen = is_frozen() if frozen is None else frozen
    exe = executable or sys.executable
    args = [*_bridge_prefix(frozen=use_frozen, executable=exe), "--config", str(config_path)]
    if tailscale:
        args.append("--tailscale")
    args.extend(["doctor", "--json"])
    return args


def build_autostart_command(
    *,
    config_path: Path | None = None,
    frozen: bool | None = None,
    executable: str | None = None,
) -> str:
    """Build the quoted command line stored in HKCU Run for this tray app."""
    use_frozen = is_frozen() if frozen is None else frozen
    exe = executable or sys.executable
    if use_frozen:
        argv = [exe]
    else:
        argv = [resolve_windowless_python(exe), "-m", "kumanda_desktop"]
    if config_path is not None:
        argv.extend(["--config", str(config_path)])
    # Always quote the executable path so HKCU Run parses paths with spaces safely.
    rest = subprocess.list2cmdline(argv[1:])
    quoted_exe = f'"{argv[0]}"'
    return f"{quoted_exe} {rest}" if rest else quoted_exe
