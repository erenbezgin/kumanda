"""Tests for the stdlib-only per-user installer, manifest safety, and uninstaller."""

import json
import os
import time
import zipfile
from pathlib import Path

import pytest

from kumanda_desktop import installer
from kumanda_desktop.installer import (
    APP_EXE_NAME,
    MANIFEST_NAME,
    RUN_VALUE_NAME,
    InstallError,
    install_from_zip,
    load_manifest,
    pack_payload,
    safe_relative_path,
    uninstall_from,
)


class FakeInstallerRegistry:
    def __init__(self):
        self.uninstall = None
        self.run_values = {}

    def write_uninstall(self, values):
        self.uninstall = dict(values)

    def read_install_location(self):
        return self.uninstall.get("InstallLocation") if self.uninstall else None

    def delete_uninstall(self):
        if self.uninstall is None:
            return False
        self.uninstall = None
        return True

    def read_run_value(self, name):
        return self.run_values.get(name)

    def delete_run_value(self, name):
        return self.run_values.pop(name, None) is not None


def _make_payload_zip(tmp_path: Path, files: dict[str, bytes]) -> Path:
    src = tmp_path / "dist_app"
    src.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        dest = src / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
    out_zip = tmp_path / "payload.zip"
    pack_payload(src, out_zip)
    return out_zip


def test_safe_relative_path_validates_and_rejects_escapes():
    assert safe_relative_path(r"_internal\sub\file.dll") == "_internal/sub/file.dll"
    assert safe_relative_path("kumanda.exe") == "kumanda.exe"
    for bad in ("", "../evil.txt", "a/../../b.txt", "/abs.txt", "\\abs.txt", "C:\\evil.txt", "a\x00b"):
        with pytest.raises(InstallError):
            safe_relative_path(bad)


def test_install_records_manifest_shortcut_and_registry(tmp_path):
    zip_path = _make_payload_zip(
        tmp_path,
        {
            APP_EXE_NAME: b"exe-bytes",
            "_internal/lib.dll": b"dll-bytes",
            "_internal/nested/data.txt": b"data",
        },
    )
    target = tmp_path / "install"
    shortcut = tmp_path / "menu" / "kumanda.lnk"
    reg = FakeInstallerRegistry()
    shortcuts = []

    manifest = install_from_zip(
        zip_path,
        target,
        create_shortcut=True,
        shortcut_path=shortcut,
        registry=reg,
        shortcut_creator=lambda sc, exe: (sc.parent.mkdir(parents=True, exist_ok=True), sc.write_text("lnk"), shortcuts.append((sc, exe))),
    )

    assert manifest.files == ("_internal/lib.dll", "_internal/nested/data.txt", APP_EXE_NAME)
    assert (target / MANIFEST_NAME).is_file()
    assert (target / APP_EXE_NAME).read_bytes() == b"exe-bytes"
    assert shortcuts == [(shortcut, target.resolve() / APP_EXE_NAME)]
    assert reg.uninstall is not None
    assert reg.uninstall["InstallLocation"] == str(target.resolve())
    assert "--uninstall" in reg.uninstall["UninstallString"]


def test_upgrade_removes_stale_installed_files_only(tmp_path):
    target = tmp_path / "install"
    old_zip = _make_payload_zip(tmp_path / "v1", {APP_EXE_NAME: b"v1", "_internal/old.dll": b"old"})
    install_from_zip(old_zip, target, create_shortcut=False, write_registry=False)
    user_note = target / "my-notes.txt"
    user_note.write_text("keep me", encoding="utf-8")

    new_zip = _make_payload_zip(tmp_path / "v2", {APP_EXE_NAME: b"v2", "_internal/new.dll": b"new"})
    manifest = install_from_zip(new_zip, target, create_shortcut=False, write_registry=False)
    assert (target / APP_EXE_NAME).read_bytes() == b"v2"
    assert not (target / "_internal/old.dll").exists()
    assert (target / "_internal/new.dll").is_file()
    assert user_note.read_text(encoding="utf-8") == "keep me"
    assert "my-notes.txt" not in manifest.files


def test_zip_slip_is_rejected_without_writing_anything(tmp_path):
    bad_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../escape.txt", "nope")
    target = tmp_path / "install"
    with pytest.raises(InstallError):
        install_from_zip(bad_zip, target, create_shortcut=False, write_registry=False)
    assert not (tmp_path / "escape.txt").exists()
    assert not (target / MANIFEST_NAME).exists()


def test_uninstall_removes_only_manifest_files_and_keeps_user_data_by_default(tmp_path):
    zip_path = _make_payload_zip(
        tmp_path,
        {APP_EXE_NAME: b"exe", "_internal/lib.dll": b"dll"},
    )
    target = tmp_path / "install"
    data_dir = tmp_path / "user-data"
    data_dir.mkdir()
    (data_dir / "config.toml").write_text("allowed_roots = []\n", encoding="utf-8")
    shortcut = tmp_path / "kumanda.lnk"
    shortcut.write_text("lnk", encoding="utf-8")
    reg = FakeInstallerRegistry()
    reg.run_values[RUN_VALUE_NAME] = f'"{target.resolve() / APP_EXE_NAME}"'

    install_from_zip(
        zip_path,
        target,
        create_shortcut=True,
        shortcut_path=shortcut,
        registry=reg,
        shortcut_creator=lambda sc, exe: None,
    )
    user_file = target / "user-extra.txt"
    user_file.write_text("do not delete", encoding="utf-8")

    res = uninstall_from(target, remove_data=False, data_dir=data_dir, registry=reg, allow_defer=False)
    assert not (target / APP_EXE_NAME).exists()
    assert not (target / "_internal/lib.dll").exists()
    assert not (target / MANIFEST_NAME).exists()
    assert user_file.read_text(encoding="utf-8") == "do not delete"
    assert res.shortcut_removed and not shortcut.exists()
    assert res.registry_removed and reg.uninstall is None
    assert RUN_VALUE_NAME not in reg.run_values
    assert not res.data_removed and (data_dir / "config.toml").is_file()


def test_uninstall_with_remove_data_and_tampered_manifest_guard(tmp_path):
    zip_path = _make_payload_zip(tmp_path, {APP_EXE_NAME: b"exe"})
    target = tmp_path / "install"
    data_dir = tmp_path / "user-data"
    data_dir.mkdir()
    (data_dir / "config.toml").write_text("allowed_roots = []\n", encoding="utf-8")
    install_from_zip(zip_path, target, create_shortcut=False, write_registry=False)

    res = uninstall_from(target, remove_data=True, data_dir=data_dir, write_registry=False, allow_defer=False)
    assert res.data_removed and not data_dir.exists()
    assert not target.exists()

    # Tampered manifest trying to escape target_dir must be rejected before any deletion.
    outside = tmp_path / "outside.txt"
    outside.write_text("precious", encoding="utf-8")
    target.mkdir()
    (target / MANIFEST_NAME).write_text(
        json.dumps({"version": "0.1.0", "target_dir": str(target), "files": ["../outside.txt"], "dirs": []}),
        encoding="utf-8",
    )
    with pytest.raises(InstallError):
        uninstall_from(target, write_registry=False, allow_defer=False)
    assert outside.read_text(encoding="utf-8") == "precious"


def test_uninstall_missing_manifest_raises(tmp_path):
    with pytest.raises(InstallError, match=MANIFEST_NAME):
        load_manifest(tmp_path)


def test_cli_pack_install_silent_and_uninstall(tmp_path, monkeypatch):
    dist_src = tmp_path / "app_dist"
    dist_src.mkdir()
    (dist_src / APP_EXE_NAME).write_bytes(b"exe")
    payload = tmp_path / "payload.zip"
    assert installer.main(["--pack", str(dist_src), str(payload)]) == 0
    monkeypatch.setattr(installer, "_bundled_payload_zip", lambda: payload)

    target = tmp_path / "custom-target"
    data_dir = tmp_path / "custom-data"
    data_dir.mkdir()
    (data_dir / "keep.txt").write_text("ok", encoding="utf-8")

    assert installer.main(["--target", str(target), "--no-shortcuts", "--no-registry", "--silent"]) == 0
    assert (target / APP_EXE_NAME).is_file()
    assert (target / MANIFEST_NAME).is_file()

    assert installer.main([
        "--uninstall", "--target", str(target), "--data-dir", str(data_dir), "--no-registry", "--silent",
    ]) == 0
    assert not target.exists()
    assert (data_dir / "keep.txt").is_file()


@pytest.mark.skipif(os.name != "nt", reason="PowerShell cleanup")
def test_deferred_cleanup_really_deletes_the_files(tmp_path, monkeypatch):
    monkeypatch.setattr(installer.tempfile, "tempdir", str(tmp_path))
    app = tmp_path / "app"
    app.mkdir()
    locked, manifest, foreign = app / "kumanda.exe", app / "install-manifest.json", app / "benim.txt"
    for path in (locked, manifest):
        path.write_text("x")
    assert installer._schedule_deferred_cleanup([locked], manifest, [app])
    deadline = time.monotonic() + 30
    while app.exists() and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not app.exists()

    app.mkdir()
    for path in (locked, manifest, foreign):
        path.write_text("x")
    assert installer._schedule_deferred_cleanup([locked], manifest, [app])
    deadline = time.monotonic() + 30
    while (locked.exists() or manifest.exists()) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert [p.name for p in app.iterdir()] == ["benim.txt"]
