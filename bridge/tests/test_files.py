"""Tests for read-side file operations, error types and winfs primitives on real NTFS."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import sys
import threading
import types
from dataclasses import dataclass
from pathlib import Path

import pytest

import kumanda_bridge
from kumanda_bridge import files, schema, winfs
from kumanda_bridge.filepolicy import FileContext, Protected
from kumanda_bridge.files import (
    ERR_FEATURE_DISABLED,
    ERR_FILE_CHANGED,
    ERR_FILE_FAILED,
    ERR_FILE_NOT_FOUND,
    ERR_NOT_TEXT,
    ERR_TOO_LARGE,
    FeatureDisabled,
    FileChanged,
    FileNotFound,
    FileOperationFailed,
    FileTooLarge,
    NotTextFile,
)

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows NTFS file operation tests")
MAX_WS_MESSAGE_BYTES = 4 * 1024 * 1024


# ------------------------------------------------------------ textcodec stub


@dataclass(frozen=True)
class _StubTextFile:
    text: str
    encoding: str
    eol: str
    editable: bool


def _stub_decode(raw: bytes) -> _StubTextFile | None:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            text = raw.decode("utf-16")
        except UnicodeDecodeError:
            return None
        encoding = "utf-16-le" if raw.startswith(b"\xff\xfe") else "utf-16-be"
    else:
        if b"\x00" in raw:
            return None
        ctrl = sum(1 for b in raw if b < 0x20 and b not in (9, 10, 12, 13, 27))
        if raw and ctrl * 100 > len(raw):
            return None
        if raw.startswith(b"\xef\xbb\xbf"):
            encoding = "utf-8-sig"
            text = raw.decode("utf-8-sig")
        else:
            try:
                text = raw.decode("utf-8")
                encoding = "utf-8"
            except UnicodeDecodeError:
                text = raw.decode("cp1254", errors="replace")
                encoding = "cp1254"
    has_crlf = "\r\n" in text
    has_lf = "\n" in text.replace("\r\n", "")
    eol = "mixed" if (has_crlf and has_lf) else ("crlf" if has_crlf else "lf")
    return _StubTextFile(text=text.replace("\r\n", "\n"), encoding=encoding, eol=eol, editable=(eol != "mixed"))


@pytest.fixture(autouse=True)
def ensure_textcodec(monkeypatch):
    """Use the real textcodec once merged; fall back to a minimal stub in standalone C1."""
    if importlib.util.find_spec("kumanda_bridge.textcodec") is not None:
        return
    stub = types.SimpleNamespace(TextFile=_StubTextFile, decode=_stub_decode)
    monkeypatch.setitem(sys.modules, "kumanda_bridge.textcodec", stub)
    monkeypatch.setattr(kumanda_bridge, "textcodec", stub, raising=False)


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    (root / "sub").mkdir(parents=True)
    real_root = Path(os.path.realpath(root))
    ctx = FileContext(roots=(str(real_root),), protected=Protected())
    return real_root, ctx


# ---------------------------------------------------------------- exceptions


def test_exception_codes_and_data_shapes():
    disabled = FeatureDisabled("files_write", "switched_off")
    assert disabled.code == ERR_FEATURE_DISABLED
    assert disabled.data == {"feature": "files_write", "reason": "switched_off"}

    missing = FileNotFound()
    assert missing.code == ERR_FILE_NOT_FOUND
    assert missing.data is None

    changed = FileChanged("changed", version="h:abc", size=12, modified_at="2026-01-01T00:00:00.000Z")
    assert changed.code == ERR_FILE_CHANGED
    assert changed.data == {
        "reason": "changed",
        "version": "h:abc",
        "size": 12,
        "modifiedAt": "2026-01-01T00:00:00.000Z",
    }

    too_large = FileTooLarge(999, 512)
    assert too_large.code == ERR_TOO_LARGE
    assert too_large.data == {"size": 999, "max": 512}

    not_text = NotTextFile(1024)
    assert not_text.code == ERR_NOT_TEXT
    assert not_text.data == {"size": 1024}

    failed = FileOperationFailed("in_use")
    assert failed.code == ERR_FILE_FAILED
    assert failed.data == {"reason": "in_use"}


# ------------------------------------------------------------------ list_dir


@windows_only
def test_list_dir_roots_sorting_hidden_and_truncation(project, monkeypatch):
    import ctypes
    from ctypes import wintypes

    root, ctx = project
    (root / "Beta").mkdir()
    (root / "alpha").mkdir()
    (root / "zeta.txt").write_text("z", encoding="utf-8")
    (root / "Alpha.txt").write_text("a", encoding="utf-8")
    (root / ".dotfile").write_text("d", encoding="utf-8")
    win_hidden = root / "hidden_attr.txt"
    win_hidden.write_text("h", encoding="utf-8")
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.SetFileAttributesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    k32.SetFileAttributesW.restype = wintypes.BOOL
    assert k32.SetFileAttributesW(str(win_hidden), winfs.FILE_ATTRIBUTE_HIDDEN)

    # None returns the configured roots.
    roots_res = files.list_dir(ctx, None)
    assert roots_res["path"] is None and roots_res["parent"] is None and roots_res["truncated"] is False
    assert [e["path"] for e in roots_res["entries"]] == [str(root)]

    # Folders first, then files, each casefolded.
    res = files.list_dir(ctx, str(root))
    assert res["path"] == str(root) and res["parent"] is None and res["truncated"] is False
    names = [e["name"] for e in res["entries"]]
    assert names == ["alpha", "Beta", "sub", ".dotfile", "Alpha.txt", "hidden_attr.txt", "zeta.txt"]
    by_name = {e["name"]: e for e in res["entries"]}
    assert by_name[".dotfile"]["hidden"] is True
    assert by_name["hidden_attr.txt"]["hidden"] is True
    assert by_name["Alpha.txt"]["hidden"] is False
    assert by_name["alpha"]["type"] == "folder" and by_name["alpha"]["size"] is None

    # Subfolder reports its parent; listing a file fails.
    sub_res = files.list_dir(ctx, str(root / "sub"))
    assert sub_res["parent"] == str(root)
    with pytest.raises(FileOperationFailed) as exc:
        files.list_dir(ctx, str(root / "zeta.txt"))
    assert exc.value.reason == "io"

    # Truncation at MAX_LIST_ENTRIES.
    monkeypatch.setattr(files, "MAX_LIST_ENTRIES", 3)
    cut = files.list_dir(ctx, str(root))
    assert len(cut["entries"]) == 3 and cut["truncated"] is True


# ---------------------------------------------------------------------- stat


@windows_only
def test_stat_file_and_folder_items_cap(project, tmp_path, monkeypatch):
    import _winapi

    root, ctx = project
    sample = root / "sample.txt"
    sample.write_bytes(b"hello world")

    info = files.stat(ctx, str(sample))
    assert info["path"] == str(sample)
    assert info["type"] == "file"
    assert info["size"] == 11
    assert info["modifiedAt"].endswith("Z")
    assert info["version"].startswith("s:11:")
    assert "items" not in info

    # Folder item count walks recursively without following links.
    outside_many = tmp_path / "many"
    outside_many.mkdir()
    for i in range(10):
        (outside_many / f"f{i}.txt").write_text("x", encoding="utf-8")

    (root / "sub" / "one.txt").write_text("1", encoding="utf-8")
    (root / "sub" / "nested").mkdir()
    (root / "sub" / "nested" / "two.txt").write_text("2", encoding="utf-8")
    _winapi.CreateJunction(str(outside_many), str(root / "sub" / "link_many"))

    sub_stat = files.stat(ctx, str(root / "sub"))
    assert sub_stat["type"] == "folder" and sub_stat["size"] is None and sub_stat["version"] is None
    # one.txt + nested + two.txt + link_many (not its 10 targets) = 4
    assert sub_stat["items"] == 4

    # Item count stops at MAX_STAT_ITEMS.
    for i in range(6):
        (root / "sub" / f"extra_{i}.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(files, "MAX_STAT_ITEMS", 5)
    assert files.stat(ctx, str(root / "sub"))["items"] == 5

    # Missing file -> FileNotFound (-32009).
    with pytest.raises(FileNotFound) as exc:
        files.stat(ctx, str(root / "missing.txt"))
    assert exc.value.code == ERR_FILE_NOT_FOUND


# ----------------------------------------------------------------- read_text


@windows_only
def test_read_text_and_errors(project):
    root, ctx = project
    txt = root / "hello.txt"
    raw = "merhaba dünya\n".encode("utf-8")
    txt.write_bytes(raw)

    res = files.read_text(ctx, str(txt))
    assert res == {
        "path": str(txt),
        "text": "merhaba dünya\n",
        "encoding": "utf-8",
        "eol": "lf",
        "editable": True,
        "size": len(raw),
        "version": f"h:{hashlib.sha256(raw).hexdigest()}",
    }

    # Binary -> NotTextFile (-32013).
    bin_file = root / "data.bin"
    bin_file.write_bytes(b"\x00\x01\x02\x03")
    with pytest.raises(NotTextFile) as exc_bin:
        files.read_text(ctx, str(bin_file))
    assert exc_bin.value.code == ERR_NOT_TEXT and exc_bin.value.data == {"size": 4}

    # Oversized -> FileTooLarge (-32012).
    small_ctx = FileContext(roots=(str(root),), protected=Protected(), max_edit_bytes=16)
    big = root / "big.txt"
    big.write_bytes(b"a" * 17)
    with pytest.raises(FileTooLarge) as exc_big:
        files.read_text(small_ctx, str(big))
    assert exc_big.value.code == ERR_TOO_LARGE and exc_big.value.data == {"size": 17, "max": 16}

    # Directory -> FileOperationFailed.
    with pytest.raises(FileOperationFailed) as exc_dir:
        files.read_text(ctx, str(root / "sub"))
    assert exc_dir.value.reason == "io"

    # Exclusively locked file -> in_use (-32014).
    with winfs.open_handle(str(txt), winfs.GENERIC_READ | winfs.GENERIC_WRITE, 0):
        with pytest.raises(FileOperationFailed) as exc_lock:
            files.read_text(ctx, str(txt))
        assert exc_lock.value.code == ERR_FILE_FAILED and exc_lock.value.reason == "in_use"


# ---------------------------------------------------------------- read_chunk


@windows_only
def test_download_detects_change(project):
    root, _ = project
    ctx = FileContext(roots=(str(root),), protected=Protected(), chunk_bytes=1024, max_transfer_bytes=10_000)

    payload = bytes(range(256)) * 12  # 3072 bytes = 3 chunks
    target = root / "blob.bin"
    target.write_bytes(payload)

    # Full multi-chunk download matches byte for byte.
    received = bytearray()
    offset = 0
    version: str | None = None
    chunks = 0
    while True:
        part = files.read_chunk(ctx, str(target), offset, version=version)
        chunks += 1
        assert part["offset"] == offset
        assert part["size"] == len(payload)
        version = part["version"]
        data = base64.b64decode(part["data"])
        received.extend(data)
        offset += len(data)
        if part["eof"]:
            break
    assert chunks == 3
    assert bytes(received) == payload

    # Empty file works at offset 0.
    empty = root / "empty.bin"
    empty.write_bytes(b"")
    empty_res = files.read_chunk(ctx, str(empty), 0)
    assert empty_res["data"] == "" and empty_res["size"] == 0 and empty_res["eof"] is True

    # Modifying the file between chunks raises FileChanged (-32010) with the new version.
    first = files.read_chunk(ctx, str(target), 0, length=512)
    assert first["eof"] is False
    target.write_bytes(payload + b"modified")
    with pytest.raises(FileChanged) as exc_changed:
        files.read_chunk(ctx, str(target), 512, length=512, version=first["version"])
    assert exc_changed.value.code == ERR_FILE_CHANGED
    assert exc_changed.value.reason == "changed"
    assert exc_changed.value.size == len(payload) + 8
    assert exc_changed.value.version is not None and exc_changed.value.version != first["version"]
    assert exc_changed.value.data is not None and "modifiedAt" in exc_changed.value.data

    # Parameter and limit checks.
    with pytest.raises(ValueError):
        files.read_chunk(ctx, str(target), 512)  # missing version for offset > 0
    with pytest.raises(ValueError):
        files.read_chunk(ctx, str(target), 0, length=1025)  # > chunk_bytes
    with pytest.raises(FileOperationFailed) as exc_off:
        files.read_chunk(ctx, str(target), -1)
    assert exc_off.value.reason == "bad_offset"
    with pytest.raises(FileOperationFailed) as exc_off2:
        files.read_chunk(ctx, str(target), len(payload) + 100, version=exc_changed.value.version)
    assert exc_off2.value.reason == "bad_offset"

    huge = root / "huge.bin"
    huge.write_bytes(b"x" * 10_001)
    with pytest.raises(FileTooLarge) as exc_huge:
        files.read_chunk(ctx, str(huge), 0)
    assert exc_huge.value.data == {"size": 10_001, "max": 10_000}


# -------------------------------------------------------------------- search


@windows_only
def test_search_limits_cancel_and_skips(project, monkeypatch):
    import _winapi

    root, ctx = project
    # Normal searchable files.
    (root / "notes.txt").write_text("Alpha line\na.*b[0] literal\naxxxb0 regex-trap\n", encoding="utf-8")
    (root / "longline.txt").write_text("x" * 250 + "NEEDLE_HERE" + "y" * 250 + "\n", encoding="utf-8")
    (root / "binary.dat").write_bytes(b"\x00NEEDLE_HERE\x00")
    (root / "oversized.txt").write_text("NEEDLE_HERE\n" * 60, encoding="utf-8")

    # Skipped directories (TASARIM.md §4.5).
    for skip_dir in ("node_modules", ".venv", "build", ".dart_tool", "__pycache__"):
        d = root / skip_dir
        d.mkdir()
        (d / "skipped.txt").write_text("NEEDLE_HERE\n", encoding="utf-8")

    # Junction inside root must NOT be followed by search.
    link_target = root / "sub" / "real_target"
    link_target.mkdir()
    (link_target / "only_once.txt").write_text("UNIQUE_LINK_MARKER\n", encoding="utf-8")
    _winapi.CreateJunction(str(link_target), str(root / "link_copy"))

    # Literal-only matching (regex characters are not interpreted).
    lit = files.search(ctx, str(root), "a.*b[0]", "content", False, threading.Event())
    assert len(lit["matches"]) == 1 and lit["matches"][0]["line"] == 2 and "a.*b[0]" in lit["matches"][0]["preview"]

    # Case sensitivity.
    ci = files.search(ctx, str(root), "alpha", "content", False, threading.Event())
    cs = files.search(ctx, str(root), "alpha", "content", True, threading.Event())
    assert len(ci["matches"]) == 1 and cs["matches"] == []

    # Preview capped at 200 chars and includes the match; skipped dirs, binary, oversized excluded.
    monkeypatch.setattr(files, "SEARCH_MAX_CONTENT_BYTES", 550)
    found = files.search(ctx, str(root), "NEEDLE_HERE", "content", True, threading.Event())
    assert [m["path"] for m in found["matches"]] == [str(root / "longline.txt")]
    assert len(found["matches"][0]["preview"]) <= files.SEARCH_PREVIEW_CHARS
    assert "NEEDLE_HERE" in found["matches"][0]["preview"]

    # Junction is not followed: target is found only once at its real path.
    jres = files.search(ctx, str(root), "UNIQUE_LINK_MARKER", "content", True, threading.Event())
    assert [m["path"] for m in jres["matches"]] == [str(link_target / "only_once.txt")]

    # Cloud-only files (FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS) are skipped without opening.
    cloud_file = root / "cloud.txt"
    cloud_file.write_text("CLOUD_ONLY_MARKER\n", encoding="utf-8")
    real_scandir = os.scandir

    class _CloudStat:
        def __init__(self, inner):
            self._inner = inner
            self.st_size = inner.st_size
            self.st_mtime_ns = inner.st_mtime_ns
            self.st_reparse_tag = getattr(inner, "st_reparse_tag", 0)
            self.st_file_attributes = getattr(inner, "st_file_attributes", 0) | winfs.FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS

    class _CloudEntry:
        def __init__(self, inner):
            self._inner = inner
            self.name = inner.name
            self.path = inner.path

        def is_symlink(self):
            return self._inner.is_symlink()

        def stat(self, *, follow_symlinks=True):
            st = self._inner.stat(follow_symlinks=follow_symlinks)
            return _CloudStat(st) if self.name == "cloud.txt" else st

    class _WrappedScandir:
        def __init__(self, inner):
            self._inner = inner

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return self._inner.__exit__(*exc)

        def __iter__(self):
            for e in self._inner:
                yield _CloudEntry(e)

    monkeypatch.setattr(files.os, "scandir", lambda p: _WrappedScandir(real_scandir(p)))
    assert files.search(ctx, str(root), "CLOUD_ONLY_MARKER", "content", True, threading.Event())["matches"] == []
    monkeypatch.setattr(files.os, "scandir", real_scandir)

    # Match limit.
    (root / "many_lines.txt").write_text("hit\n" * 10, encoding="utf-8")
    monkeypatch.setattr(files, "SEARCH_MAX_MATCHES", 3)
    lim_matches = files.search(ctx, str(root), "hit", "content", False, threading.Event())
    assert len(lim_matches["matches"]) == 3
    assert lim_matches["truncated"] is True and lim_matches["reason"] == "max_matches"
    monkeypatch.setattr(files, "SEARCH_MAX_MATCHES", 200)

    # File limit.
    monkeypatch.setattr(files, "SEARCH_MAX_FILES", 2)
    lim_files = files.search(ctx, str(root), "notes", "name", False, threading.Event())
    assert lim_files["truncated"] is True and lim_files["reason"] == "max_files"
    monkeypatch.setattr(files, "SEARCH_MAX_FILES", 20_000)

    # Timeout limit (deterministic, no sleeping).
    monkeypatch.setattr(files, "SEARCH_TIMEOUT_SECONDS", 0.0)
    lim_time = files.search(ctx, str(root), "notes", "name", False, threading.Event())
    assert lim_time["truncated"] is True and lim_time["reason"] == "timeout"
    monkeypatch.setattr(files, "SEARCH_TIMEOUT_SECONDS", 10.0)

    # Cancel event stops immediately.
    cancel = threading.Event()
    cancel.set()
    lim_cancel = files.search(ctx, str(root), "notes", "name", False, cancel)
    assert lim_cancel["truncated"] is True and lim_cancel["reason"] == "cancelled"

    # Parameter validation.
    for bad_q in ("", "a" * 201, 123):
        with pytest.raises(ValueError):
            files.search(ctx, str(root), bad_q, "name", False, threading.Event())
    with pytest.raises(ValueError):
        files.search(ctx, str(root), "ok", "regex", False, threading.Event())


# ---------------------------------------------- largest edit message budget


@windows_only
@pytest.mark.parametrize(
    "pattern",
    [
        b'\\"\\"\n',                        # heavy quote/backslash/newline escaping
        b"\x1b",                             # ESC -> \u001b (6x JSON expansion, allowed non-binary ctrl)
        "ğşüöçıİ😀".encode("utf-8"),        # multi-byte UTF-8 and surrogate pairs when ensure_ascii=True
    ],
)
def test_largest_edit_fits_message_limit(project, pattern):
    root, ctx = project
    max_bytes = ctx.max_edit_bytes
    repeats = max_bytes // len(pattern)
    raw = pattern * repeats
    assert 0 < len(raw) <= max_bytes

    target = root / "max_edit.txt"
    target.write_bytes(raw)

    result = files.read_text(ctx, str(target))
    read_response = schema.result_response(1, result)
    write_request = schema.request(
        2,
        "files/write",
        {
            "path": result["path"],
            "text": result["text"],
            "encoding": result["encoding"],
            "eol": result["eol"],
            "baseVersion": result["version"],
        },
    )
    for msg in (read_response, write_request):
        for ensure_ascii in (True, False):
            encoded = json.dumps(msg, ensure_ascii=ensure_ascii).encode("utf-8")
            assert len(encoded) < MAX_WS_MESSAGE_BYTES


# --------------------------------------------------------- winfs primitives


@windows_only
def test_pin_folder_blocks_rename_and_allows_file_creation(tmp_path):
    outer = tmp_path / "outer"
    inner = outer / "inner"
    inner.mkdir(parents=True)

    with winfs.pin_folder(str(inner)):
        # Neither the pinned folder nor its ancestor can be renamed while pinned.
        with pytest.raises(PermissionError):
            os.rename(inner, outer / "inner_renamed")
        with pytest.raises(PermissionError):
            os.rename(outer, tmp_path / "outer_renamed")
        # Creating a file inside the pinned folder still succeeds.
        created = inner / "created.txt"
        created.write_text("ok", encoding="utf-8")
        assert created.read_text(encoding="utf-8") == "ok"


@windows_only
def test_move_new_and_replace_file(tmp_path):
    src = tmp_path / "src.tmp"
    dst = tmp_path / "dst.txt"
    src.write_text("first", encoding="utf-8")
    winfs.move_new(str(src), str(dst))
    assert dst.read_text(encoding="utf-8") == "first"

    # move_new must never overwrite an existing file (ERROR_ALREADY_EXISTS = 183).
    src2 = tmp_path / "src2.tmp"
    src2.write_text("second", encoding="utf-8")
    with pytest.raises(FileExistsError) as exc:
        winfs.move_new(str(src2), str(dst))
    assert exc.value.winerror == winfs.ERROR_ALREADY_EXISTS
    assert dst.read_text(encoding="utf-8") == "first"

    # replace_file swaps content while an open read+delete-shared handle follows the backup path.
    backup = tmp_path / "dst.bak"
    with winfs.open_handle(
        str(dst),
        winfs.GENERIC_READ,
        winfs.FILE_SHARE_READ | winfs.FILE_SHARE_DELETE,
    ) as held:
        winfs.replace_file(str(dst), str(src2), str(backup))
        assert os.path.normcase(winfs.final_path(held)) == os.path.normcase(os.path.realpath(backup))
    assert dst.read_text(encoding="utf-8") == "second"
    assert backup.read_text(encoding="utf-8") == "first"


@windows_only
def test_recycle_prechecks_refuse_without_touching_bin(tmp_path, monkeypatch):
    import winreg

    def forbid_shfileop(*_args, **_kwargs):
        raise AssertionError("SHFileOperationW must not run when recycle prechecks fail")

    monkeypatch.setattr(winfs._shell32, "SHFileOperationW", forbid_shfileop)

    # Extended and long paths are refused before touching the Recycle Bin.
    with pytest.raises(OSError):
        winfs.recycle(r"\\?\C:\temp\a.txt", 10)
    with pytest.raises(OSError):
        winfs.recycle("C:\\" + "a" * 260, 10)

    sample = tmp_path / "a.txt"
    sample.write_text("x", encoding="utf-8")
    real_sample = os.path.realpath(sample)

    # Non-fixed drive -> NoRecycleBin.
    real_drive_type = winfs._k32.GetDriveTypeW
    monkeypatch.setattr(winfs._k32, "GetDriveTypeW", lambda _root: 2)  # DRIVE_REMOVABLE
    with pytest.raises(winfs.NoRecycleBin):
        winfs.recycle(real_sample, 1)
    monkeypatch.setattr(winfs._k32, "GetDriveTypeW", real_drive_type)

    # Missing BitBucket key -> NoRecycleBin.
    class _DummyKey:
        def __init__(self, subkey: str) -> None:
            self.subkey = subkey

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

    monkeypatch.setattr(winfs.winreg, "OpenKey", lambda _h, _k: (_ for _ in ()).throw(FileNotFoundError()))
    with pytest.raises(winfs.NoRecycleBin):
        winfs.recycle(real_sample, 1)

    # NukeOnDelete = 1 -> NoRecycleBin; size >= MaxCapacity -> NoRecycleBin.
    monkeypatch.setattr(winfs.winreg, "OpenKey", lambda _h, subkey: _DummyKey(subkey))

    def query_nuke(key, name):
        if name == "NoRecycleFiles":
            raise FileNotFoundError()
        if name == "NukeOnDelete":
            return (1, winreg.REG_DWORD)
        return (100, winreg.REG_DWORD)

    monkeypatch.setattr(winfs.winreg, "QueryValueEx", query_nuke)
    with pytest.raises(winfs.NoRecycleBin):
        winfs.recycle(real_sample, 1)

    def query_small_cap(key, name):
        if name == "NoRecycleFiles":
            raise FileNotFoundError()
        if name == "NukeOnDelete":
            return (0, winreg.REG_DWORD)
        return (1, winreg.REG_DWORD)  # 1 MB

    monkeypatch.setattr(winfs.winreg, "QueryValueEx", query_small_cap)
    with pytest.raises(winfs.NoRecycleBin):
        winfs.recycle(real_sample, 1024 * 1024)

    assert sample.exists()
