import os
import sys
from pathlib import Path

import pytest

from kumanda_bridge.config import (
    EXAMPLE_CONFIG_PATH,
    ConfigError,
    PathNotAllowed,
    find_cli_path,
    is_path_allowed,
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
