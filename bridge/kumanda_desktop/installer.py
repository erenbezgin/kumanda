"""Per-user Windows installer/uninstaller (stdlib only, no admin rights).

Installs from a bundled ``payload.zip`` into ``%LOCALAPPDATA%\\Programs\\kumanda``
(overridable via ``--target``), creates a Start menu shortcut (unless
``--no-shortcuts``), writes an HKCU Uninstall registry entry, and records an
``install-manifest.json`` so uninstall removes only files it installed.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from . import __version__

APP_NAME = "kumanda"
APP_EXE_NAME = "kumanda.exe"
MANIFEST_NAME = "install-manifest.json"
SHORTCUT_FILE_NAME = "kumanda.lnk"
UNINSTALL_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\kumanda"
RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "kumanda-desktop"
PAYLOAD_ZIP_NAME = "payload.zip"


class InstallError(RuntimeError):
    """Raised when installation or uninstallation cannot proceed safely."""


@dataclass(frozen=True)
class InstallManifest:
    version: str
    target_dir: str
    files: tuple[str, ...]
    dirs: tuple[str, ...]
    shortcut_path: str | None = None
    installed_at: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "target_dir": self.target_dir,
            "files": list(self.files),
            "dirs": list(self.dirs),
            "shortcut_path": self.shortcut_path,
            "installed_at": self.installed_at,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> InstallManifest:
        files_raw = data.get("files")
        dirs_raw = data.get("dirs", [])
        if not isinstance(files_raw, list) or not all(isinstance(f, str) for f in files_raw):
            raise InstallError("install-manifest.json içindeki dosya listesi geçersiz.")
        if not isinstance(dirs_raw, list) or not all(isinstance(d, str) for d in dirs_raw):
            raise InstallError("install-manifest.json içindeki klasör listesi geçersiz.")
        shortcut = data.get("shortcut_path")
        if shortcut is not None and not isinstance(shortcut, str):
            shortcut = None
        return cls(
            version=str(data.get("version") or ""),
            target_dir=str(data.get("target_dir") or ""),
            files=tuple(files_raw),
            dirs=tuple(dirs_raw),
            shortcut_path=shortcut,
            installed_at=str(data.get("installed_at") or ""),
        )


@dataclass(frozen=True)
class UninstallResult:
    removed_files: tuple[str, ...]
    locked_files: tuple[str, ...]
    removed_dirs: tuple[str, ...]
    shortcut_removed: bool
    registry_removed: bool
    data_removed: bool
    deferred_cleanup: bool


class InstallerRegistry(Protocol):
    def write_uninstall(self, values: Mapping[str, str | int]) -> None: ...
    def read_install_location(self) -> str | None: ...
    def delete_uninstall(self) -> bool: ...
    def read_run_value(self, name: str) -> str | None: ...
    def delete_run_value(self, name: str) -> bool: ...


class WinregInstallerRegistry:
    """Writes per-user HKCU Uninstall entries (never HKLM, no admin rights)."""

    def write_uninstall(self, values: Mapping[str, str | int]) -> None:
        if os.name != "nt":
            return
        import winreg

        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, UNINSTALL_KEY_PATH, 0, winreg.KEY_SET_VALUE
        ) as key:
            for name, val in values.items():
                if isinstance(val, int):
                    winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, val)
                else:
                    winreg.SetValueEx(key, name, 0, winreg.REG_SZ, val)

    def read_install_location(self) -> str | None:
        if os.name != "nt":
            return None
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, UNINSTALL_KEY_PATH, 0, winreg.KEY_READ
            ) as key:
                value, _kind = winreg.QueryValueEx(key, "InstallLocation")
        except FileNotFoundError:
            return None
        return value if isinstance(value, str) else None

    def delete_uninstall(self) -> bool:
        if os.name != "nt":
            return False
        import winreg

        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY_PATH)
        except FileNotFoundError:
            return False
        return True

    def read_run_value(self, name: str) -> str | None:
        if os.name != "nt":
            return None
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
                value, _kind = winreg.QueryValueEx(key, name)
        except FileNotFoundError:
            return None
        return value if isinstance(value, str) else None

    def delete_run_value(self, name: str) -> bool:
        if os.name != "nt":
            return False
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE
            ) as key:
                winreg.DeleteValue(key, name)
        except FileNotFoundError:
            return False
        return True


def _local_appdata(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    return Path(env["LOCALAPPDATA"]) if env.get("LOCALAPPDATA") else Path.home() / "AppData" / "Local"


def _roaming_appdata(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    return Path(env["APPDATA"]) if env.get("APPDATA") else Path.home() / "AppData" / "Roaming"


def default_target_dir(env: Mapping[str, str] | None = None) -> Path:
    return _local_appdata(env) / "Programs" / APP_NAME


def default_data_dir(env: Mapping[str, str] | None = None) -> Path:
    return _local_appdata(env) / APP_NAME


def default_shortcut_path(env: Mapping[str, str] | None = None) -> Path:
    return (
        _roaming_appdata(env)
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / SHORTCUT_FILE_NAME
    )


def safe_relative_path(raw: str) -> str:
    """Validate and normalize an archive/manifest entry to a safe relative POSIX path."""
    if not raw or "\x00" in raw:
        raise InstallError(f"Geçersiz dosya yolu: {raw!r}")
    if raw.startswith(("/", "\\")):
        raise InstallError(f"Mutlak yol kabul edilmez: {raw!r}")
    drive, _rest = os.path.splitdrive(raw)
    if drive:
        raise InstallError(f"Sürücü harfli yol kabul edilmez: {raw!r}")
    parts = [p for p in raw.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts:
        raise InstallError(f"Boş göreli yol: {raw!r}")
    if any(p == ".." for p in parts):
        raise InstallError(f"Üst klasöre kaçan yol kabul edilmez: {raw!r}")
    return "/".join(parts)


def _resolve_under(base_real: str, rel_posix: str) -> Path:
    dest = Path(base_real, *rel_posix.split("/"))
    dest_real = os.path.normcase(os.path.realpath(dest))
    root_norm = os.path.normcase(base_real)
    try:
        inside = os.path.commonpath([root_norm, dest_real]) == root_norm
    except ValueError:
        inside = False
    if not inside or dest_real == root_norm:
        raise InstallError(f"Kurulum klasörü dışına çıkan yol reddedildi: {rel_posix!r}")
    return dest


def _norm_dir(path: str | os.PathLike[str]) -> str:
    return os.path.normcase(os.path.realpath(os.fspath(path)))


def _is_safe_to_delete_dir(path: Path, env: Mapping[str, str] | None = None) -> bool:
    """Guardrail so ``--remove-data`` can never erase a root or system folder."""
    eff_env = os.environ if env is None else env
    real = os.path.realpath(path)
    _drive, tail = os.path.splitdrive(real)
    if not tail.strip("\\/"):
        return False
    norm = os.path.normcase(real)
    protected: list[str] = [str(Path.home())]
    for var in ("USERPROFILE", "LOCALAPPDATA", "APPDATA", "SystemRoot", "WINDIR", "ProgramFiles",
                "ProgramFiles(x86)", "ProgramW6432", "TEMP", "TMP"):
        if eff_env.get(var):
            protected.append(eff_env[var])
    for base in protected:
        base_n = os.path.normcase(os.path.realpath(base))
        if norm == base_n:
            return False
    for sys_var in ("SystemRoot", "WINDIR", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        if eff_env.get(sys_var):
            base_n = os.path.normcase(os.path.realpath(eff_env[sys_var]))
            try:
                if os.path.commonpath([base_n, norm]) == base_n:
                    return False
            except ValueError:
                pass
    return True


def _parent_dirs(rel_files: list[str]) -> list[str]:
    dirs: set[str] = set()
    for rel in rel_files:
        parts = rel.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            dirs.add("/".join(parts[:i]))
    return sorted(dirs, key=lambda p: (-p.count("/"), p))


def _create_shortcut_windows(shortcut_path: Path, target_exe: Path) -> None:
    """Create a per-user Start menu ``.lnk`` via built-in PowerShell + WScript.Shell."""
    if os.name != "nt":
        return
    shortcut_path.parent.mkdir(parents=True, exist_ok=True)
    # Pass all strings through env vars so paths with quotes/spaces/$ cannot inject code.
    script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        "$sc = $ws.CreateShortcut($env:KUMANDA_SC_PATH); "
        "$sc.TargetPath = $env:KUMANDA_SC_TARGET; "
        "$sc.WorkingDirectory = $env:KUMANDA_SC_WORKDIR; "
        "$sc.Description = $env:KUMANDA_SC_DESC; "
        "$sc.IconLocation = $env:KUMANDA_SC_ICON; "
        "$sc.Save()"
    )
    env = os.environ.copy()
    env.update(
        {
            "KUMANDA_SC_PATH": str(shortcut_path),
            "KUMANDA_SC_TARGET": str(target_exe),
            "KUMANDA_SC_WORKDIR": str(target_exe.parent),
            "KUMANDA_SC_DESC": "kumanda köprüsü ve sistem tepsisi uygulaması",
            "KUMANDA_SC_ICON": f"{target_exe},0",
        }
    )
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    done = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        env=env,
        stdin=subprocess.DEVNULL,
        creationflags=flags,
        check=False,
    )
    if done.returncode != 0:
        raise InstallError(f"Başlat menüsü kısayolu oluşturulamadı: {(done.stderr or done.stdout).strip()}")


def build_uninstall_values(target_dir: Path, *, total_bytes: int, version: str = __version__) -> dict[str, str | int]:
    """Build registry values for ``HKCU\\...\\Uninstall\\kumanda``."""
    exe = target_dir / APP_EXE_NAME
    return {
        "DisplayName": APP_NAME,
        "DisplayVersion": version,
        "Publisher": APP_NAME,
        "InstallLocation": str(target_dir),
        "DisplayIcon": f"{exe},0",
        "UninstallString": f'"{exe}" --uninstall',
        "QuietUninstallString": f'"{exe}" --uninstall --silent',
        "NoModify": 1,
        "NoRepair": 1,
        "EstimatedSize": max(1, total_bytes // 1024),
    }


def load_manifest(target_dir: Path) -> InstallManifest:
    manifest_path = target_dir / MANIFEST_NAME
    if not manifest_path.is_file():
        raise InstallError(
            f"Bu klasörde {MANIFEST_NAME} bulunamadı; yalnızca kurulumun eklediği dosyalar kaldırılabilir."
        )
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise InstallError(f"{MANIFEST_NAME} okunamadı: {e}") from e
    if not isinstance(raw, Mapping):
        raise InstallError(f"{MANIFEST_NAME} geçersiz biçimde.")
    return InstallManifest.from_json(raw)


def _save_manifest(target_dir: Path, manifest: InstallManifest) -> None:
    path = target_dir / MANIFEST_NAME
    fd, tmp_name = tempfile.mkstemp(prefix=f".{MANIFEST_NAME}.", suffix=".tmp", dir=target_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(manifest.to_json(), f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def pack_payload(source_dir: Path, out_zip: Path) -> int:
    """Create a deterministic ``payload.zip`` from a built PyInstaller ``onedir`` folder."""
    if not source_dir.is_dir():
        raise InstallError(f"Paketlenecek klasör bulunamadı: {source_dir}")
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in sorted(source_dir.rglob("*")):
            if item.is_dir():
                continue
            rel = item.relative_to(source_dir).as_posix()
            zf.write(item, arcname=rel)
            count += 1
    if count == 0:
        raise InstallError(f"Paketlenecek dosya yok: {source_dir}")
    return count


def install_from_zip(
    zip_path: Path,
    target_dir: Path,
    *,
    create_shortcut: bool = True,
    write_registry: bool = True,
    shortcut_path: Path | None = None,
    registry: InstallerRegistry | None = None,
    shortcut_creator: Callable[[Path, Path], None] | None = None,
    version: str = __version__,
) -> InstallManifest:
    """Extract ``zip_path`` into ``target_dir`` and record the exact install manifest."""
    if not zip_path.is_file():
        raise InstallError(f"Kurulum paketi bulunamadı: {zip_path}")
    target_dir = target_dir.resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    target_real = os.path.realpath(target_dir)

    previous_files: set[str] = set()
    if (target_dir / MANIFEST_NAME).is_file():
        try:
            previous_files = {safe_relative_path(f) for f in load_manifest(target_dir).files}
        except InstallError:
            previous_files = set()

    installed_files: list[str] = []
    total_bytes = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        # Validate every entry before writing anything.
        entries: list[tuple[zipfile.ZipInfo, str, Path]] = []
        for info in zf.infolist():
            if info.is_dir():
                continue
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise InstallError(f"Kurulum arşivinde sembolik bağ reddedildi: {info.filename!r}")
            rel = safe_relative_path(info.filename)
            dest = _resolve_under(target_real, rel)
            entries.append((info, rel, dest))
        if not entries:
            raise InstallError("Kurulum paketi boş.")

        for info, rel, dest in entries:
            dest.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=".kumanda-inst-", suffix=".tmp", dir=dest.parent)
            try:
                with zf.open(info, "r") as src, os.fdopen(fd, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                os.replace(tmp_name, dest)
            except BaseException:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
            installed_files.append(rel)
            total_bytes += info.file_size

    unique_files = sorted(dict.fromkeys(installed_files))
    # On upgrade, remove stale files that the previous install placed (and nothing else).
    new_set = set(unique_files)
    for stale in sorted(previous_files - new_set):
        try:
            _resolve_under(target_real, stale).unlink(missing_ok=True)
        except OSError:
            pass

    dirs = _parent_dirs(unique_files)
    shortcut_used: str | None = None
    if create_shortcut:
        sc_path = shortcut_path or default_shortcut_path()
        creator = shortcut_creator or _create_shortcut_windows
        creator(sc_path, target_dir / APP_EXE_NAME)
        shortcut_used = str(sc_path)

    manifest = InstallManifest(
        version=version,
        target_dir=str(target_dir),
        files=tuple(unique_files),
        dirs=tuple(dirs),
        shortcut_path=shortcut_used,
        installed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    _save_manifest(target_dir, manifest)

    if write_registry:
        reg = registry or WinregInstallerRegistry()
        reg.write_uninstall(build_uninstall_values(target_dir, total_bytes=total_bytes, version=version))

    return manifest


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _schedule_deferred_cleanup(locked_files: list[Path], manifest_path: Path, dirs: list[Path]) -> bool:
    """Delete locked self-owned files after the running ``kumanda.exe`` exits.

    Only deletes exact literal file paths from the manifest and calls non-recursive
    removal on empty manifest directories.
    """
    if os.name != "nt":
        return False
    file_literals = ", ".join(_ps_quote(str(p)) for p in [*locked_files, manifest_path])
    dir_literals = ", ".join(_ps_quote(str(p)) for p in dirs)
    script = (
        "Start-Sleep -Seconds 2\n"
        f"$files = @({file_literals})\n"
        "foreach ($f in $files) {\n"
        "  if (Test-Path -LiteralPath $f -PathType Leaf) {\n"
        "    Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue\n"
        "  }\n"
        "}\n"
        f"$dirs = @({dir_literals})\n"
        "foreach ($d in $dirs) {\n"
        "  if ((Test-Path -LiteralPath $d -PathType Container) -and "
        "(-not (Get-ChildItem -LiteralPath $d -Force -ErrorAction SilentlyContinue))) {\n"
        "    Remove-Item -LiteralPath $d -Force -ErrorAction SilentlyContinue\n"
        "  }\n"
        "}\n"
        "Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force -ErrorAction SilentlyContinue\n"
    )
    fd, script_path = tempfile.mkstemp(prefix="kumanda-cleanup-", suffix=".ps1")
    with os.fdopen(fd, "w", encoding="utf-8-sig") as f:
        f.write(script)
    # Not together with DETACHED_PROCESS: PowerShell then exits with 0 without running the script.
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-WindowStyle",
                "Hidden",
                "-File",
                script_path,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            close_fds=True,
        )
        return True
    except OSError:
        try:
            os.unlink(script_path)
        except OSError:
            pass
        return False


def uninstall_from(
    target_dir: Path,
    *,
    remove_data: bool = False,
    data_dir: Path | None = None,
    write_registry: bool = True,
    registry: InstallerRegistry | None = None,
    allow_defer: bool = True,
    env: Mapping[str, str] | None = None,
) -> UninstallResult:
    """Remove only files installed by ``install_from_zip`` (and keep data by default)."""
    target_dir = target_dir.resolve()
    target_real = os.path.realpath(target_dir)
    manifest = load_manifest(target_dir)

    # Validate every manifest path up front so a tampered manifest cannot escape target_dir.
    validated_files = [(rel, _resolve_under(target_real, safe_relative_path(rel))) for rel in manifest.files]
    validated_dirs = sorted(
        [_resolve_under(target_real, safe_relative_path(d)) for d in manifest.dirs],
        key=lambda p: len(p.parts),
        reverse=True,
    )

    removed_files: list[str] = []
    locked_files: list[Path] = []
    locked_rels: list[str] = []
    for rel, path in validated_files:
        if not path.exists() and not path.is_symlink():
            continue
        try:
            path.unlink()
            removed_files.append(rel)
        except OSError:
            locked_files.append(path)
            locked_rels.append(rel)

    shortcut_removed = False
    if manifest.shortcut_path:
        sc = Path(manifest.shortcut_path)
        if sc.suffix.lower() == ".lnk" and sc.is_file():
            try:
                sc.unlink()
                shortcut_removed = True
            except OSError:
                pass

    registry_removed = False
    if write_registry:
        reg = registry or WinregInstallerRegistry()
        installed_loc = reg.read_install_location()
        if installed_loc and _norm_dir(installed_loc) == _norm_dir(target_dir):
            registry_removed = reg.delete_uninstall()
        run_val = reg.read_run_value(RUN_VALUE_NAME)
        exe_str = str(target_dir / APP_EXE_NAME).casefold()
        if run_val and exe_str in run_val.casefold():
            reg.delete_run_value(RUN_VALUE_NAME)

    manifest_path = target_dir / MANIFEST_NAME
    removed_dirs: list[str] = []
    deferred = False
    if locked_files and allow_defer:
        deferred = _schedule_deferred_cleanup(locked_files, manifest_path, [*validated_dirs, target_dir])
    else:
        try:
            manifest_path.unlink(missing_ok=True)
        except OSError:
            pass
        for folder in validated_dirs:
            try:
                folder.rmdir()  # only removes empty directories
                removed_dirs.append(folder.relative_to(target_dir).as_posix())
            except OSError:
                pass
        try:
            target_dir.rmdir()
        except OSError:
            pass

    data_removed = False
    if remove_data:
        eff_data = (data_dir or default_data_dir(env)).resolve()
        if eff_data.is_dir() and _is_safe_to_delete_dir(eff_data, env):
            shutil.rmtree(eff_data)
            data_removed = True

    return UninstallResult(
        removed_files=tuple(removed_files),
        locked_files=tuple(locked_rels),
        removed_dirs=tuple(removed_dirs),
        shortcut_removed=shortcut_removed,
        registry_removed=registry_removed,
        data_removed=data_removed,
        deferred_cleanup=deferred,
    )


def _bundled_payload_zip() -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent / "packaging" / "build"))
    return base / PAYLOAD_ZIP_NAME


def _gui_message(kind: str, title: str, text: str) -> bool:
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.withdraw()
    try:
        if kind == "ask":
            return messagebox.askyesno(title, text, default="no", parent=root)
        if kind == "error":
            messagebox.showerror(title, text, parent=root)
            return False
        messagebox.showinfo(title, text, parent=root)
        return True
    finally:
        root.destroy()


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="kumanda-setup", description="kumanda kurulum aracı.")
    parser.add_argument("--target", type=Path, help="Kurulum klasörü (varsayılan: %%LOCALAPPDATA%%\\Programs\\kumanda)")
    parser.add_argument("--no-shortcuts", action="store_true", help="Başlat menüsü kısayolu oluşturma")
    parser.add_argument("--no-registry", action="store_true", help="Kaldırma kayıt defteri girdisini yazma")
    parser.add_argument("--silent", action="store_true", help="Etkileşimsiz (sessiz) çalıştır")
    parser.add_argument("--uninstall", action="store_true", help="Kurulu uygulamayı kaldır")
    parser.add_argument("--remove-data", action="store_true", help="Kaldırırken kullanıcı verilerini de sil")
    parser.add_argument("--data-dir", type=Path, help="Veri klasörü (varsayılan: %%LOCALAPPDATA%%\\kumanda)")
    parser.add_argument("--pack", nargs=2, metavar=("SRC_DIR", "OUT_ZIP"), help="Build yardımcısı: payload.zip oluştur")
    return parser.parse_args(argv)


def _infer_target_for_uninstall(explicit: Path | None) -> Path:
    if explicit is not None:
        return explicit
    exe_dir = Path(sys.executable).resolve().parent
    if (exe_dir / MANIFEST_NAME).is_file():
        return exe_dir
    return default_target_dir()


def _out(msg: str) -> None:
    if sys.stdout is not None:
        print(msg, flush=True)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.pack is not None:
        src, out_zip = Path(args.pack[0]), Path(args.pack[1])
        try:
            count = pack_payload(src, out_zip)
            _out(f"payload.zip oluşturuldu: {out_zip} ({count} dosya)")
            return 0
        except (InstallError, OSError) as e:
            _out(f"Hata: {e}")
            return 1

    try:
        if args.uninstall:
            target = _infer_target_for_uninstall(args.target)
            remove_data = args.remove_data
            if not args.silent and not remove_data:
                data_path = args.data_dir or default_data_dir()
                if not _gui_message(
                    "ask",
                    "kumanda — Kaldır",
                    f"kumanda şuradan kaldırılacak:\n{target}\n\nDevam edilsin mi?",
                ):
                    return 0
                remove_data = _gui_message(
                    "ask",
                    "kumanda — Kullanıcı verileri",
                    f"Ayarlarınız ve oturum geçmişiniz de ({data_path}) silinsin mi?\n\n"
                    "Hayır seçerseniz verileriniz korunur.",
                )
            res = uninstall_from(
                target,
                remove_data=remove_data,
                data_dir=args.data_dir,
                write_registry=not args.no_registry,
            )
            msg = f"kumanda kaldırıldı ({len(res.removed_files)} dosya silindi)."
            if res.deferred_cleanup:
                msg += " Kullanımdaki dosyalar çıkıştan birkaç saniye sonra temizlenecek."
            if res.data_removed:
                msg += " Kullanıcı verileri silindi."
            else:
                msg += " Kullanıcı verileri korundu."
            _out(msg)
            if not args.silent:
                _gui_message("info", "kumanda — Kaldırıldı", msg)
            return 0

        target = args.target or default_target_dir()
        if not args.silent:
            proceed = _gui_message(
                "ask",
                "kumanda — Kurulum",
                f"kumanda yönetici izni olmadan şu klasöre kurulacak:\n{target}\n\nKurulum başlasın mı?",
            )
            if not proceed:
                return 0
        manifest = install_from_zip(
            _bundled_payload_zip(),
            target,
            create_shortcut=not args.no_shortcuts,
            write_registry=not args.no_registry,
        )
        msg = f"kumanda kuruldu: {manifest.target_dir} ({len(manifest.files)} dosya)."
        _out(msg)
        if not args.silent:
            _gui_message("info", "kumanda — Kurulum tamamlandı", msg)
        return 0
    except (InstallError, OSError, zipfile.BadZipFile) as e:
        err = f"İşlem başarısız: {e}"
        _out(err)
        if not args.silent:
            _gui_message("error", "kumanda — Hata", err)
        return 1


if __name__ == "__main__":
    sys.exit(main())
