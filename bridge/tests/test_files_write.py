"""Tests for write-side file operations and staged uploads on real NTFS (TASARIM.md §10)."""

from __future__ import annotations

import base64
import ctypes
import hashlib
import logging
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from kumanda_bridge import config as config_module
from kumanda_bridge import filepolicy, files, textcodec, winfs
from kumanda_bridge.config import Config, PathNotAllowed
from kumanda_bridge.filepolicy import (
    BLOCKED_BRIDGE,
    BLOCKED_GIT,
    BLOCKED_HARD_LINK,
    BLOCKED_SECRET,
    BLOCKED_TEMP,
    Blocked,
    FileContext,
    Protected,
)
from kumanda_bridge.files import (
    ERR_FILE_CHANGED,
    ERR_FILE_FAILED,
    ERR_FILE_NOT_FOUND,
    ERR_TOO_LARGE,
    FileChanged,
    FileNotFound,
    FileOperationFailed,
    FileTooLarge,
)

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows NTFS write operation tests")
recycle_bin_opt_in = pytest.mark.skipif(
    os.environ.get("KUMANDA_RECYCLE_TEST") != "1",
    reason="set KUMANDA_RECYCLE_TEST=1 to run the real Recycle Bin test",
)


# ------------------------------------------------------------------ helpers


@pytest.fixture
def project(tmp_path):
    """Real NTFS project directory; conftest.py replaces config.temp_check for tmp_path."""
    root = tmp_path / "proj"
    (root / "sub").mkdir(parents=True)
    real_root = Path(os.path.realpath(root))
    ctx = FileContext(roots=(str(real_root),), protected=Protected())
    return real_root, ctx


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _temp_artifacts(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.name.startswith(".kumanda-"))


def _set_readonly(path: Path, readonly: bool) -> None:
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
    k32.GetFileAttributesW.restype = wintypes.DWORD
    k32.SetFileAttributesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    k32.SetFileAttributesW.restype = wintypes.BOOL
    attrs = int(k32.GetFileAttributesW(str(path)))
    assert attrs != 0xFFFFFFFF
    new_attrs = (attrs | winfs.FILE_ATTRIBUTE_READONLY) if readonly else (attrs & ~winfs.FILE_ATTRIBUTE_READONLY)
    assert k32.SetFileAttributesW(str(path), new_attrs)


def _is_readonly(path: Path) -> bool:
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
    k32.GetFileAttributesW.restype = wintypes.DWORD
    attrs = int(k32.GetFileAttributesW(str(path)))
    assert attrs != 0xFFFFFFFF
    return bool(attrs & winfs.FILE_ATTRIBUTE_READONLY)


def _try_rename_in_child_process(src: Path, dst: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", "import os, sys; os.rename(sys.argv[1], sys.argv[2])", str(src), str(dst)],
        capture_output=True,
        text=True,
        timeout=15,
    )


# -------------------------------------------- write conflict & race safety


@windows_only
def test_write_conflict_returns_current_version_and_keeps_pc_content(project):
    root, ctx = project
    target = root / "doc.txt"
    target.write_bytes(b"pc v1\n")

    read_res = files.read_text(ctx, str(target))
    stat_res = files.stat(ctx, str(target))

    # Simulate an edit on the PC after the phone loaded the file.
    pc_v2 = b"pc v2 updated\n"
    target.write_bytes(pc_v2)

    # Conflict with h: version returns the current h: version and keeps PC content.
    with pytest.raises(FileChanged) as exc_h:
        files.write_text(ctx, str(target), "phone stale\n", "utf-8", "lf", read_res["version"])
    assert exc_h.value.code == ERR_FILE_CHANGED
    assert exc_h.value.reason == "changed"
    assert exc_h.value.version == files.hash_version(pc_v2)
    assert exc_h.value.size == len(pc_v2)
    assert exc_h.value.data is not None and exc_h.value.data["modifiedAt"].endswith("Z")
    assert target.read_bytes() == pc_v2
    assert _temp_artifacts(root) == []

    # Conflict with s: version returns the current s: version and keeps PC content.
    with pytest.raises(FileChanged) as exc_s:
        files.write_bytes(ctx, str(target), b"phone stale bytes", stat_res["version"])
    assert exc_s.value.code == ERR_FILE_CHANGED
    assert exc_s.value.reason == "changed"
    assert exc_s.value.version is not None and exc_s.value.version.startswith(f"s:{len(pc_v2)}:")
    assert exc_s.value.size == len(pc_v2)
    assert target.read_bytes() == pc_v2
    assert _temp_artifacts(root) == []

    # Resending with the error's h: version succeeds ("Benimkini yaz").
    updated = files.write_text(ctx, str(target), "phone edit\n", "utf-8", "lf", exc_h.value.version)
    assert updated == {
        "path": str(target),
        "size": len(b"phone edit\n"),
        "version": files.hash_version(b"phone edit\n"),
    }
    assert target.read_bytes() == b"phone edit\n"

    # Matching s: version also succeeds.
    s_now = files.stat(ctx, str(target))["version"]
    updated2 = files.write_bytes(ctx, str(target), b"written via stat version", s_now)
    assert updated2["size"] == len(b"written via stat version")
    assert updated2["version"] == files.hash_version(b"written via stat version")
    assert target.read_bytes() == b"written via stat version"

    # Updating a file that was deleted on the PC returns -32010 "gone".
    target.unlink()
    with pytest.raises(FileChanged) as exc_gone:
        files.write_bytes(ctx, str(target), b"after delete", updated2["version"])
    assert exc_gone.value.code == ERR_FILE_CHANGED
    assert exc_gone.value.reason == "gone"
    assert _temp_artifacts(root) == []


@windows_only
def test_swap_between_compare_and_replace_loses_nothing(project, monkeypatch, caplog):
    root, ctx = project
    target = root / "target.txt"
    target.write_bytes(b"original v1")
    v1 = files.hash_version(b"original v1")

    # Part 1: target is swapped between version compare and ReplaceFileW -> restored, returns -32010.
    real_replace = winfs.replace_file
    moved1 = root / "moved_original_1.txt"
    calls = 0

    def swap_before_replace(tgt: str, new: str, backup: str | None) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            # Allowed because the held handle shares DELETE; held now follows moved1.
            os.rename(tgt, str(moved1))
            Path(tgt).write_bytes(b"other pc content")
        real_replace(tgt, new, backup)

    monkeypatch.setattr(winfs, "replace_file", swap_before_replace)
    with pytest.raises(FileChanged) as exc:
        files.write_bytes(ctx, str(target), b"phone stale write", v1)
    assert exc.value.code == ERR_FILE_CHANGED
    assert exc.value.reason == "changed"
    assert exc.value.version == files.hash_version(b"other pc content")
    assert target.read_bytes() == b"other pc content"
    assert moved1.read_bytes() == b"original v1"
    assert calls == 2
    assert _temp_artifacts(root) == []

    # Part 2: restore itself fails -> .bak is kept intact, its path is logged (never content), returns io.
    target.write_bytes(b"original v2")
    v2 = files.hash_version(b"original v2")
    moved2 = root / "moved_original_2.txt"
    calls = 0

    def swap_and_fail_restore(tgt: str, new: str, backup: str | None) -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            os.rename(tgt, str(moved2))
            Path(tgt).write_bytes(b"precious-other-content-marker")
            real_replace(tgt, new, backup)
            return
        raise OSError("simulated restore failure")

    monkeypatch.setattr(winfs, "replace_file", swap_and_fail_restore)
    with caplog.at_level(logging.ERROR, logger="kumanda_bridge.files"):
        with pytest.raises(FileOperationFailed) as exc_io:
            files.write_bytes(ctx, str(target), b"phone write 2", v2)
    assert exc_io.value.code == ERR_FILE_FAILED
    assert exc_io.value.reason == "io"

    baks = [p for p in root.iterdir() if p.name.startswith(".kumanda-") and p.name.endswith(".bak")]
    tmps = [p for p in root.iterdir() if p.name.startswith(".kumanda-") and p.name.endswith(".tmp")]
    assert tmps == []
    assert len(baks) == 1
    assert baks[0].read_bytes() == b"precious-other-content-marker"
    assert str(baks[0]) in caplog.text
    assert "precious-other-content-marker" not in caplog.text


@windows_only
def test_pinned_parent_cannot_be_swapped_for_junction(project, monkeypatch):
    root, ctx = project
    parent = root / "sub"
    target = parent / "file.txt"
    target.write_bytes(b"initial")
    v1 = files.hash_version(b"initial")

    # Hook ReplaceFileW (existing file write): another process cannot rename parent or ancestor.
    real_replace = winfs.replace_file
    rename_results: list[subprocess.CompletedProcess[str]] = []

    def check_pin_during_replace(tgt: str, new: str, backup: str | None) -> None:
        rename_results.append(_try_rename_in_child_process(parent, root / "sub_swapped"))
        rename_results.append(_try_rename_in_child_process(root, root.parent / "proj_swapped"))
        real_replace(tgt, new, backup)

    monkeypatch.setattr(winfs, "replace_file", check_pin_during_replace)
    files.write_bytes(ctx, str(target), b"updated", v1)
    assert target.read_bytes() == b"updated"
    assert len(rename_results) == 2
    for res in rename_results:
        assert res.returncode != 0
        assert "PermissionError" in res.stderr

    # Hook MoveFileExW (new file create): another process also cannot rename pinned parent.
    real_move = winfs.move_new
    create_rename: list[subprocess.CompletedProcess[str]] = []

    def check_pin_during_create(src: str, dst: str) -> None:
        create_rename.append(_try_rename_in_child_process(parent, root / "sub_swapped_2"))
        real_move(src, dst)

    monkeypatch.setattr(winfs, "move_new", check_pin_during_create)
    created = parent / "brand_new.txt"
    files.write_bytes(ctx, str(created), b"hello", None)
    assert created.read_bytes() == b"hello"
    assert len(create_rename) == 1 and create_rename[0].returncode != 0

    # Once write_bytes returns, the pin handle is closed and renaming succeeds again.
    renamed = root / "sub_renamed_after"
    os.rename(parent, renamed)
    assert renamed.is_dir()


@windows_only
def test_writer_open_is_in_use(project):
    root, ctx = project
    target = root / "busy.txt"
    target.write_bytes(b"keep me")
    v1 = files.hash_version(b"keep me")

    # An active writer (even with full sharing) is rejected at step 2 with in_use.
    with winfs.open_handle(str(target), winfs.GENERIC_WRITE, winfs.FILE_SHARE_ALL):
        with pytest.raises(FileOperationFailed) as exc:
            files.write_bytes(ctx, str(target), b"overwrite", v1)
        assert exc.value.code == ERR_FILE_FAILED
        assert exc.value.reason == "in_use"
    assert target.read_bytes() == b"keep me"
    assert _temp_artifacts(root) == []

    # A reader without FILE_SHARE_DELETE fails at ReplaceFileW (error 32) and leaves target intact.
    with winfs.open_handle(str(target), winfs.GENERIC_READ, winfs.FILE_SHARE_READ | winfs.FILE_SHARE_WRITE):
        with pytest.raises(FileOperationFailed) as exc2:
            files.write_bytes(ctx, str(target), b"overwrite 2", v1)
        assert exc2.value.code == ERR_FILE_FAILED
        assert exc2.value.reason == "in_use"
    assert target.read_bytes() == b"keep me"
    assert _temp_artifacts(root) == []


@windows_only
def test_create_never_overwrites(project, monkeypatch):
    root, ctx = project
    existing = root / "existing.txt"
    existing.write_bytes(b"stay")

    with pytest.raises(FileChanged) as exc:
        files.write_bytes(ctx, str(existing), b"nope", base_version=None)
    assert exc.value.code == ERR_FILE_CHANGED
    assert exc.value.reason == "exists"
    assert existing.read_bytes() == b"stay"
    assert _temp_artifacts(root) == []

    with pytest.raises(FileChanged) as exc_txt:
        files.write_text(ctx, str(existing), "nope", "utf-8", "lf", None)
    assert exc_txt.value.reason == "exists"
    assert existing.read_bytes() == b"stay"

    # Concurrent creation race right before MoveFileExW (ERROR_ALREADY_EXISTS = 183).
    raced = root / "raced.txt"
    real_move = winfs.move_new

    def race_create(src: str, dst: str) -> None:
        Path(dst).write_bytes(b"winner")
        real_move(src, dst)

    monkeypatch.setattr(winfs, "move_new", race_create)
    with pytest.raises(FileChanged) as exc_race:
        files.write_bytes(ctx, str(raced), b"loser", base_version=None)
    assert exc_race.value.code == ERR_FILE_CHANGED
    assert exc_race.value.reason == "exists"
    assert raced.read_bytes() == b"winner"
    assert _temp_artifacts(root) == []


@windows_only
def test_failed_write_leaves_no_temp_files(project, monkeypatch):
    root, ctx = project
    target = root / "file.txt"
    target.write_bytes(b"initial content")
    v1 = files.hash_version(b"initial content")

    # 1. Version conflict.
    with pytest.raises(FileChanged):
        files.write_bytes(ctx, str(target), b"new", "h:" + "0" * 64)
    assert _temp_artifacts(root) == []

    # 2. Read-only target -> read_only (-32014), attribute is NOT cleared.
    _set_readonly(target, True)
    try:
        with pytest.raises(FileOperationFailed) as exc_ro:
            files.write_bytes(ctx, str(target), b"blocked", v1)
        assert exc_ro.value.code == ERR_FILE_FAILED
        assert exc_ro.value.reason == "read_only"
        assert _is_readonly(target) is True
        assert target.read_bytes() == b"initial content"
        assert _temp_artifacts(root) == []
    finally:
        _set_readonly(target, False)

    # 3. Disk full while writing the temp file -> disk_full, temp removed.
    real_handle_write = winfs.Handle.write
    monkeypatch.setattr(
        winfs.Handle,
        "write",
        lambda self, data: (_ for _ in ()).throw(ctypes.WinError(winfs.ERROR_DISK_FULL)),
    )
    with pytest.raises(FileOperationFailed) as exc_full:
        files.write_bytes(ctx, str(target), b"full", v1)
    assert exc_full.value.reason == "disk_full"
    assert target.read_bytes() == b"initial content"
    assert _temp_artifacts(root) == []
    monkeypatch.setattr(winfs.Handle, "write", real_handle_write)

    # 4. ReplaceFileW errors 1176 and 1177 -> restore original from backup, remove temp.
    real_replace = winfs.replace_file
    for code in (winfs.ERROR_UNABLE_TO_MOVE_REPLACEMENT, winfs.ERROR_UNABLE_TO_MOVE_REPLACEMENT_2):
        def partial_replace(tgt: str, new: str, backup: str | None, *, _code: int = code) -> None:
            assert backup is not None
            os.rename(tgt, backup)
            raise ctypes.WinError(_code)

        monkeypatch.setattr(winfs, "replace_file", partial_replace)
        with pytest.raises(FileOperationFailed) as exc_partial:
            files.write_bytes(ctx, str(target), b"should fail", v1)
        assert exc_partial.value.reason == "io"
        assert target.read_bytes() == b"initial content"
        assert _temp_artifacts(root) == []
    monkeypatch.setattr(winfs, "replace_file", real_replace)

    # 5. Encoding failure and max_edit_bytes overflow in write_text.
    with pytest.raises(FileOperationFailed) as exc_enc:
        files.write_text(ctx, str(target), "merhaba 🚀", "cp1254", "lf", v1)
    assert exc_enc.value.reason == "encoding"
    assert _temp_artifacts(root) == []

    small_ctx = FileContext(roots=(str(root),), protected=Protected(), max_edit_bytes=4)
    with pytest.raises(FileTooLarge) as exc_big:
        files.write_text(small_ctx, str(target), "12345", "utf-8", "lf", v1)
    assert exc_big.value.code == ERR_TOO_LARGE
    assert exc_big.value.data == {"size": 5, "max": 4}
    assert _temp_artifacts(root) == []


@windows_only
def test_replace_preserves_creation_time(project):
    from ctypes import wintypes

    root, ctx = project
    target = root / "meta.txt"
    target.write_bytes(b"v1")

    # Set creation time 1 hour earlier so preservation is verified deterministically without sleeping.
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.SetFileTime.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
    ]
    k32.SetFileTime.restype = wintypes.BOOL

    def creation_ticks(p: Path) -> int:
        info = winfs._BY_HANDLE_FILE_INFORMATION()
        with winfs.open_handle(str(p), winfs.FILE_READ_ATTRIBUTES, winfs.FILE_SHARE_ALL) as h:
            assert winfs._k32.GetFileInformationByHandle(h.raw, ctypes.byref(info))
        return (info.ftCreationTime.dwHighDateTime << 32) | info.ftCreationTime.dwLowDateTime

    shifted = creation_ticks(target) - 3600 * 10_000_000
    ft = wintypes.FILETIME(dwLowDateTime=shifted & 0xFFFFFFFF, dwHighDateTime=shifted >> 32)
    with winfs.open_handle(str(target), 0x00000100, winfs.FILE_SHARE_ALL) as h:  # FILE_WRITE_ATTRIBUTES
        assert k32.SetFileTime(h.raw, ctypes.byref(ft), None, None)
    assert creation_ticks(target) == shifted

    v1 = files.hash_version(b"v1")
    files.write_bytes(ctx, str(target), b"v2 replaced", v1)
    assert target.read_bytes() == b"v2 replaced"
    assert creation_ticks(target) == shifted


# ---------------------------------------------- write_text & create_folder


@windows_only
def test_write_text_encodings_eol_and_limits(project, monkeypatch):
    monkeypatch.setattr(textcodec, "default_ansi_encoding", lambda: "cp1254")
    root, ctx = project

    # New empty file via write_text(text="", base_version=None).
    empty = root / "empty.txt"
    res_empty = files.write_text(ctx, str(empty), "", "utf-8", "lf", None)
    assert res_empty == {"path": str(empty), "size": 0, "version": files.hash_version(b"")}
    assert empty.read_bytes() == b""

    # Exact round-trip across encodings and line endings without adding a trailing newline.
    for idx, (enc, eol, text) in enumerate(
        [
            ("utf-8", "lf", "satır 1\nsatır 2 🚀"),
            ("utf-8-sig", "crlf", "merhaba\ndünya\n"),
            ("utf-16-le", "lf", "şğıöçü\nikinci"),
            ("utf-16-be", "crlf", "üç\ndört"),
            ("cp1254", "crlf", "Türkçe karakter: ğşüöçıİ\nikinci satır"),
        ]
    ):
        p = root / f"enc_{idx}.txt"
        written = files.write_text(ctx, str(p), text, enc, eol, None)
        read_back = files.read_text(ctx, str(p))
        assert read_back["text"] == text
        assert read_back["encoding"] == enc
        assert read_back["eol"] == eol
        assert read_back["editable"] is True
        assert read_back["version"] == written["version"]
        assert read_back["size"] == written["size"]

    # Size limit is checked on the encoded bytes (UTF-16-LE expands 5 ASCII chars to 12 bytes with BOM).
    tiny_ctx = FileContext(roots=(str(root),), protected=Protected(), max_edit_bytes=10)
    with pytest.raises(FileTooLarge) as exc_utf16:
        files.write_text(tiny_ctx, str(root / "wide.txt"), "abcde", "utf-16-le", "lf", None)
    assert exc_utf16.value.data == {"size": 12, "max": 10}
    assert not (root / "wide.txt").exists()

    # Invalid encoding or unencodable character -> FileOperationFailed("encoding").
    for enc, sample in (("cp1254", "emoji 🚀"), ("unknown-enc", "hello")):
        with pytest.raises(FileOperationFailed) as exc_enc:
            files.write_text(ctx, str(root / "bad_enc.txt"), sample, enc, "lf", None)
        assert exc_enc.value.reason == "encoding"

    # Non-LF text or unsupported eol -> ValueError (-32602).
    with pytest.raises(ValueError):
        files.write_text(ctx, str(root / "cr.txt"), "a\r\nb", "utf-8", "crlf", None)
    with pytest.raises(ValueError):
        files.write_text(ctx, str(root / "mixed.txt"), "a\nb", "utf-8", "mixed", None)


@windows_only
def test_create_folder_and_errors(project):
    import _winapi

    root, ctx = project

    # One-level creation succeeds.
    created = root / "new_folder"
    assert files.create_folder(ctx, str(created)) == {"path": str(created)}
    assert created.is_dir()

    # Existing folder or file -> FileChanged("exists").
    with pytest.raises(FileChanged) as exc_dir:
        files.create_folder(ctx, str(created))
    assert exc_dir.value.reason == "exists"

    file_target = root / "plain.txt"
    file_target.write_text("x", encoding="utf-8")
    with pytest.raises(FileChanged) as exc_file:
        files.create_folder(ctx, str(file_target))
    assert exc_file.value.reason == "exists"

    # Multi-level creation (missing parent) -> FileNotFound (-32009).
    with pytest.raises(FileNotFound) as exc_missing:
        files.create_folder(ctx, str(root / "no_parent" / "child"))
    assert exc_missing.value.code == ERR_FILE_NOT_FOUND

    # Parent is a file -> FileOperationFailed("io").
    with pytest.raises(FileOperationFailed) as exc_notdir:
        files.create_folder(ctx, str(file_target / "child"))
    assert exc_notdir.value.reason == "io"

    # In-root junction resolves to canonical target.
    shortcut = root / "shortcut"
    _winapi.CreateJunction(str(root / "sub"), str(shortcut))
    res = files.create_folder(ctx, str(shortcut / "nested"))
    assert res == {"path": str(root / "sub" / "nested")}
    assert (root / "sub" / "nested").is_dir()


# ------------------------------------------------------------------ delete


@windows_only
@recycle_bin_opt_in
def test_delete_goes_to_recycle_bin(project):
    root, ctx = project
    victim = root / "kumanda_recycle_test_file.txt"
    victim.write_bytes(b"send me to recycle bin\n")

    drive_root = f"{str(victim)[0]}:\\"
    _, before_items = winfs.recycle_bin_stats(drive_root)

    st = files.stat(ctx, str(victim))
    res = files.delete(ctx, str(victim), version=st["version"], items=None)
    assert res == {"recycled": True}
    assert not victim.exists()

    _, after_items = winfs.recycle_bin_stats(drive_root)
    assert after_items >= before_items + 1

    # Folder delete also reaches the real Recycle Bin with a pinned parent.
    victim_dir = root / "kumanda_recycle_test_dir"
    victim_dir.mkdir()
    (victim_dir / "inside.txt").write_bytes(b"folder item")
    dir_stat = files.stat(ctx, str(victim_dir))
    assert dir_stat["items"] == 1
    res_dir = files.delete(ctx, str(victim_dir), version=None, items=dir_stat["items"])
    assert res_dir == {"recycled": True}
    assert not victim_dir.exists()

    _, after_dir_items = winfs.recycle_bin_stats(drive_root)
    assert after_dir_items >= after_items + 1


@windows_only
def test_delete_refused_without_recycle_bin(project, monkeypatch):
    import winreg

    root, ctx = project

    def forbid_shfileop(*_args, **_kwargs):
        raise AssertionError("SHFileOperationW must never run when Recycle Bin checks fail")

    monkeypatch.setattr(winfs._shell32, "SHFileOperationW", forbid_shfileop)

    target = root / "keep.txt"
    target.write_bytes(b"must stay")
    ver = files.stat(ctx, str(target))["version"]

    # 1. Removable (2) and network (4) drives are refused.
    real_drive_type = winfs._k32.GetDriveTypeW
    for drive_type in (2, 4):
        monkeypatch.setattr(winfs._k32, "GetDriveTypeW", lambda _root, _dt=drive_type: _dt)
        with pytest.raises(FileOperationFailed) as exc:
            files.delete(ctx, str(target), version=ver, items=None)
        assert exc.value.code == ERR_FILE_FAILED
        assert exc.value.reason == "no_recycle_bin"
        assert target.exists()
    monkeypatch.setattr(winfs._k32, "GetDriveTypeW", real_drive_type)

    # 2. Missing BitBucket registry key -> no_recycle_bin.
    monkeypatch.setattr(winfs.winreg, "OpenKey", lambda _h, _k: (_ for _ in ()).throw(FileNotFoundError()))
    with pytest.raises(FileOperationFailed) as exc_missing:
        files.delete(ctx, str(target), version=ver, items=None)
    assert exc_missing.value.reason == "no_recycle_bin"
    assert target.exists()

    class _DummyKey:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

    monkeypatch.setattr(winfs.winreg, "OpenKey", lambda _h, _k: _DummyKey())

    # 3. NukeOnDelete = 1 -> no_recycle_bin.
    def query_nuke(_key, name):
        if name == "NoRecycleFiles":
            raise FileNotFoundError()
        if name == "NukeOnDelete":
            return (1, winreg.REG_DWORD)
        return (100, winreg.REG_DWORD)

    monkeypatch.setattr(winfs.winreg, "QueryValueEx", query_nuke)
    with pytest.raises(FileOperationFailed) as exc_nuke:
        files.delete(ctx, str(target), version=ver, items=None)
    assert exc_nuke.value.reason == "no_recycle_bin"
    assert target.exists()

    # 4. Explorer policy NoRecycleFiles = 1 -> no_recycle_bin.
    monkeypatch.setattr(winfs.winreg, "QueryValueEx", lambda _k, name: (1, winreg.REG_DWORD))
    with pytest.raises(FileOperationFailed) as exc_pol:
        files.delete(ctx, str(target), version=ver, items=None)
    assert exc_pol.value.reason == "no_recycle_bin"
    assert target.exists()

    # 5. File or folder exceeding MaxCapacity (1 MB) -> no_recycle_bin.
    def query_1mb(_key, name):
        if name == "NoRecycleFiles":
            raise FileNotFoundError()
        if name == "NukeOnDelete":
            return (0, winreg.REG_DWORD)
        return (1, winreg.REG_DWORD)

    monkeypatch.setattr(winfs.winreg, "QueryValueEx", query_1mb)
    big_file = root / "over_cap.bin"
    big_file.write_bytes(b"x" * (1024 * 1024 + 1))
    big_ver = files.stat(ctx, str(big_file))["version"]
    with pytest.raises(FileOperationFailed) as exc_big:
        files.delete(ctx, str(big_file), version=big_ver, items=None)
    assert exc_big.value.reason == "no_recycle_bin"
    assert big_file.exists()

    big_dir = root / "over_cap_dir"
    big_dir.mkdir()
    (big_dir / "a.bin").write_bytes(b"a" * (600 * 1024))
    (big_dir / "b.bin").write_bytes(b"b" * (600 * 1024))
    with pytest.raises(FileOperationFailed) as exc_big_dir:
        files.delete(ctx, str(big_dir), version=None, items=2)
    assert exc_big_dir.value.reason == "no_recycle_bin"
    assert big_dir.exists()

    assert target.read_bytes() == b"must stay"


@windows_only
def test_delete_folder_with_secret_git_or_link_refused(project, tmp_path, monkeypatch):
    import _winapi

    root, ctx = project
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("outside", encoding="utf-8")

    recycled: list[tuple[str, int]] = []
    real_recycle = winfs.recycle
    monkeypatch.setattr(winfs, "recycle", lambda p, sz: recycled.append((p, sz)))

    # 1. Folder containing a secret file (.env) or secret folder (credentials).
    dir_env = root / "has_env"
    (dir_env / "nested").mkdir(parents=True)
    (dir_env / "nested" / ".env").write_text("KEY=1\n", encoding="utf-8")
    with pytest.raises(Blocked) as exc_env:
        files.delete(ctx, str(dir_env), version=None, items=2)
    assert exc_env.value.reason == BLOCKED_SECRET

    dir_cred = root / "has_cred"
    (dir_cred / "credentials").mkdir(parents=True)
    (dir_cred / "credentials" / "note.txt").write_text("c", encoding="utf-8")
    with pytest.raises(Blocked) as exc_cred:
        files.delete(ctx, str(dir_cred), version=None, items=2)
    assert exc_cred.value.reason == BLOCKED_SECRET

    # 2. Folder containing .git directory or .git file.
    dir_git = root / "git_repo"
    (dir_git / ".git").mkdir(parents=True)
    (dir_git / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    with pytest.raises(Blocked) as exc_git:
        files.delete(ctx, str(dir_git), version=None, items=2)
    assert exc_git.value.reason == BLOCKED_GIT

    dir_gitfile = root / "git_worktree"
    dir_gitfile.mkdir()
    (dir_gitfile / ".git").write_text("gitdir: ../x\n", encoding="utf-8")
    with pytest.raises(Blocked) as exc_gitf:
        files.delete(ctx, str(dir_gitfile), version=None, items=1)
    assert exc_gitf.value.reason == BLOCKED_GIT

    # 3. Folder containing a junction (inside-root and outside-root) or symlink.
    dir_junc_in = root / "has_junc_in"
    dir_junc_in.mkdir()
    _winapi.CreateJunction(str(root / "sub"), str(dir_junc_in / "j"))
    with pytest.raises(FileOperationFailed) as exc_ji:
        files.delete(ctx, str(dir_junc_in), version=None, items=1)
    assert exc_ji.value.reason == "io"

    dir_junc_out = root / "has_junc_out"
    dir_junc_out.mkdir()
    _winapi.CreateJunction(str(outside), str(dir_junc_out / "j_out"))
    with pytest.raises(FileOperationFailed) as exc_jo:
        files.delete(ctx, str(dir_junc_out), version=None, items=1)
    assert exc_jo.value.reason == "io"

    dir_sym = root / "has_sym"
    dir_sym.mkdir()
    try:
        os.symlink(str(root / "sub"), str(dir_sym / "s"), target_is_directory=True)
    except OSError:
        pass
    else:
        with pytest.raises(FileOperationFailed) as exc_sym:
            files.delete(ctx, str(dir_sym), version=None, items=1)
        assert exc_sym.value.reason == "io"

    # 4. Folder containing a protected bridge path.
    prot_dir = root / "has_prot"
    (prot_dir / "bridge_code").mkdir(parents=True)
    (prot_dir / "bridge_code" / "app.py").write_text("pass\n", encoding="utf-8")
    prot_ctx = FileContext(
        roots=(str(root),),
        protected=Protected(no_write=(os.path.normcase(os.path.realpath(prot_dir / "bridge_code")),)),
    )
    with pytest.raises(Blocked) as exc_prot:
        files.delete(prot_ctx, str(prot_dir), version=None, items=2)
    assert exc_prot.value.reason == BLOCKED_BRIDGE

    # 5. Folder containing more than 2000 items.
    assert files.MAX_DELETE_ITEMS == 2000
    dir_many = root / "too_many"
    dir_many.mkdir()
    for i in range(6):
        (dir_many / f"f{i}.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(files, "MAX_DELETE_ITEMS", 5)
    with pytest.raises(FileOperationFailed) as exc_many:
        files.delete(ctx, str(dir_many), version=None, items=6)
    assert exc_many.value.reason == "io"
    monkeypatch.setattr(files, "MAX_DELETE_ITEMS", 2000)

    # 6. Deleting an allowed root itself is refused.
    with pytest.raises(FileOperationFailed) as exc_root:
        files.delete(ctx, str(root), version=None, items=0)
    assert exc_root.value.reason == "access_denied"

    # 7. Deleting a junction or broken link directly is refused (target untouched).
    direct_junc = root / "direct_junc"
    _winapi.CreateJunction(str(root / "sub"), str(direct_junc))
    with pytest.raises(FileOperationFailed) as exc_dj:
        files.delete(ctx, str(direct_junc), version=None, items=0)
    assert exc_dj.value.reason == "io"
    assert (root / "sub").is_dir()

    broken_junc = root / "broken_junc"
    gone = root / "does_not_exist_target"
    gone.mkdir()  # Windows makes a junction only to a folder that exists
    _winapi.CreateJunction(str(gone), str(broken_junc))
    gone.rmdir()
    with pytest.raises(FileOperationFailed) as exc_bj:
        files.delete(ctx, str(broken_junc), version=None, items=0)
    assert exc_bj.value.reason == "io"

    # 8. Version / items mismatches, missing guards and active writer are refused.
    ok_file = root / "ok.txt"
    ok_file.write_bytes(b"hello")
    ok_stat = files.stat(ctx, str(ok_file))
    ok_hash = files.hash_version(b"hello")

    with pytest.raises(ValueError):
        files.delete(ctx, str(ok_file), version=None, items=0)
    with pytest.raises(ValueError):
        files.delete(ctx, str(root / "sub"), version=ok_stat["version"], items=None)
    with pytest.raises(FileChanged) as exc_fv:
        files.delete(ctx, str(ok_file), version="h:" + "0" * 64, items=None)
    assert exc_fv.value.reason == "changed"
    with pytest.raises(FileChanged) as exc_fi:
        files.delete(ctx, str(root / "sub"), version=None, items=99)
    assert exc_fi.value.reason == "changed"
    with winfs.open_handle(str(ok_file), winfs.GENERIC_WRITE, winfs.FILE_SHARE_ALL):
        with pytest.raises(FileOperationFailed) as exc_busy:
            files.delete(ctx, str(ok_file), version=ok_stat["version"], items=None)
        assert exc_busy.value.reason == "in_use"

    # None of the refusals ever called winfs.recycle.
    assert recycled == []

    # 9. Happy path: file with s: and h: versions, and clean folder with matching items.
    assert files.delete(ctx, str(ok_file), version=ok_stat["version"], items=None) == {"recycled": True}
    assert files.delete(ctx, str(ok_file), version=ok_hash, items=None) == {"recycled": True}
    clean_dir = root / "clean_dir"
    clean_dir.mkdir()
    (clean_dir / "a.txt").write_bytes(b"1234")
    (clean_dir / "b.txt").write_bytes(b"56")
    assert files.delete(ctx, str(clean_dir), version=None, items=2) == {"recycled": True}
    assert recycled == [
        (str(ok_file), 5),
        (str(ok_file), 5),
        (str(clean_dir), 6),
    ]

    # 10. Long path (>= 260 chars) is rejected by winfs.recycle as io without calling SHFileOperationW.
    monkeypatch.setattr(winfs, "recycle", real_recycle)
    monkeypatch.setattr(
        winfs._shell32,
        "SHFileOperationW",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("SHFileOperationW must not run")),
    )
    long_base = root / "long_del"
    deep = long_base
    while len(str(deep / "leaf.txt")) < 270:
        deep = deep / ("d" * 40)
    long_file = deep / "leaf.txt"
    try:
        os.makedirs("\\\\?\\" + str(deep), exist_ok=True)
        with open("\\\\?\\" + str(long_file), "wb") as f:
            f.write(b"long")
        long_ver = files.stat(ctx, str(long_file))["version"]
        with pytest.raises(FileOperationFailed) as exc_long:
            files.delete(ctx, str(long_file), version=long_ver, items=None)
        assert exc_long.value.reason == "io"
    finally:
        if os.path.exists("\\\\?\\" + str(long_base)):
            shutil.rmtree("\\\\?\\" + str(long_base))


# ----------------------------------------------------------------- Uploads


@windows_only
def test_upload_offset_hash_size_enforced(project, tmp_path, monkeypatch):
    import _winapi

    root, _ = project
    staging = tmp_path / "staging"
    ctx = FileContext(roots=(str(root),), protected=Protected(), chunk_bytes=40_000, max_transfer_bytes=200_000)
    uploads = files.Uploads(ctx, staging)

    target = root / "uploaded.bin"
    # Declared size > max_transfer_bytes -> FileTooLarge (-32012).
    with pytest.raises(FileTooLarge) as exc_big:
        uploads.begin("c1", str(target), 200_001, None)
    assert exc_big.value.code == ERR_TOO_LARGE
    assert exc_big.value.data == {"size": 200_001, "max": 200_000}

    payload = bytes(range(256)) * 520  # 133,120 bytes (> 65,536 stream chunk, 4 upload chunks)
    started = uploads.begin("c1", str(target), len(payload), None)
    uid = started["uploadId"]
    assert started["chunkBytes"] == 40_000
    assert not target.exists()

    # Wrong offset, negative offset, bad base64, and oversized chunk are refused.
    with pytest.raises(FileOperationFailed) as exc_off:
        uploads.chunk("c1", uid, 10, _b64(b"abc"))
    assert exc_off.value.reason == "bad_offset"
    with pytest.raises(FileOperationFailed) as exc_neg:
        uploads.chunk("c1", uid, -1, _b64(b"abc"))
    assert exc_neg.value.reason == "bad_offset"
    with pytest.raises(ValueError):
        uploads.chunk("c1", uid, 0, "not!valid!base64")
    with pytest.raises(ValueError):
        uploads.chunk("c1", uid, 0, _b64(b"x" * 40_001))

    # Send chunk 1; duplicate offset and premature commit are refused.
    assert uploads.chunk("c1", uid, 0, _b64(payload[:40_000])) == {"received": 40_000}
    with pytest.raises(FileOperationFailed) as exc_dup:
        uploads.chunk("c1", uid, 0, _b64(b"a"))
    assert exc_dup.value.reason == "bad_offset"
    with pytest.raises(FileOperationFailed) as exc_short:
        uploads.commit("c1", uid, _sha256(payload))
    assert exc_short.value.reason == "bad_offset"
    assert not target.exists()

    # Send chunks 2 & 3; chunk overflowing declared size is refused.
    assert uploads.chunk("c1", uid, 40_000, _b64(payload[40_000:80_000])) == {"received": 80_000}
    assert uploads.chunk("c1", uid, 80_000, _b64(payload[80_000:120_000])) == {"received": 120_000}
    with pytest.raises(FileOperationFailed) as exc_over:
        uploads.chunk("c1", uid, 120_000, _b64(b"z" * 15_000))
    assert exc_over.value.reason == "bad_offset"

    # Send final chunk; wrong sha256 fails without creating target.
    assert uploads.chunk("c1", uid, 120_000, _b64(payload[120_000:])) == {"received": len(payload)}
    with pytest.raises(FileOperationFailed) as exc_hash:
        uploads.commit("c1", uid, "0" * 64)
    assert exc_hash.value.reason == "bad_hash"
    assert not target.exists()

    # Commit streams from the staged file in bounded chunks rather than loading via read_bytes().
    real_read_bytes = Path.read_bytes
    real_handle_write = winfs.Handle.write
    write_sizes: list[int] = []

    def spy_write(self, data: bytes) -> int:
        write_sizes.append(len(data))
        return real_handle_write(self, data)

    monkeypatch.setattr(
        Path,
        "read_bytes",
        lambda self: (_ for _ in ()).throw(AssertionError("commit must stream from disk, not read_bytes")),
    )
    monkeypatch.setattr(winfs.Handle, "write", spy_write)
    committed = uploads.commit("c1", uid, _sha256(payload))
    monkeypatch.setattr(Path, "read_bytes", real_read_bytes)
    monkeypatch.setattr(winfs.Handle, "write", real_handle_write)

    assert len(write_sizes) >= 3 and max(write_sizes) <= 65_536

    assert committed == {
        "path": str(target),
        "size": len(payload),
        "version": f"h:{_sha256(payload)}",
    }
    assert target.read_bytes() == payload
    assert list(staging.iterdir()) == []
    with pytest.raises(FileNotFound):
        uploads.commit("c1", uid, _sha256(payload))

    # 0-byte upload succeeds cleanly.
    zero = root / "zero.bin"
    z_start = uploads.begin("c1", str(zero), 0, None)
    z_res = uploads.commit("c1", z_start["uploadId"], _sha256(b""))
    assert z_res["size"] == 0 and zero.read_bytes() == b""

    # Overwriting an existing file detects modifications made between begin and commit.
    old_ver = committed["version"]
    up_edit = uploads.begin("c1", str(target), 5, old_ver)["uploadId"]
    uploads.chunk("c1", up_edit, 0, _b64(b"12345"))
    target.write_bytes(b"changed externally")
    with pytest.raises(FileChanged) as exc_chg:
        uploads.commit("c1", up_edit, _sha256(b"12345"))
    assert exc_chg.value.reason == "changed"
    assert target.read_bytes() == b"changed externally"
    assert list(staging.iterdir()) == []

    # Per-connection limit (at most 2) and strict connection binding.
    u1 = uploads.begin("connA", str(root / "a1.bin"), 4, None)["uploadId"]
    u2 = uploads.begin("connA", str(root / "a2.bin"), 4, None)["uploadId"]
    with pytest.raises(FileOperationFailed) as exc_busy:
        uploads.begin("connA", str(root / "a3.bin"), 4, None)
    assert exc_busy.value.reason == "busy"
    u_other = uploads.begin("connB", str(root / "b1.bin"), 4, None)["uploadId"]

    with pytest.raises(FileNotFound):
        uploads.chunk("connB", u1, 0, _b64(b"1234"))
    with pytest.raises(FileNotFound):
        uploads.commit("connB", u1, _sha256(b""))
    # connB cannot abort connA's upload.
    assert uploads.abort("connB", u1) == {}
    assert uploads.chunk("connA", u1, 0, _b64(b"1234")) == {"received": 4}
    uploads.abort("connA", u1)
    uploads.abort("connA", u2)
    uploads.abort("connB", u_other)
    assert list(staging.iterdir()) == []

    # Target policy is re-checked at commit (folder swapped for escaping junction after begin).
    outside = tmp_path / "outside_up"
    outside.mkdir()
    swap_dir = root / "swap_dir"
    swap_dir.mkdir()
    up_swap = uploads.begin("c1", str(swap_dir / "escape.bin"), 4, None)["uploadId"]
    uploads.chunk("c1", up_swap, 0, _b64(b"evil"))
    swap_dir.rmdir()
    _winapi.CreateJunction(str(outside), str(swap_dir))
    try:
        with pytest.raises(PathNotAllowed):
            uploads.commit("c1", up_swap, _sha256(b"evil"))
        assert not (outside / "escape.bin").exists()
        assert list(staging.iterdir()) == []
    finally:
        os.rmdir(swap_dir)


@windows_only
def test_upload_removed_on_disconnect_and_start(project, tmp_path):
    root, ctx = project
    staging = tmp_path / "staging"
    uploads = files.Uploads(ctx, staging)

    a1 = uploads.begin("connA", str(root / "a1.bin"), 4, None)["uploadId"]
    a2 = uploads.begin("connA", str(root / "a2.bin"), 4, None)["uploadId"]
    b1 = uploads.begin("connB", str(root / "b1.bin"), 4, None)["uploadId"]
    uploads.chunk("connA", a1, 0, _b64(b"12"))
    uploads.chunk("connA", a2, 0, _b64(b"34"))
    uploads.chunk("connB", b1, 0, _b64(b"5678"))
    assert len(list(staging.iterdir())) == 3

    # Disconnect connA: only connA's staged files disappear; connB can still commit.
    uploads.drop_connection("connA")
    assert [p.name for p in staging.iterdir()] == [b1]
    with pytest.raises(FileNotFound):
        uploads.chunk("connA", a1, 2, _b64(b"90"))
    with pytest.raises(FileNotFound):
        uploads.commit("connA", a2, _sha256(b"34"))
    assert uploads.commit("connB", b1, _sha256(b"5678"))["size"] == 4
    assert (root / "b1.bin").read_bytes() == b"5678"
    assert list(staging.iterdir()) == []

    # drop_all removes every active upload.
    c1 = uploads.begin("connC", str(root / "c1.bin"), 4, None)["uploadId"]
    uploads.chunk("connC", c1, 0, _b64(b"ab"))
    uploads.drop_all()
    assert list(staging.iterdir()) == []
    with pytest.raises(FileNotFound):
        uploads.chunk("connC", c1, 2, _b64(b"cd"))

    # Startup cleanup: constructing a new Uploads removes leftover upload files but keeps unrelated files.
    abandoned = uploads.begin("crashed", str(root / "lost.bin"), 4, None)["uploadId"]
    uploads.chunk("crashed", abandoned, 0, _b64(b"xy"))
    unrelated = staging / "keep_unrelated.txt"
    unrelated.write_text("do not delete", encoding="utf-8")
    assert (staging / abandoned).exists()

    restarted = files.Uploads(ctx, staging)
    assert not (staging / abandoned).exists()
    assert unrelated.exists() and unrelated.read_text(encoding="utf-8") == "do not delete"

    # Thread-safety check: concurrent begin/chunk/commit/drop across worker threads.
    def worker(idx: int) -> str:
        conn = f"tconn_{idx}"
        out = root / f"thread_{idx}.bin"
        body = f"payload-{idx}".encode("utf-8")
        uid = restarted.begin(conn, str(out), len(body), None)["uploadId"]
        restarted.chunk(conn, uid, 0, _b64(body))
        res = restarted.commit(conn, uid, _sha256(body))
        return res["path"]

    with ThreadPoolExecutor(max_workers=6) as pool:
        paths = list(pool.map(worker, range(6)))
    assert len(paths) == 6
    for idx in range(6):
        assert (root / f"thread_{idx}.bin").read_bytes() == f"payload-{idx}".encode("utf-8")


# ------------------------------------ links, secrets, protected & spy tests


@windows_only
def test_write_junction_symlink_hard_link_secret_and_protected_refused(project, tmp_path, fake_temp_dir, monkeypatch):
    import _winapi

    root, ctx = project
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_file = outside / "exists.txt"
    outside_file.write_bytes(b"outside-original")
    uploads = files.Uploads(ctx, tmp_path / "up_sec")

    # 1. Escaping junction refuses write (create & update), create_folder, upload and delete.
    escape_junc = root / "escape_junc"
    _winapi.CreateJunction(str(outside), str(escape_junc))
    for op in (
        lambda: files.write_bytes(ctx, str(escape_junc / "new.txt"), b"x", None),
        lambda: files.write_bytes(ctx, str(escape_junc / "exists.txt"), b"x", files.hash_version(b"outside-original")),
        lambda: files.write_text(ctx, str(escape_junc / "new2.txt"), "x", "utf-8", "lf", None),
        lambda: files.create_folder(ctx, str(escape_junc / "newdir")),
        lambda: uploads.begin("c1", str(escape_junc / "up.bin"), 4, None),
        lambda: files.delete(ctx, str(escape_junc), version=None, items=1),
        lambda: files.delete(ctx, str(escape_junc / "exists.txt"), version="h:abc", items=None),
    ):
        with pytest.raises(PathNotAllowed):
            op()
    assert outside_file.read_bytes() == b"outside-original"
    assert not (outside / "new.txt").exists()

    # 2. Symlink checks (if privilege exists): escaping symlink refused; in-root symlink edits target.
    escape_sym = root / "escape_sym.txt"
    in_target = root / "real_target.txt"
    in_target.write_bytes(b"in-root-v1")
    in_sym = root / "in_sym.txt"
    try:
        os.symlink(str(outside_file), str(escape_sym))
        os.symlink(str(in_target), str(in_sym))
    except OSError:
        pass
    else:
        with pytest.raises(PathNotAllowed):
            files.write_bytes(ctx, str(escape_sym), b"hack", files.hash_version(b"outside-original"))
        with pytest.raises(PathNotAllowed):
            uploads.begin("c1", str(escape_sym), 4, None)
        with pytest.raises(PathNotAllowed):
            files.delete(ctx, str(escape_sym), version="h:abc", items=None)
        # In-root symlink: write edits target and preserves the symlink itself; delete refuses the link.
        res = files.write_bytes(ctx, str(in_sym), b"in-root-v2", files.hash_version(b"in-root-v1"))
        assert res["path"] == str(in_target)
        assert in_sym.is_symlink()
        assert in_target.read_bytes() == b"in-root-v2"
        with pytest.raises(FileOperationFailed) as exc_dlink:
            files.delete(ctx, str(in_sym), version=res["version"], items=None)
        assert exc_dlink.value.reason == "io"
        assert in_sym.is_symlink() and in_target.exists()

    # 3. Hard links to outside or secret files are refused on write, upload and delete.
    env_file = root / ".env"
    env_file.write_bytes(b"SECRET=1\n")
    hl_out = root / "harmless_out.txt"
    hl_sec = root / "harmless_sec.txt"
    os.link(outside_file, hl_out)
    os.link(env_file, hl_sec)
    for bad in (hl_out, hl_sec):
        for op in (
            lambda p=bad: files.write_bytes(ctx, str(p), b"x", None),
            lambda p=bad: files.write_bytes(ctx, str(p), b"x", "h:0"),
            lambda p=bad: uploads.begin("c1", str(p), 4, None),
            lambda p=bad: files.delete(ctx, str(p), version="h:0", items=None),
        ):
            with pytest.raises(Blocked) as exc_hl:
                op()
            assert exc_hl.value.reason == BLOCKED_HARD_LINK

    # 4. Secret & .git write/create/upload/create_folder/delete matrix (§4.4).
    (root / ".git" / "hooks").mkdir(parents=True)
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (root / "credentials").mkdir()
    (root / "credentials" / "existing.txt").write_text("cred\n", encoding="utf-8")

    secret_and_git_targets = [
        (root / ".env", BLOCKED_SECRET, True),
        (root / ".env.new", BLOCKED_SECRET, False),
        (root / "credentials" / "existing.txt", BLOCKED_SECRET, True),
        (root / "credentials" / "new.txt", BLOCKED_SECRET, False),
        (root / ".data" / "new.txt", BLOCKED_SECRET, False),
        (root / ".git" / "HEAD", BLOCKED_GIT, True),
        (root / ".git" / "hooks" / "pre-commit", BLOCKED_GIT, False),
    ]
    for target_p, expected_reason, exists in secret_and_git_targets:
        with pytest.raises(Blocked) as e1:
            files.write_bytes(ctx, str(target_p), b"x", "h:0" if exists else None)
        assert e1.value.reason == expected_reason
        with pytest.raises(Blocked) as e2:
            files.write_text(ctx, str(target_p), "x", "utf-8", "lf", "h:0" if exists else None)
        assert e2.value.reason == expected_reason
        with pytest.raises(Blocked) as e3:
            uploads.begin("c1", str(target_p), 2, "h:0" if exists else None)
        assert e3.value.reason == expected_reason
        if exists:
            with pytest.raises(Blocked) as e4:
                files.delete(ctx, str(target_p), version="h:0", items=None)
            assert e4.value.reason == expected_reason

    for bad_dir, expected_reason in (
        (root / ".ssh", BLOCKED_SECRET),
        (root / ".data", BLOCKED_SECRET),
        (root / "sub" / ".git", BLOCKED_GIT),
    ):
        with pytest.raises(Blocked) as e_dir:
            files.create_folder(ctx, str(bad_dir))
        assert e_dir.value.reason == expected_reason

    # 5. Protected paths (bridge_files) and TEMP folder are refused on writes and delete.
    kumanda = tmp_path / "kumanda"
    bridge = kumanda / "bridge"
    data_dir = bridge / ".data"
    data_dir.mkdir(parents=True)
    src_py = bridge / "mod.py"
    src_py.write_text("x = 1\n", encoding="utf-8")
    cfg_file = bridge / "bridge_settings.toml"
    cfg_file.write_text("allowed_roots = []\n", encoding="utf-8")
    monkeypatch.setattr(config_module, "BRIDGE_DIR", bridge)
    monkeypatch.setattr(config_module, "DEFAULT_CONFIG_PATH", cfg_file)
    prot_cfg = Config(allowed_roots=(os.path.realpath(kumanda),), data_dir=data_dir, source_path=cfg_file)
    prot_ctx = FileContext.from_config(prot_cfg)
    prot_uploads = files.Uploads(prot_ctx, tmp_path / "up_prot")

    for p, base_v in ((src_py, files.hash_version(b"x = 1\n")), (cfg_file, "h:0"), (data_dir / "switches.json", None)):
        with pytest.raises(Blocked) as eb:
            files.write_bytes(prot_ctx, str(p), b"hack", base_v)
        assert eb.value.reason == BLOCKED_BRIDGE
        with pytest.raises(Blocked) as eu:
            prot_uploads.begin("c1", str(p), 4, base_v)
        assert eu.value.reason == BLOCKED_BRIDGE
    with pytest.raises(Blocked) as ed:
        files.delete(prot_ctx, str(src_py), version=files.hash_version(b"x = 1\n"), items=None)
    assert ed.value.reason == BLOCKED_BRIDGE
    with pytest.raises(Blocked) as ec:
        files.create_folder(prot_ctx, str(bridge / "injected"))
    assert ec.value.reason == BLOCKED_BRIDGE

    temp_proj = fake_temp_dir / "proj_w"
    temp_proj.mkdir()
    temp_ctx = FileContext(roots=(os.path.realpath(temp_proj),), protected=Protected())
    with pytest.raises(Blocked) as et:
        files.write_bytes(temp_ctx, str(temp_proj / "a.txt"), b"x", None)
    assert et.value.reason == BLOCKED_TEMP

    # 6. Invalid syntax is refused before any CreateFileW call.
    monkeypatch.setattr(
        winfs._k32,
        "CreateFileW",
        lambda *_a: (_ for _ in ()).throw(AssertionError("CreateFileW must not run for invalid syntax")),
    )
    for bad_path in (r"C:\proj\..\x.txt", r"\\server\share\x.txt", str(root / "f.txt::$DATA"), str(root / "CON.txt")):
        with pytest.raises(PathNotAllowed):
            files.write_bytes(ctx, bad_path, b"x", None)
        with pytest.raises(PathNotAllowed):
            files.create_folder(ctx, bad_path)
        with pytest.raises(PathNotAllowed):
            files.delete(ctx, bad_path, version="h:0", items=None)
        with pytest.raises(PathNotAllowed):
            uploads.begin("c1", bad_path, 1, None)


@windows_only
def test_every_write_method_uses_open_checked(project, tmp_path, monkeypatch):
    root, ctx = project
    seen: list[str] = []
    real_open_checked = filepolicy.open_checked

    def spy(path, ctx_arg, **kwargs):
        seen.append(str(path))
        return real_open_checked(path, ctx_arg, **kwargs)

    monkeypatch.setattr(filepolicy, "open_checked", spy)
    monkeypatch.setattr(winfs, "recycle", lambda _p, _s: None)

    target = root / "spy.txt"
    seen.clear()
    res1 = files.write_bytes(ctx, str(target), b"v1", None)
    assert seen

    seen.clear()
    res2 = files.write_bytes(ctx, str(target), b"v2", res1["version"])
    assert seen

    seen.clear()
    res3 = files.write_text(ctx, str(target), "v3", "utf-8", "lf", res2["version"])
    assert seen

    seen.clear()
    files.create_folder(ctx, str(root / "spy_dir"))
    assert seen

    uploads = files.Uploads(ctx, tmp_path / "spy_staging")
    seen.clear()
    uid = uploads.begin("c1", str(root / "spy_up.bin"), 2, None)["uploadId"]
    assert seen

    uploads.chunk("c1", uid, 0, _b64(b"ok"))
    seen.clear()
    uploads.commit("c1", uid, _sha256(b"ok"))
    assert seen

    seen.clear()
    files.delete(ctx, str(target), version=res3["version"], items=None)
    assert seen
