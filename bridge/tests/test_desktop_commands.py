"""Tests for command builders, path resolution, and frozen entrypoint dispatch."""

from pathlib import Path

from kumanda_desktop import entrypoint
from kumanda_desktop.commands import (
    build_autostart_command,
    build_bridge_command,
    build_doctor_command,
)
from kumanda_desktop.paths import resolve_paths


def test_build_bridge_command_source_and_frozen(tmp_path):
    scripts = tmp_path / "Scripts"
    scripts.mkdir()
    (scripts / "python.exe").write_text("")
    (scripts / "pythonw.exe").write_text("")
    cfg = tmp_path / "config.toml"
    log = tmp_path / "bridge.log"

    src_cmd = build_bridge_command(
        cfg, tailscale=True, log_file=log, frozen=False, executable=str(scripts / "pythonw.exe")
    )
    assert src_cmd == [
        str(scripts / "python.exe"),
        "-m",
        "kumanda_bridge",
        "--config",
        str(cfg),
        "--tailscale",
        "--log-level",
        "info",
        "--log-file",
        str(log),
    ]
    assert "--show-url" not in src_cmd

    frozen_cmd = build_bridge_command(
        cfg, tailscale=False, log_file=log, frozen=True, executable=r"C:\Apps\kumanda\kumanda.exe"
    )
    assert frozen_cmd == [
        r"C:\Apps\kumanda\kumanda.exe",
        "--bridge",
        "--config",
        str(cfg),
        "--log-level",
        "info",
        "--log-file",
        str(log),
    ]


def test_build_doctor_command_source_and_frozen():
    cfg = Path(r"C:\data\config.toml")
    assert build_doctor_command(
        cfg, tailscale=True, frozen=False, executable=r"C:\py\python.exe"
    ) == [r"C:\py\python.exe", "-m", "kumanda_bridge", "--config", str(cfg), "--tailscale", "doctor", "--json"]
    assert build_doctor_command(
        cfg, tailscale=False, frozen=True, executable=r"C:\app\kumanda.exe"
    ) == [r"C:\app\kumanda.exe", "--bridge", "--config", str(cfg), "doctor", "--json"]


def test_build_autostart_command_quotes_exe_and_prefers_pythonw(tmp_path):
    spaced = tmp_path / "My App" / "Scripts"
    spaced.mkdir(parents=True)
    (spaced / "python.exe").write_text("")
    (spaced / "pythonw.exe").write_text("")
    cfg = tmp_path / "My Config" / "config.toml"

    src = build_autostart_command(config_path=cfg, frozen=False, executable=str(spaced / "python.exe"))
    assert src.startswith(f'"{spaced / "pythonw.exe"}" -m kumanda_desktop --config ')
    assert f'"{cfg}"' in src

    frozen = build_autostart_command(frozen=True, executable=r"C:\Users\kullanici\AppData\Local\Programs\kumanda\kumanda.exe")
    assert frozen == r'"C:\Users\kullanici\AppData\Local\Programs\kumanda\kumanda.exe"'


def test_resolve_paths_frozen_uses_localappdata():
    env = {"LOCALAPPDATA": r"C:\Users\kullanici\AppData\Local"}
    paths = resolve_paths(frozen=True, env=env)
    expected = Path(r"C:\Users\kullanici\AppData\Local\kumanda")
    assert paths.config_path == expected / "config.toml"
    assert paths.prefs_path == expected / "desktop.json"
    assert paths.desktop_log_path == expected / "desktop.log"


def test_resolve_paths_explicit_config_keeps_state_beside_it(tmp_path):
    cfg = tmp_path / "custom" / "config.toml"
    paths = resolve_paths(config_path=cfg, frozen=False)
    assert paths.config_path == cfg.resolve()
    assert paths.prefs_path == cfg.resolve().parent / "desktop.json"


def test_entrypoint_needs_default_config_checks_flags():
    assert entrypoint._needs_default_config([]) is True
    assert entrypoint._needs_default_config(["doctor", "--json"]) is True
    assert entrypoint._needs_default_config(["--config", "x.toml"]) is False
    assert entrypoint._needs_default_config(["--config=x.toml"]) is False
    assert entrypoint._needs_default_config(["--help"]) is False
    assert entrypoint._needs_default_config(["--version"]) is False


def test_entrypoint_dispatches_bridge_uninstall_and_desktop(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(entrypoint, "default_app_data_dir", lambda frozen=True: tmp_path)
    monkeypatch.setattr(entrypoint, "bundled_resource", lambda name: tmp_path / "missing-example.toml")

    from kumanda_bridge import __main__ as bridge_main
    from kumanda_desktop import app, installer

    monkeypatch.setattr(bridge_main, "main", lambda argv: (seen.setdefault("bridge", argv), 0)[1])
    monkeypatch.setattr(installer, "main", lambda argv: (seen.setdefault("uninstall", argv), 0)[1])
    monkeypatch.setattr(app, "main", lambda argv: (seen.setdefault("desktop", argv), 0)[1])

    assert entrypoint.main(["--bridge", "doctor", "--json"]) == 0
    assert seen["bridge"] == ["--config", str(tmp_path / "config.toml"), "doctor", "--json"]
    assert (tmp_path / "config.toml").is_file()

    assert entrypoint.main(["--uninstall", "--silent"]) == 0
    assert seen["uninstall"] == ["--uninstall", "--silent"]

    assert entrypoint.main(["--config", "c.toml"]) == 0
    assert seen["desktop"] == ["--config", "c.toml"]
