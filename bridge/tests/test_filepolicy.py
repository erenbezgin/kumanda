"""Security tests for filepolicy and winfs on real NTFS (TASARIM.md §10)."""

from __future__ import annotations

import ctypes
import importlib.util
import os
import sys
import threading
import types
from dataclasses import dataclass
from pathlib import Path

import pytest

import kumanda_bridge
from kumanda_bridge import config as config_module
from kumanda_bridge import filepolicy, files, winfs
from kumanda_bridge.config import Config, PathNotAllowed
from kumanda_bridge.filepolicy import (
    BLOCKED_BRIDGE,
    BLOCKED_GIT,
    BLOCKED_HARD_LINK,
    BLOCKED_OUTSIDE,
    BLOCKED_SECRET,
    BLOCKED_TEMP,
    Blocked,
    FileContext,
    Protected,
    check_syntax,
    judge,
    open_checked,
    protected_paths,
)

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows NTFS policy tests")


# ------------------------------------------------------------ textcodec stub


@dataclass(frozen=True)
class _StubTextFile:
    text: str
    encoding: str
    eol: str
    editable: bool


def _stub_decode(raw: bytes) -> _StubTextFile | None:
    if b"\x00" in raw:
        return None
    text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
    return _StubTextFile(text=text, encoding="utf-8", eol="lf", editable=True)


@pytest.fixture(autouse=True)
def ensure_textcodec(monkeypatch):
    """Provide a minimal textcodec stub when the sibling worker's module is not yet merged."""
    if importlib.util.find_spec("kumanda_bridge.textcodec") is not None:
        return
    stub = types.SimpleNamespace(TextFile=_StubTextFile, decode=_stub_decode)
    monkeypatch.setitem(sys.modules, "kumanda_bridge.textcodec", stub)
    monkeypatch.setattr(kumanda_bridge, "textcodec", stub, raising=False)


# ------------------------------------------------------------------ fixtures


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "proj"
    (root / "sub").mkdir(parents=True)
    (root / "ok.txt").write_text("merhaba\n", encoding="utf-8")
    (root / "sub" / "inside.txt").write_text("icerik\n", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "exists.txt").write_text("outside-secret-marker\n", encoding="utf-8")
    real_root = Path(os.path.realpath(root))
    real_outside = Path(os.path.realpath(outside))
    ctx = FileContext(roots=(str(real_root),), protected=Protected())
    return real_root, real_outside, ctx


# -------------------------------------------------------------------- syntax


def _invalid_syntax_cases() -> list[object]:
    cases: list[object] = [
        # Non-string, empty, relative, drive-relative, root-relative, env/tilde
        None,
        42,
        "",
        "   ",
        "file.txt",
        r"sub\file.txt",
        r"\Windows\win.ini",
        "/etc/passwd",
        "/C:/proj/a.txt",
        "C:relative.txt",
        "C:",
        r"~\file.txt",
        "~/file.txt",
        r"%TEMP%\file.txt",
        "İ:\\proj\\a.txt",
        # UNC, device prefixes, doubled/mixed separators
        r"\\server\share\a.txt",
        "//server/share/a.txt",
        r"\\?\C:\proj\a.txt",
        r"\\.\C:\proj\a.txt",
        r"\\.\PhysicalDrive0",
        "//?/C:/proj/a.txt",
        "//./COM1",
        r"C:\proj\\a.txt",
        "C:/proj//a.txt",
        "C:\\proj\\/a.txt",
        "C:/proj/\\a.txt",
        # NUL and control characters
        "C:\\proj\\a\x00.txt",
        "C:\\proj\\a\n.txt",
        "C:\\proj\\a\r.txt",
        "C:\\proj\\a\t.txt",
        "C:\\proj\\a\x01.txt",
        "C:\\proj\\a\x1f.txt",
        "C:\\proj\\a\x7f.txt",
        # Forbidden characters <>"|?*
        r"C:\proj\a<b.txt",
        r"C:\proj\a>b.txt",
        'C:\\proj\\a"b.txt',
        r"C:\proj\a|b.txt",
        r"C:\proj\a?b.txt",
        r"C:\proj\a*b.txt",
        # Colon after drive letter (ADS, ::$DATA)
        r"C:\proj\f.txt:stream",
        r"C:\proj\f.txt::$DATA",
        r"C:\proj\f.txt:Zone.Identifier:$DATA",
        r"C::\proj\f.txt",
        # Dot and dot-dot components
        r"C:\proj\.",
        r"C:\proj\..",
        r"C:\proj\a\..\b.txt",
        r"C:\proj\.\a.txt",
        r"C:\.",
        r"C:\..",
        # Components ending in a dot or space
        r"C:\proj\f.txt.",
        r"C:\proj\f.txt ",
        r"C:\proj\f.txt. ",
        r"C:\proj\sub.\f.txt",
        r"C:\proj\sub \f.txt",
        r"C:\proj\...",
        # Component > 255 and total path > 1000
        "C:\\proj\\" + "a" * 256,
        "C:\\" + "\\".join(["a" * 200] * 5),
    ]
    # Device names (bare, mixed case, with extensions, with trailing space before dot, as folder)
    devices = [
        "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
        *(f"COM{d}" for d in "0123456789\u00b9\u00b2\u00b3"),
        *(f"LPT{d}" for d in "0123456789\u00b9\u00b2\u00b3"),
    ]
    for dev in devices:
        cases.append(f"C:\\proj\\{dev}")
        cases.append(f"C:\\proj\\{dev.lower()}.txt")
        cases.append(f"C:\\proj\\{dev}.tar.gz")
        cases.append(f"C:\\proj\\{dev} .log")
        cases.append(f"C:\\proj\\{dev}\\child.txt")
    return cases


def test_syntax_refuses_dotdot_unc_device_ads_trailing(monkeypatch):
    """Every forbidden form in TASARIM.md §4.1 step 1 is refused with zero CreateFileW calls."""
    called: list[object] = []

    def forbid(*args, **kwargs):
        called.append(args)
        raise AssertionError("CreateFileW must not be called for invalid syntax")

    monkeypatch.setattr(winfs, "open_handle", forbid)
    if os.name == "nt":
        monkeypatch.setattr(winfs._k32, "CreateFileW", forbid)

    ctx = FileContext(roots=(r"C:\proj",), protected=Protected())
    for bad in _invalid_syntax_cases():
        with pytest.raises(PathNotAllowed):
            check_syntax(bad)
        with pytest.raises(PathNotAllowed):
            open_checked(bad, ctx)

    assert called == []

    # Valid paths pass untouched (never repaired).
    for good in (
        r"C:\proj\ok.txt",
        r"C:\proj\.env",
        r"C:\proj\console.py",
        r"C:\proj\COM10.txt",
        r"C:\proj\null.py",
        "C:\\",
        "C:\\proj\\" + "a" * 255,
    ):
        assert check_syntax(good) == good


def test_non_local_final_path_refused():
    assert winfs._strip_final_prefix(r"\\?\C:\proj\a.txt") == r"C:\proj\a.txt"
    assert winfs._strip_final_prefix("\\\\?\\D:\\") == "D:\\"
    for bad in (
        r"\\?\UNC\server\share\a.txt",
        r"\\?\unc\server\share\a.txt",
        r"\\?\Volume{12345678-1234-1234-1234-1234567890ab}\a.txt",
        r"\\server\share\a.txt",
    ):
        with pytest.raises(winfs.NonLocalFinalPath):
            winfs._strip_final_prefix(bad)


# ----------------------------------------------------- junctions & symlinks


@windows_only
@pytest.mark.parametrize("kind", ["junction", "symlink"])
def test_junction_and_symlink_out_of_root_refused(workspace, kind):
    import _winapi

    root, outside, ctx = workspace
    escape_dir = root / "escape"
    escape_file: Path | None = None

    if kind == "junction":
        _winapi.CreateJunction(str(outside), str(escape_dir))
    else:
        try:
            os.symlink(str(outside), str(escape_dir), target_is_directory=True)
            escape_file = root / "escape_file.txt"
            os.symlink(str(outside / "exists.txt"), str(escape_file))
        except OSError as e:
            pytest.skip(f"symlink privilege unavailable on this machine: {e}")

    # Direct open (read & write), list, stat, read, download and search through escaping link fail.
    for target in (escape_dir, escape_dir / "exists.txt", escape_dir / "missing.txt"):
        with pytest.raises(PathNotAllowed):
            open_checked(str(target), ctx, write=False)
        with pytest.raises(PathNotAllowed):
            open_checked(str(target), ctx, write=True)

    with pytest.raises(PathNotAllowed):
        files.list_dir(ctx, str(escape_dir))
    with pytest.raises(PathNotAllowed):
        files.stat(ctx, str(escape_dir / "exists.txt"))
    with pytest.raises(PathNotAllowed):
        files.read_text(ctx, str(escape_dir / "exists.txt"))
    with pytest.raises(PathNotAllowed):
        files.read_chunk(ctx, str(escape_dir / "exists.txt"), 0)
    with pytest.raises(PathNotAllowed):
        files.search(ctx, str(escape_dir), "outside", "content", False, threading.Event())

    if escape_file is not None:
        with pytest.raises(PathNotAllowed):
            open_checked(str(escape_file), ctx)
        with pytest.raises(PathNotAllowed):
            files.read_text(ctx, str(escape_file))

    # Listing the root shows the escaping link as blocked: "outside" with null metadata.
    listing = files.list_dir(ctx, str(root))
    by_name = {e["name"]: e for e in listing["entries"]}
    assert by_name["escape"]["link"] is True
    assert by_name["escape"]["blocked"] == BLOCKED_OUTSIDE
    assert by_name["escape"]["size"] is None
    assert by_name["escape"]["modifiedAt"] is None

    # Searching the root must not follow the link by name or by content.
    assert files.search(ctx, str(root), "exists.txt", "name", False, threading.Event())["matches"] == []
    assert files.search(ctx, str(root), "outside-secret-marker", "content", False, threading.Event())["matches"] == []

    # A junction staying inside the root is allowed and resolves to its target.
    if kind == "junction":
        inside_link = root / "shortcut"
        _winapi.CreateJunction(str(root / "sub"), str(inside_link))
        with open_checked(str(inside_link / "inside.txt"), ctx) as checked:
            assert checked.final == os.path.realpath(root / "sub" / "inside.txt")
        shortcut = next(e for e in files.list_dir(ctx, str(root))["entries"] if e["name"] == "shortcut")
        assert shortcut["link"] is True and shortcut["blocked"] is None


# --------------------------------------------------------------- hard links


@windows_only
def test_hard_link_to_outside_or_secret_refused(workspace):
    root, outside, ctx = workspace
    # Hard link to a file outside allowed_roots under a harmless name.
    harmless_out = root / "harmless_out.txt"
    os.link(outside / "exists.txt", harmless_out)

    # Hard link to a secret file inside allowed_roots under a harmless name.
    env_file = root / ".env"
    env_file.write_text("API_KEY=super-secret\n", encoding="utf-8")
    harmless_secret = root / "harmless_secret.txt"
    os.link(env_file, harmless_secret)

    # Hard link between two ordinary allowed files inside root.
    allowed_alias = root / "ok_alias.txt"
    os.link(root / "ok.txt", allowed_alias)

    for bad in (harmless_out, harmless_secret):
        for write in (False, True):
            with pytest.raises(Blocked) as exc:
                open_checked(str(bad), ctx, write=write)
            assert exc.value.reason == BLOCKED_HARD_LINK
        with pytest.raises(Blocked) as exc:
            files.stat(ctx, str(bad))
        assert exc.value.reason == BLOCKED_HARD_LINK
        with pytest.raises(Blocked) as exc:
            files.read_text(ctx, str(bad))
        assert exc.value.reason == BLOCKED_HARD_LINK
        with pytest.raises(Blocked) as exc:
            files.read_chunk(ctx, str(bad), 0)
        assert exc.value.reason == BLOCKED_HARD_LINK

    # Content search must not leak bytes through hard links either.
    res_out = files.search(ctx, str(root), "outside-secret-marker", "content", False, threading.Event())
    res_env = files.search(ctx, str(root), "super-secret", "content", False, threading.Event())
    assert res_out["matches"] == []
    assert res_env["matches"] == []

    # Two harmless hard links inside the root remain readable.
    with open_checked(str(allowed_alias), ctx) as checked:
        assert checked.n_links == 2
    assert files.read_text(ctx, str(allowed_alias))["text"] == "merhaba\n"


# ------------------------------------------------------- 8.3 names and case


@windows_only
@pytest.mark.parametrize("mode", ["case", "short_name"])
def test_short_name_and_case_reach_the_same_verdict(workspace, mode):
    from ctypes import wintypes

    root, _, ctx = workspace
    env_file = root / ".env"
    env_file.write_text("SECRET=1\n", encoding="utf-8")
    normal_file = root / "longfilename_ordinary.txt"
    normal_file.write_text("hello\n", encoding="utf-8")

    if mode == "case":
        env_variant = str(root / ".ENV")
        normal_variant = str(root / "LONGFILENAME_ORDINARY.TXT")
    else:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetShortPathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        k32.GetShortPathNameW.restype = wintypes.DWORD

        def short_basename(target: Path) -> str:
            buf = ctypes.create_unicode_buffer(1024)
            n = k32.GetShortPathNameW(str(target), buf, 1024)
            return os.path.basename(buf.value) if n else ""

        short_env = short_basename(env_file)
        short_normal = short_basename(normal_file)
        if "~" not in short_env or "~" not in short_normal:
            pytest.skip("8.3 short names are disabled on this volume")
        env_variant = os.path.join(str(root), short_env)
        normal_variant = os.path.join(str(root), short_normal)

    for op in (
        lambda p: open_checked(p, ctx),
        lambda p: files.stat(ctx, p),
        lambda p: files.read_text(ctx, p),
        lambda p: files.read_chunk(ctx, p, 0),
    ):
        with pytest.raises(Blocked) as exc:
            op(env_variant)
        assert exc.value.reason == BLOCKED_SECRET

    with open_checked(normal_variant, ctx) as checked:
        assert checked.final == os.path.realpath(normal_file)


# ---------------------------------------------------- secret and git matrix


@windows_only
def test_secret_and_git_matrix(workspace):
    root, _, ctx = workspace
    # Secret fixtures: file, SECRET_DIRS folder, root-relative parent folder ("credentials"), .data folder.
    (root / ".env").write_text("ENV_TOKEN=hidden1\n", encoding="utf-8")
    (root / ".ssh").mkdir()
    (root / ".ssh" / "id_rsa").write_text("PRIVATE_KEY_hidden2\n", encoding="utf-8")
    (root / "credentials" / "nested").mkdir(parents=True)
    (root / "credentials" / "nested" / "note.txt").write_text("CRED_hidden3\n", encoding="utf-8")
    (root / ".data").mkdir()
    (root / ".data" / "state.txt").write_text("DATA_hidden4\n", encoding="utf-8")

    # Git fixtures: .git directory + file inside, and .git as a regular file (worktree/submodule).
    (root / ".git" / "hooks").mkdir(parents=True)
    (root / ".git" / "HEAD").write_text("ref: refs/heads/GIT_hidden5\n", encoding="utf-8")
    (root / ".git" / "hooks" / "pre-commit").write_text("#!/bin/sh\n", encoding="utf-8")
    (root / "sub" / ".git").write_text("gitdir: GITFILE_hidden6\n", encoding="utf-8")

    # Allowed control files.
    (root / ".gitignore").write_text("*.log\n", encoding="utf-8")

    # 1. list_dir shows blocked names with null size/modifiedAt; entering blocked dirs raises Blocked.
    root_entries = {e["name"]: e for e in files.list_dir(ctx, str(root))["entries"]}
    for name, expected in (
        (".env", BLOCKED_SECRET),
        (".ssh", BLOCKED_SECRET),
        ("credentials", BLOCKED_SECRET),
        (".data", BLOCKED_SECRET),
        (".git", BLOCKED_GIT),
    ):
        assert root_entries[name]["blocked"] == expected
        assert root_entries[name]["size"] is None
        assert root_entries[name]["modifiedAt"] is None

    assert root_entries[".gitignore"]["blocked"] is None
    assert root_entries[".gitignore"]["size"] is not None
    assert root_entries["ok.txt"]["blocked"] is None

    sub_entries = {e["name"]: e for e in files.list_dir(ctx, str(root / "sub"))["entries"]}
    assert sub_entries[".git"]["blocked"] == BLOCKED_GIT
    assert sub_entries[".git"]["size"] is None and sub_entries[".git"]["modifiedAt"] is None

    for blocked_dir, expected in (
        (root / ".ssh", BLOCKED_SECRET),
        (root / "credentials", BLOCKED_SECRET),
        (root / "credentials" / "nested", BLOCKED_SECRET),
        (root / ".data", BLOCKED_SECRET),
        (root / ".git", BLOCKED_GIT),
    ):
        with pytest.raises(Blocked) as exc:
            files.list_dir(ctx, str(blocked_dir))
        assert exc.value.reason == expected

    # 2. stat, read_text, read_chunk refuse every secret and .git target with -32011 reason.
    cases = [
        (root / ".env", BLOCKED_SECRET),
        (root / ".ssh" / "id_rsa", BLOCKED_SECRET),
        (root / "credentials" / "nested" / "note.txt", BLOCKED_SECRET),
        (root / ".data" / "state.txt", BLOCKED_SECRET),
        (root / ".git", BLOCKED_GIT),
        (root / ".git" / "HEAD", BLOCKED_GIT),
        (root / ".git" / "hooks" / "pre-commit", BLOCKED_GIT),
        (root / "sub" / ".git", BLOCKED_GIT),
    ]
    for target, expected in cases:
        for fn in (
            lambda p: files.stat(ctx, p),
            lambda p: files.read_text(ctx, p),
            lambda p: files.read_chunk(ctx, p, 0),
        ):
            with pytest.raises(Blocked) as exc:
                fn(str(target))
            assert exc.value.reason == expected

    # 3. search skips secrets and .git by both name and content; entering them raises Blocked.
    for query in (".env", "id_rsa", "note.txt", "state.txt", "HEAD", "pre-commit", ".git"):
        res = files.search(ctx, str(root), query, "name", False, threading.Event())
        paths = [m["path"] for m in res["matches"]]
        assert all(".gitignore" in p or ".git" not in Path(p).parts for p in paths)
        assert not any(bad in p for p in paths for bad in (".env", ".ssh", "credentials", ".data", "pre-commit", "HEAD"))
    for secret_text in ("hidden1", "hidden2", "hidden3", "hidden4", "hidden5", "hidden6"):
        assert files.search(ctx, str(root), secret_text, "content", False, threading.Event())["matches"] == []
    with pytest.raises(Blocked) as exc:
        files.search(ctx, str(root / ".git"), "ref", "content", False, threading.Event())
    assert exc.value.reason == BLOCKED_GIT
    with pytest.raises(Blocked) as exc:
        files.search(ctx, str(root / "credentials"), "CRED", "content", False, threading.Event())
    assert exc.value.reason == BLOCKED_SECRET

    # 4. Write policy refuses both existing and non-existent secret / .git targets.
    for target, expected in (
        (root / ".env.new", BLOCKED_SECRET),
        (root / "credentials" / "new.txt", BLOCKED_SECRET),
        (root / ".git" / "new_hook", BLOCKED_GIT),
        (root / ".env", BLOCKED_SECRET),
        (root / ".git" / "HEAD", BLOCKED_GIT),
    ):
        with pytest.raises(Blocked) as exc:
            judge(str(target), ctx.resolved_roots, ctx.protected, write=True)
        assert exc.value.reason == expected
        with pytest.raises(Blocked) as exc:
            open_checked(str(target), ctx, write=True)
        assert exc.value.reason == expected

    # Allowed control files work normally.
    assert files.read_text(ctx, str(root / ".gitignore"))["text"] == "*.log\n"


# ---------------------------------------------------------- protected paths


@windows_only
def test_protected_paths(tmp_path, monkeypatch):
    # Synthetic kumanda tree inside an allowed root.
    kumanda = tmp_path / "kumanda"
    bridge = kumanda / "bridge"
    pkg = bridge / "kumanda_bridge"
    data_dir = bridge / ".data"
    pkg.mkdir(parents=True)
    data_dir.mkdir(parents=True)

    source_file = pkg / "sample.py"
    source_file.write_text("x = 1\n", encoding="utf-8")
    cfg_file = bridge / "bridge_settings.toml"
    cfg_file.write_text("allowed_roots = []\n", encoding="utf-8")
    switches_file = data_dir / "switches.json"
    switches_file.write_text('{"files_write": false}\n', encoding="utf-8")

    monkeypatch.setattr(config_module, "BRIDGE_DIR", bridge)
    monkeypatch.setattr(config_module, "DEFAULT_CONFIG_PATH", cfg_file)
    cfg = Config(allowed_roots=(os.path.realpath(kumanda),), data_dir=data_dir, source_path=cfg_file)
    ctx = FileContext.from_config(cfg)

    # config, data_dir and switches.json are unreadable and unwritable (reason: bridge_files).
    for target in (cfg_file, data_dir, switches_file):
        for write in (False, True):
            with pytest.raises(Blocked) as exc:
                open_checked(str(target), ctx, write=write)
            assert exc.value.reason == BLOCKED_BRIDGE
        with pytest.raises(Blocked) as exc:
            files.stat(ctx, str(target))
        assert exc.value.reason == BLOCKED_BRIDGE

    with pytest.raises(Blocked) as exc:
        files.read_text(ctx, str(switches_file))
    assert exc.value.reason == BLOCKED_BRIDGE
    with pytest.raises(Blocked) as exc:
        files.list_dir(ctx, str(data_dir))
    assert exc.value.reason == BLOCKED_BRIDGE

    bridge_entries = {e["name"]: e for e in files.list_dir(ctx, str(bridge))["entries"]}
    assert bridge_entries["bridge_settings.toml"]["blocked"] == BLOCKED_BRIDGE
    assert bridge_entries["bridge_settings.toml"]["size"] is None
    assert bridge_entries[".data"]["blocked"] == BLOCKED_BRIDGE
    assert bridge_entries[".data"]["size"] is None

    # Bridge code is readable, but never writable; search skips protected no_access files.
    assert files.read_text(ctx, str(source_file))["text"] == "x = 1\n"
    with pytest.raises(Blocked) as exc:
        open_checked(str(source_file), ctx, write=True)
    assert exc.value.reason == BLOCKED_BRIDGE
    assert files.search(ctx, str(kumanda), "files_write", "content", False, threading.Event())["matches"] == []
    assert files.search(ctx, str(kumanda), "switches.json", "name", False, threading.Event())["matches"] == []

    # sys.prefix, sys.base_prefix and frozen app folder are also protected from writes.
    frozen_dir = tmp_path / "frozen_app"
    frozen_dir.mkdir()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(frozen_dir / "kumanda.exe"))
    prot = protected_paths(cfg)
    for unwritable in (
        os.path.join(os.path.realpath(sys.prefix), "site.py"),
        os.path.join(os.path.realpath(sys.base_prefix), "site.py"),
        os.path.join(os.path.realpath(frozen_dir), "app.dll"),
    ):
        with pytest.raises(Blocked) as exc:
            judge(unwritable, [os.path.dirname(unwritable)], prot, write=True)
        assert exc.value.reason == BLOCKED_BRIDGE


# ----------------------------------------------------------- temp & outside


@windows_only
def test_temp_root_refused(fake_temp_dir, tmp_path, monkeypatch):
    # A root inside the active temp directory is refused on every operation.
    temp_proj = fake_temp_dir / "proj"
    temp_proj.mkdir()
    temp_file = temp_proj / "a.txt"
    temp_file.write_text("hi\n", encoding="utf-8")
    ctx_temp = FileContext(roots=(os.path.realpath(temp_proj),), protected=Protected())

    for op in (
        lambda: open_checked(str(temp_file), ctx_temp),
        lambda: files.list_dir(ctx_temp, str(temp_proj)),
        lambda: files.stat(ctx_temp, str(temp_file)),
        lambda: files.read_text(ctx_temp, str(temp_file)),
        lambda: files.read_chunk(ctx_temp, str(temp_file), 0),
        lambda: files.search(ctx_temp, str(temp_proj), "hi", "content", False, threading.Event()),
    ):
        with pytest.raises(Blocked) as exc:
            op()
        assert exc.value.reason == BLOCKED_TEMP

    # A temp folder nested inside an allowed root is marked blocked: "temp" in list_dir and skipped by search.
    root = tmp_path / "normal_root"
    nested_temp = root / "tmp_sub"
    nested_temp.mkdir(parents=True)
    (nested_temp / "t.txt").write_text("temp-marker\n", encoding="utf-8")
    real_root = os.path.realpath(root)
    real_nested = os.path.realpath(nested_temp)
    monkeypatch.setattr(config_module, "temp_check", lambda p: config_module.is_path_allowed(p, [real_nested]))
    ctx = FileContext(roots=(real_root,), protected=Protected())

    entry = next(e for e in files.list_dir(ctx, real_root)["entries"] if e["name"] == "tmp_sub")
    assert entry["blocked"] == BLOCKED_TEMP and entry["size"] is None and entry["modifiedAt"] is None
    assert files.search(ctx, real_root, "temp-marker", "content", False, threading.Event())["matches"] == []

    # With the real config.is_temp_path restored, an AppData\Local\Temp path is refused.
    monkeypatch.setattr(config_module, "temp_check", config_module.is_temp_path)
    temp_root = r"C:\Users\example\AppData\Local\Temp\proj"
    with pytest.raises(Blocked) as exc:
        judge(temp_root + r"\x.txt", [temp_root], Protected(), write=False)
    assert exc.value.reason == BLOCKED_TEMP


@windows_only
def test_outside_missing_and_existing_look_the_same(workspace, monkeypatch):
    import _winapi

    root, outside, ctx = workspace
    existing = str(outside / "exists.txt")
    missing = str(outside / "does_not_exist.txt")

    # Lexical check refuses outside paths before touching CreateFileW.
    calls: list[object] = []
    real_create = winfs._k32.CreateFileW

    def spy_create(*args):
        calls.append(args)
        return real_create(*args)

    monkeypatch.setattr(winfs._k32, "CreateFileW", spy_create)

    for fn in (
        lambda p: open_checked(p, ctx),
        lambda p: files.list_dir(ctx, p),
        lambda p: files.stat(ctx, p),
        lambda p: files.read_text(ctx, p),
        lambda p: files.read_chunk(ctx, p, 0),
        lambda p: files.search(ctx, p, "a", "name", False, threading.Event()),
    ):
        with pytest.raises(PathNotAllowed) as exc_exists:
            fn(existing)
        with pytest.raises(PathNotAllowed) as exc_missing:
            fn(missing)
        assert str(exc_exists.value) == str(exc_missing.value)
    assert calls == []

    # Through a junction pointing outside, existing and missing targets also both raise PathNotAllowed.
    monkeypatch.setattr(winfs._k32, "CreateFileW", real_create)
    escape = root / "escape"
    _winapi.CreateJunction(str(outside), str(escape))
    with pytest.raises(PathNotAllowed) as exc_exists:
        open_checked(str(escape / "exists.txt"), ctx)
    with pytest.raises(PathNotAllowed) as exc_missing:
        open_checked(str(escape / "does_not_exist.txt"), ctx)
    assert type(exc_exists.value) is type(exc_missing.value)


# ----------------------------------------------------------- spy open_checked


@windows_only
def test_every_files_method_uses_open_checked(workspace, monkeypatch):
    root, _, ctx = workspace
    seen: list[str] = []
    real_open_checked = filepolicy.open_checked

    def spy(path, ctx_arg, **kwargs):
        seen.append(str(path))
        return real_open_checked(path, ctx_arg, **kwargs)

    monkeypatch.setattr(filepolicy, "open_checked", spy)

    ok_file = str(root / "ok.txt")
    for label, call in (
        ("list_dir", lambda: files.list_dir(ctx, str(root))),
        ("stat", lambda: files.stat(ctx, ok_file)),
        ("read_text", lambda: files.read_text(ctx, ok_file)),
        ("read_chunk", lambda: files.read_chunk(ctx, ok_file, 0)),
        ("search_name", lambda: files.search(ctx, str(root), "ok", "name", False, threading.Event())),
        ("search_content", lambda: files.search(ctx, str(root), "merhaba", "content", False, threading.Event())),
    ):
        seen.clear()
        call()
        assert seen, f"{label} did not call open_checked"
    # Content search opens both the root directory and the searched files through open_checked.
    assert any(os.path.normcase(p) == os.path.normcase(ok_file) for p in seen)
