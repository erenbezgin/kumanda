"""Tests for comment-preserving config.toml editing and allowed_roots checks."""

import os
import sys
from pathlib import Path

import pytest

from kumanda_bridge.config import ConfigError, load_config
from kumanda_desktop.settings import (
    backup_path,
    check_allowed_root,
    ensure_config,
    read_raw_allowed_roots,
    update_allowed_roots_text,
    write_allowed_roots,
)

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows-specific")


def test_update_preserves_comments_other_settings_and_trailing_comment():
    original = (
        "# Top comment\n"
        "# Second comment\n"
        "allowed_roots = []  # inline note\n"
        "\n"
        "[server]\n"
        "# keep this comment\n"
        'host = "127.0.0.1"\n'
        "port = 8777\n"
        "\n"
        "[permissions]\n"
        "timeout_seconds = 123\n"
    )
    updated = update_allowed_roots_text(original, [r"C:\projeler\alpha", r"D:\o'neil\kod"])
    assert "# Top comment" in updated
    assert "# Second comment" in updated
    assert "# keep this comment" in updated
    assert "]  # inline note" in updated
    assert "port = 8777" in updated
    assert "timeout_seconds = 123" in updated
    parsed = tomllib.loads(updated)
    assert parsed["allowed_roots"] == [r"C:\projeler\alpha", r"D:\o'neil\kod"]
    assert parsed["server"]["port"] == 8777
    assert parsed["permissions"]["timeout_seconds"] == 123


def test_update_replaces_multiline_array_with_brackets_and_comments():
    original = (
        "# header\n"
        "allowed_roots = [\n"
        "    # old comment\n"
        "    'C:\\a[1]', # bracket in string\n"
        '    "D:\\\\b]2",\n'
        "] # end comment\n"
        "\n"
        "[server]\n"
        "port = 8765\n"
    )
    updated = update_allowed_roots_text(original, [])
    assert "# header" in updated
    assert "allowed_roots = [] # end comment" in updated
    assert "C:\\a[1]" not in updated
    assert tomllib.loads(updated)["allowed_roots"] == []


def test_update_preserves_crlf_and_handles_missing_key_and_multiline_string():
    original = (
        'note = """\r\n'
        "[not_a_table]\r\n"
        '"""\r\n'
        "[server]\r\n"
        "port = 9000\r\n"
    )
    updated = update_allowed_roots_text(original, [r"C:\projeler\bir"])
    assert "\r\n" in updated
    assert "\n" not in updated.replace("\r\n", "")
    parsed = tomllib.loads(updated)
    assert parsed["allowed_roots"] == [r"C:\projeler\bir"]
    assert parsed["server"]["port"] == 9000


def test_write_allowed_roots_atomic_backup_and_validation(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    cfg_path = tmp_path / "config.toml"
    original = (
        "# keep me\n"
        "allowed_roots = []\n"
        "\n"
        "[server]\n"
        'host = "127.0.0.1"\n'
        "port = 8765\n"
    )
    cfg_path.write_text(original, encoding="utf-8")

    cfg = write_allowed_roots(cfg_path, [str(proj)])
    assert cfg.source_path == cfg_path
    assert cfg.allowed_roots == (os.path.realpath(proj),)
    assert backup_path(cfg_path).read_text(encoding="utf-8") == original
    assert "# keep me" in cfg_path.read_text(encoding="utf-8")
    assert not list(tmp_path.glob("*.tmp"))


def test_write_allowed_roots_rejects_invalid_config_without_replacing_file(tmp_path):
    cfg_path = tmp_path / "config.toml"
    broken = (
        "allowed_roots = []\n"
        "[tailscale]\n"
        "https_port = 999\n"
    )
    cfg_path.write_text(broken, encoding="utf-8")

    with pytest.raises(ConfigError, match="https_port"):
        write_allowed_roots(cfg_path, [str(tmp_path)])
    assert cfg_path.read_text(encoding="utf-8") == broken
    assert not backup_path(cfg_path).exists()
    assert not list(tmp_path.glob("*.tmp"))


def test_read_raw_allowed_roots_keeps_missing_entries(tmp_path):
    cfg_path = tmp_path / "config.toml"
    missing = str(tmp_path / "deleted-folder")
    cfg_path.write_text(f"allowed_roots = ['{missing}']\n", encoding="utf-8")
    assert read_raw_allowed_roots(cfg_path) == [missing]


def test_ensure_config_copies_example_once(tmp_path):
    example = tmp_path / "config.example.toml"
    example.write_text("# example\nallowed_roots = []\n", encoding="utf-8")
    cfg_path = tmp_path / "sub" / "config.toml"
    ensure_config(cfg_path, example)
    assert "# example" in cfg_path.read_text(encoding="utf-8")

    cfg_path.write_text("# custom\nallowed_roots = []\n", encoding="utf-8")
    ensure_config(cfg_path, example)
    assert "# custom" in cfg_path.read_text(encoding="utf-8")


def test_check_allowed_root_accepts_project_and_rejects_bad_paths(tmp_path):
    home = tmp_path / "home"
    proj = home / "projects" / "demo"
    win_dir = tmp_path / "Windows"
    prog_dir = tmp_path / "Program Files"
    prog86_dir = tmp_path / "Program Files (x86)"
    temp_dir = tmp_path / "Temp"
    for d in (proj, win_dir / "System32", prog_dir / "App", prog86_dir, temp_dir / "work"):
        d.mkdir(parents=True)

    env = {
        "USERPROFILE": str(home),
        "SystemRoot": str(win_dir),
        "ProgramFiles": str(prog_dir),
        "ProgramFiles(x86)": str(prog86_dir),
        "TEMP": str(temp_dir),
        "TMP": str(temp_dir),
    }

    assert check_allowed_root(str(proj), env=env, home=home, any_user_temp=False) is None
    assert "boş" in (check_allowed_root("  ", env=env, home=home, any_user_temp=False) or "")
    assert "mutlak" in (check_allowed_root("relative/dir", env=env, home=home, any_user_temp=False) or "")
    assert "bulunamadı" in (check_allowed_root(str(tmp_path / "nope"), env=env, home=home, any_user_temp=False) or "")
    assert "ana klasör" in (check_allowed_root(str(home), env=env, home=home, any_user_temp=False) or "")
    assert "Windows" in (check_allowed_root(str(win_dir), env=env, home=home, any_user_temp=False) or "")
    assert "Windows" in (check_allowed_root(str(win_dir / "System32"), env=env, home=home, any_user_temp=False) or "")
    assert "Program Files" in (check_allowed_root(str(prog_dir / "App"), env=env, home=home, any_user_temp=False) or "")
    assert "Program Files" in (check_allowed_root(str(prog86_dir), env=env, home=home, any_user_temp=False) or "")
    assert "TEMP" in (check_allowed_root(str(temp_dir / "work"), env=env, home=home, any_user_temp=False) or "")


@pytest.mark.parametrize("drive_root", ["C:\\", "D:/", "\\\\server\\share"])
@windows_only
def test_check_allowed_root_rejects_drive_roots(drive_root):
    reason = check_allowed_root(drive_root, must_exist=False)
    assert reason is not None and "Sürücü kökü" in reason


@windows_only
def test_check_allowed_root_rejects_any_user_appdata_temp():
    reason = check_allowed_root(r"C:\Users\kullanici\AppData\Local\Temp\proje", must_exist=False)
    assert reason is not None and "TEMP" in reason


@windows_only
def test_check_allowed_root_rejects_junction_to_windows(tmp_path):
    import _winapi

    win_dir = tmp_path / "Windows"
    win_dir.mkdir()
    link = tmp_path / "safe-looking"
    _winapi.CreateJunction(str(win_dir), str(link))
    env = {"SystemRoot": str(win_dir)}
    reason = check_allowed_root(str(link), env=env, home=tmp_path / "home", any_user_temp=False)
    assert reason is not None and "Windows" in reason


def test_load_config_still_works_on_written_file(tmp_path):
    proj = tmp_path / "code"
    proj.mkdir()
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text("allowed_roots = []\n", encoding="utf-8")
    write_allowed_roots(cfg_path, [str(proj)])
    assert load_config(cfg_path).allowed_roots == (os.path.realpath(proj),)
