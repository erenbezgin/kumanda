import os
import sys
from pathlib import Path

import pytest

from kumanda_bridge import config as config_module
from kumanda_bridge.config import (
    EXAMPLE_CONFIG_PATH,
    ConfigError,
    PathNotAllowed,
    find_cli_path,
    is_path_allowed,
    list_folders,
    load_config,
    parse_config,
    resolve_session_cwd,
)

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows-specific")


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "projects"
    (root / "app" / "src").mkdir(parents=True)
    (root / "notes.txt").write_text("x")
    (tmp_path / "projects-evil").mkdir()
    (tmp_path / "outside").mkdir()
    return tmp_path, root


# ------------------------------------------------------------------ allowed_roots


def test_empty_roots_reject_everything(tree):
    _, root = tree
    assert not is_path_allowed(root, [])
    with pytest.raises(PathNotAllowed, match="allowed_roots"):
        resolve_session_cwd(str(root), [])


def test_root_itself_and_children_are_allowed(tree):
    _, root = tree
    roots = [str(root)]
    assert resolve_session_cwd(str(root), roots) == os.path.realpath(root)
    child = root / "app" / "src"
    assert resolve_session_cwd(str(child), roots) == os.path.realpath(child)


def test_sibling_sharing_a_name_prefix_is_rejected(tree):
    tmp, root = tree
    with pytest.raises(PathNotAllowed, match="dışında"):
        resolve_session_cwd(str(tmp / "projects-evil"), [str(root)])


def test_parent_traversal_is_rejected(tree):
    _, root = tree
    sneaky = os.path.join(str(root), "app", "..", "..", "outside")
    with pytest.raises(PathNotAllowed, match="dışında"):
        resolve_session_cwd(sneaky, [str(root)])


def test_relative_path_is_rejected(tree, monkeypatch):
    _, root = tree
    monkeypatch.chdir(root)
    with pytest.raises(PathNotAllowed, match="mutlak"):
        resolve_session_cwd("app", [str(root)])


@pytest.mark.parametrize("bad", [None, 42, "", "   "])
def test_non_string_or_blank_cwd_is_rejected(tree, bad):
    _, root = tree
    with pytest.raises(PathNotAllowed):
        resolve_session_cwd(bad, [str(root)])


def test_missing_dir_and_file_are_rejected(tree):
    _, root = tree
    with pytest.raises(PathNotAllowed, match="bulunamadı"):
        resolve_session_cwd(str(root / "nope"), [str(root)])
    with pytest.raises(PathNotAllowed, match="bulunamadı"):
        resolve_session_cwd(str(root / "notes.txt"), [str(root)])


@windows_only
def test_case_and_slashes_do_not_matter_on_windows(tree):
    _, root = tree
    variant = str(root).upper().replace("\\", "/")
    assert resolve_session_cwd(variant, [str(root)])


@windows_only
def test_junction_pointing_outside_is_rejected(tree):
    import _winapi

    tmp, root = tree
    link = root / "link"
    _winapi.CreateJunction(str(tmp / "outside"), str(link))
    with pytest.raises(PathNotAllowed, match="dışında"):
        resolve_session_cwd(str(link), [str(root)])


# ------------------------------------------------------------------ folders/list


def test_folder_list_without_a_path_returns_the_roots(tree):
    tmp, root = tree
    other = tmp / "outside"
    assert list_folders(None, [str(root), str(other)]) == {
        "path": None,
        "parent": None,
        "folders": [{"name": "projects", "path": str(root)}, {"name": "outside", "path": str(other)}],
        "truncated": False,
    }
    assert list_folders(None, [])["folders"] == []


def test_folder_list_shows_visible_subfolders_sorted_by_name(tree):
    _, root = tree
    for name in ("Beta", "alpha", ".git"):
        (root / name).mkdir()
    result = list_folders(str(root), [str(root)])
    real = os.path.realpath(root)
    assert result["path"] == real
    assert result["parent"] is None  # a root has no parent to go back to
    assert [f["name"] for f in result["folders"]] == ["alpha", "app", "Beta"]  # no files, no dot folders
    assert result["folders"][1]["path"] == os.path.join(real, "app")
    assert result["truncated"] is False


def test_folder_list_below_a_root_points_to_its_parent(tree):
    _, root = tree
    result = list_folders(str(root / "app"), [str(root)])
    assert result["parent"] == os.path.realpath(root)
    assert [f["name"] for f in result["folders"]] == ["src"]


def test_folder_list_refuses_paths_outside_the_roots(tree):
    tmp, root = tree
    for path in (str(tmp / "outside"), os.path.join(str(root), "..", "outside"), "relative", str(root / "notes.txt")):
        with pytest.raises(PathNotAllowed):
            list_folders(path, [str(root)])
    with pytest.raises(PathNotAllowed, match="allowed_roots"):
        list_folders(str(root), [])


def test_folder_list_is_truncated_at_the_limit(tree):
    _, root = tree
    for name in ("a", "b", "c"):
        (root / "app" / name).mkdir()
    result = list_folders(str(root / "app"), [str(root)], limit=2)
    assert [f["name"] for f in result["folders"]] == ["a", "b"]
    assert result["truncated"] is True


@windows_only
def test_folder_list_skips_hidden_folders_and_links_leading_outside(tree):
    import _winapi
    import ctypes

    tmp, root = tree
    hidden = root / "hidden"
    hidden.mkdir()
    assert ctypes.windll.kernel32.SetFileAttributesW(str(hidden), 0x2)  # FILE_ATTRIBUTE_HIDDEN
    _winapi.CreateJunction(str(tmp / "outside"), str(root / "escape"))
    _winapi.CreateJunction(str(root / "app"), str(root / "shortcut"))
    names = [f["name"] for f in list_folders(str(root), [str(root)])["folders"]]
    assert names == ["app", "shortcut"]


# ------------------------------------------------------------------- config file


def test_example_config_has_safe_defaults():
    with EXAMPLE_CONFIG_PATH.open("rb") as f:
        cfg = parse_config(tomllib.load(f), base_dir=EXAMPLE_CONFIG_PATH.parent)
    assert cfg.allowed_roots == ()
    assert cfg.host == "127.0.0.1"
    assert cfg.permission_mode == "default"
    assert cfg.permission_timeout_seconds == 600
    assert cfg.cli_path is None
    assert cfg.data_dir == EXAMPLE_CONFIG_PATH.parent / ".data"


def test_missing_roots_are_skipped_and_duplicates_merged(tmp_path):
    cfg = parse_config({"allowed_roots": [str(tmp_path / "nope"), str(tmp_path), str(tmp_path)]})
    assert cfg.allowed_roots == (os.path.realpath(tmp_path),)


@pytest.mark.parametrize(
    "raw",
    [
        {"allowed_roots": "C:/x"},
        {"allowed_roots": ["relative/dir"]},
        {"server": {"port": "80"}},
        {"server": {"port": True}},
        {"server": {"port": 70000}},
        {"server": {"host": " "}},
        {"claude": {"setting_sources": ["bogus"]}},
        {"claude": {"permission_mode": "bypassPermissions"}},
        {"permissions": {"timeout_seconds": 0}},
        {"storage": {"replay_limit": -1}},
    ],
)
def test_invalid_values_raise(raw):
    with pytest.raises(ConfigError):
        parse_config(raw)


def test_relative_data_dir_is_based_on_config_dir(tmp_path):
    cfg_file = tmp_path / "custom.toml"
    cfg_file.write_text('[storage]\ndata_dir = "state"\n', encoding="utf-8")
    assert load_config(cfg_file).data_dir == tmp_path / "state"


def test_config_with_utf8_bom_loads(tmp_path):
    cfg_file = tmp_path / "bom.toml"
    cfg_file.write_bytes(b"\xef\xbb\xbf" + f"allowed_roots = ['{tmp_path}']\n".encode())
    assert load_config(cfg_file).allowed_roots == (os.path.realpath(tmp_path),)


def test_explicit_missing_config_raises(tmp_path):
    with pytest.raises(ConfigError, match="bulunamadı"):
        load_config(tmp_path / "missing.toml")


# ---------------------------------------------------------------------- cli_path


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


def test_configured_cli_path_wins(tmp_path):
    exe = _touch(tmp_path / "custom" / "claude.exe")
    assert find_cli_path(str(exe), is_windows=True) == (str(exe), "config")


def test_configured_cli_path_must_exist(tmp_path):
    with pytest.raises(ConfigError, match="bulunamadı"):
        find_cli_path(str(tmp_path / "claude.exe"), is_windows=True)


def test_configured_batch_shim_is_rejected_on_windows(tmp_path):
    shim = _touch(tmp_path / "claude.cmd")
    with pytest.raises(ConfigError, match="claude.exe"):
        find_cli_path(str(shim), is_windows=True)


def test_autodetect_order_on_windows(tmp_path):
    appdata, home = tmp_path / "AppData", tmp_path / "home"
    env = {"APPDATA": str(appdata)}
    npm_exe = _touch(appdata / "npm/node_modules/@anthropic-ai/claude-code/bin/claude.exe")
    local_exe = _touch(home / ".local/bin/claude.exe")

    def find(which=lambda name: None):
        return find_cli_path(None, env=env, home=home, which=which, is_windows=True)

    assert find() == (str(npm_exe), "auto")
    npm_exe.unlink()
    assert find() == (str(local_exe), "auto")
    local_exe.unlink()
    assert find(lambda name: "X:/bin/claude.exe") == ("X:/bin/claude.exe", "path")
    assert find(lambda name: "X:/npm/claude.cmd") == (None, "sdk")
    assert find() == (None, "sdk")


# ------------------------------------------------------------------ temp folders


def test_temp_folders_are_recognised(tmp_path):
    temp = tmp_path / "Temp"
    (temp / "sub").mkdir(parents=True)
    other = tmp_path / "work"
    other.mkdir()
    assert config_module.is_temp_path(temp / "sub", [str(temp)], any_user_temp=False)
    assert not config_module.is_temp_path(other, [str(temp)], any_user_temp=False)
    # Any user's AppData\Local\Temp, whatever the case and slashes.
    assert config_module.is_temp_path(r"C:\Users\someone\AppData\Local\Temp\x", [])
    assert config_module.is_temp_path("c:/users/SOMEONE/appdata/local/TEMP", [])
    assert not config_module.is_temp_path(r"C:\Users\someone\AppData\Local\Temporary Projects", [])
    env = {"TEMP": r"D:\t", "TMP": r"D:\t", "LOCALAPPDATA": r"C:\L", "SystemRoot": r"C:\Windows"}
    dirs = config_module.system_temp_dirs(env)
    assert r"D:\t" in dirs and r"C:\L\Temp" in dirs and r"C:\Windows\Temp" in dirs


def test_temp_roots_are_a_config_error(fake_temp_dir):
    (fake_temp_dir / "project").mkdir()
    with pytest.raises(ConfigError, match="geçici"):
        parse_config({"allowed_roots": [str(fake_temp_dir / "project")]})


def test_sessions_cannot_open_in_temp_inside_an_allowed_root(tmp_path, monkeypatch):
    root = tmp_path / "home"
    temp = root / "AppData" / "Local" / "Temp" / "x"
    temp.mkdir(parents=True)
    monkeypatch.setattr(config_module, "temp_check",
                        lambda path: config_module.is_temp_path(path, [str(root / "AppData" / "Local" / "Temp")],
                                                                any_user_temp=False))
    with pytest.raises(PathNotAllowed, match="geçici"):
        resolve_session_cwd(str(temp), [str(root)])
    assert resolve_session_cwd(str(root), [str(root)]) == os.path.realpath(root)


def test_approvals_settings():
    config = parse_config({"approvals": {"max_mode": "edits", "never_auto_commands": [r"\bnpm\s+publish\b"],
                                         "never_auto_paths": ["*.sqlite", " "]}})
    assert config.max_approval_mode == "edits"
    assert config.never_auto_commands == (r"\bnpm\s+publish\b",)
    assert config.never_auto_paths == ("*.sqlite",)
    assert parse_config({}).max_approval_mode == "all"
    with pytest.raises(ConfigError, match="max_mode"):
        parse_config({"approvals": {"max_mode": "yolo"}})
    with pytest.raises(ConfigError, match="düzenli ifade"):
        parse_config({"approvals": {"never_auto_commands": ["(unclosed"]}})


# ---------------------------------------------------------------------- tailscale


def test_tailscale_defaults():
    config = parse_config({})
    assert config.tailscale_https_port == 443
    assert config.tailscale_local_port == 8766
    assert config.tailscale_allowed_logins == ()
    assert config.tailscale_verify_peer is True
    assert config.tailscale_cli_path is None


def test_tailscale_section_is_read_and_logins_deduplicated():
    config = parse_config({"tailscale": {
        "cli_path": " C:/ts/tailscale.exe ", "https_port": 8443, "local_port": 9000,
        "allowed_logins": ["Ben@Gmail.com", "ben@gmail.com", " ", "esim@github"], "verify_peer": False,
        "wait_seconds": 5,
    }})
    assert config.tailscale_cli_path == "C:/ts/tailscale.exe"
    assert (config.tailscale_https_port, config.tailscale_local_port) == (8443, 9000)
    assert config.tailscale_allowed_logins == ("Ben@Gmail.com", "esim@github")
    assert config.tailscale_verify_peer is False
    assert config.tailscale_wait_seconds == 5


@pytest.mark.parametrize("tailscale, match", [
    ({"https_port": 444}, "https_port"),
    ({"local_port": 0}, "local_port"),
    ({"local_port": 8765}, "aynı olamaz"),
    ({"allowed_logins": ["no at sign"]}, "allowed_logins"),
    ({"allowed_logins": "ben@gmail.com"}, "allowed_logins"),
    ({"verify_peer": "yes"}, "verify_peer"),
    ({"wait_seconds": -1}, "wait_seconds"),
])
def test_bad_tailscale_settings_are_refused(tailscale, match):
    with pytest.raises(ConfigError, match=match):
        parse_config({"tailscale": tailscale})


# ----------------------------------------------------------------------- terminal


def test_terminal_defaults_match_the_example():
    with EXAMPLE_CONFIG_PATH.open("rb") as f:
        example = parse_config(tomllib.load(f), base_dir=EXAMPLE_CONFIG_PATH.parent)
    for cfg in (parse_config({}), example):
        assert cfg.terminal_shell == "powershell"
        assert cfg.terminal_idle_minutes == 10
        assert cfg.terminal_max_tabs == 4
        assert cfg.terminal_scrollback_kb == 1024


def test_terminal_section_is_read():
    cfg = parse_config({"terminal": {"shell": "pwsh", "idle_minutes": 1, "max_tabs": 8, "scrollback_kb": 64}})
    assert (cfg.terminal_shell, cfg.terminal_idle_minutes) == ("pwsh", 1)
    assert (cfg.terminal_max_tabs, cfg.terminal_scrollback_kb) == (8, 64)


@pytest.mark.parametrize("terminal, match", [
    ({"shell": "cmd"}, "shell"),
    ({"shell": "C:/x/powershell.exe"}, "shell"),
    ({"idle_minutes": 0}, "idle_minutes"),
    ({"idle_minutes": 11}, "idle_minutes"),
    ({"idle_minutes": 2.5}, "idle_minutes"),
    ({"max_tabs": 0}, "max_tabs"),
    ({"max_tabs": 9}, "max_tabs"),
    ({"scrollback_kb": 63}, "scrollback_kb"),
    ({"scrollback_kb": 4097}, "scrollback_kb"),
])
def test_bad_terminal_settings_are_refused(terminal, match):
    with pytest.raises(ConfigError, match=match):
        parse_config({"terminal": terminal})


@pytest.mark.parametrize("raw, command", [
    ({"terminal": {"enabled": True}}, "switch terminal on"),
    ({"files": {"write_enabled": True}}, "switch files-write on"),
])
def test_switch_keys_in_config_are_warned_about(raw, command, caplog):
    parse_config(raw)
    assert command in caplog.text


def test_files_transfer_limit():
    with EXAMPLE_CONFIG_PATH.open("rb") as f:
        example = parse_config(tomllib.load(f), base_dir=EXAMPLE_CONFIG_PATH.parent)
    assert parse_config({}).files_max_transfer_mb == 100 == example.files_max_transfer_mb
    for value in (1, 1024):
        assert parse_config({"files": {"max_transfer_mb": value}}).files_max_transfer_mb == value
    for bad in (0, 1025, 1.5, "100", True):
        with pytest.raises(ConfigError):
            parse_config({"files": {"max_transfer_mb": bad}})
