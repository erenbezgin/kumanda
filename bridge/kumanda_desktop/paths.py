"""Path resolution for source and PyInstaller-frozen runs."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "kumanda"
DISPLAY_NAME = "kumanda Masaüstü"
CONFIG_FILE_NAME = "config.toml"
EXAMPLE_CONFIG_NAME = "config.example.toml"
PREFS_FILE_NAME = "desktop.json"
DESKTOP_LOG_NAME = "desktop.log"
BRIDGE_LOG_NAME = "bridge.log"
DATA_DIR_NAME = ".data"
SHORTCUT_FILE_NAME = "kumanda.lnk"
RUN_VALUE_NAME = "kumanda-desktop"
UNINSTALL_KEY_NAME = "kumanda"

BRIDGE_DIR = Path(__file__).resolve().parent.parent


def is_frozen() -> bool:
    """True when running inside a PyInstaller executable."""
    return bool(getattr(sys, "frozen", False))


def local_appdata(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    raw = env.get("LOCALAPPDATA")
    if raw:
        return Path(raw)
    return Path.home() / "AppData" / "Local"


def roaming_appdata(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    raw = env.get("APPDATA")
    if raw:
        return Path(raw)
    return Path.home() / "AppData" / "Roaming"


def default_app_data_dir(
    *, frozen: bool | None = None, env: Mapping[str, str] | None = None
) -> Path:
    """Where config.toml, desktop.json, logs, and .data live by default."""
    if is_frozen() if frozen is None else frozen:
        return local_appdata(env) / APP_NAME
    return BRIDGE_DIR


def default_install_dir(env: Mapping[str, str] | None = None) -> Path:
    return local_appdata(env) / "Programs" / APP_NAME


def start_menu_shortcut_path(env: Mapping[str, str] | None = None) -> Path:
    return (
        roaming_appdata(env)
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / SHORTCUT_FILE_NAME
    )


def bundled_resource(relative: str) -> Path:
    """Locate a bundled file in PyInstaller ``_MEIPASS`` or in ``bridge/``."""
    base = Path(getattr(sys, "_MEIPASS", BRIDGE_DIR))
    return base / relative


@dataclass(frozen=True)
class DesktopPaths:
    config_path: Path
    prefs_path: Path
    desktop_log_path: Path
    example_config_path: Path

    @property
    def base_dir(self) -> Path:
        return self.config_path.parent

    def bridge_log_path(self, data_dir: Path) -> Path:
        return data_dir / BRIDGE_LOG_NAME


def resolve_paths(
    *,
    config_path: Path | None = None,
    frozen: bool | None = None,
    env: Mapping[str, str] | None = None,
) -> DesktopPaths:
    """Resolve config, preferences, log, and example config paths."""
    use_frozen = is_frozen() if frozen is None else frozen
    if config_path is not None:
        resolved_config = config_path.resolve()
        # Keep desktop state next to an explicit config unless running frozen default.
        base = resolved_config.parent
        prefs_path = base / PREFS_FILE_NAME
        desktop_log = base / DESKTOP_LOG_NAME
    elif use_frozen:
        base = local_appdata(env) / APP_NAME
        resolved_config = base / CONFIG_FILE_NAME
        prefs_path = base / PREFS_FILE_NAME
        desktop_log = base / DESKTOP_LOG_NAME
    else:
        resolved_config = BRIDGE_DIR / CONFIG_FILE_NAME
        data = BRIDGE_DIR / DATA_DIR_NAME
        prefs_path = data / PREFS_FILE_NAME
        desktop_log = data / DESKTOP_LOG_NAME
    example = bundled_resource(EXAMPLE_CONFIG_NAME)
    return DesktopPaths(
        config_path=resolved_config,
        prefs_path=prefs_path,
        desktop_log_path=desktop_log,
        example_config_path=example,
    )
