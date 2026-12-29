"""Main controller: keeps all tkinter work on one thread fed via a queue."""

from __future__ import annotations

import argparse
import json
import logging
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from collections.abc import Callable, Sequence
from pathlib import Path
from tkinter import messagebox
from typing import Any

from kumanda_bridge import switch_admin, switches
from kumanda_bridge.config import Config, ConfigError, load_config
from kumanda_bridge.security import mask_token, pairing_url, read_token
from kumanda_bridge.tailscale import TailscaleCli, TailscaleError, check_ready, find_tailscale

from .commands import build_autostart_command, build_doctor_command
from .paths import DesktopPaths, is_frozen, resolve_paths
from .qr_window import QrWindow
from .runner import BridgeRunner
from .settings import ensure_config
from .state import DesktopPrefs, StateSnapshot, load_prefs, save_prefs
from .tray import TrayController
from .win32 import DesktopAutostart, SingleInstanceGuard, SleepInhibitor
from .windows import DoctorWindow, FoldersWindow, StatusWindow

log = logging.getLogger("kumanda_desktop")

_LOG_MAX_BYTES = 5 * 1024 * 1024
_UI_POLL_MS = 100
_SWITCH_POLL_MS = 2000


class _TokenMaskFilter(logging.Filter):
    """Defense in depth: ensure no token-shaped URL value ever reaches the log file."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            formatted = record.getMessage()
            masked = mask_token(formatted)
            if masked != formatted:
                record.msg = masked
                record.args = ()
        except Exception:
            pass
        return True


def _configure_logging(log_path: Path) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if log_path.stat().st_size > _LOG_MAX_BYTES:
            os.replace(log_path, log_path.with_name(log_path.name + ".1"))
    except OSError:
        pass
    handler = logging.FileHandler(log_path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"))
    handler.addFilter(_TokenMaskFilter())
    root_log = logging.getLogger()
    root_log.setLevel(logging.INFO)
    root_log.addHandler(handler)


def parse_doctor_output(stdout: str, stderr: str, returncode: int) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Parse JSON list emitted by ``kumanda_bridge doctor --json``."""
    raw = stdout.strip()
    if raw:
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if isinstance(data, list):
            items = [entry for entry in data if isinstance(entry, dict)]
            return items, None
    err_text = mask_token((stderr or stdout).strip())
    if returncode != 0 and err_text:
        return None, f"doctor çıkışı (kod {returncode}): {err_text}"
    return None, "doctor geçerli bir JSON listesi döndürmedi."


def _run_doctor_command(config_path: Path, *, tailscale: bool) -> tuple[list[dict[str, Any]] | None, str | None]:
    cmd = build_doctor_command(config_path, tailscale=tailscale)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        done = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            stdin=subprocess.DEVNULL,
            creationflags=flags,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, "Tanı komutu 30 saniye içinde tamamlanmadı."
    except OSError as e:
        return None, f"Tanı komutu çalıştırılamadı: {e}"
    return parse_doctor_output(done.stdout or "", done.stderr or "", done.returncode)


class DesktopApp:
    """Owns the Tk root, UI queue, tray icon, bridge supervisor, and OS toggles."""

    def __init__(self, paths: DesktopPaths):
        self._paths = paths
        self._prefs_lock = threading.Lock()
        self._prefs: DesktopPrefs = load_prefs(paths.prefs_path)
        self._ui_queue: queue.Queue[Callable[[], None]] = queue.Queue()
        self._root: tk.Tk | None = None
        self._closing = False
        self._legacy_prompted = False

        self._sleep = SleepInhibitor()
        self._autostart = DesktopAutostart()
        self._runner = BridgeRunner(
            config_loader=self._load_config,
            prefs_provider=self._get_prefs,
            on_state=lambda snap: self._post_ui(lambda: self._on_bridge_state(snap)),
        )
        self._tray = TrayController(
            lambda action: self._post_ui(lambda: self._handle_action(action)),
            is_autostart_enabled=self._autostart.is_enabled,
            read_switches=self._read_switches,
        )
        self._shown_switches = switches.Switches()
        self._status_win: StatusWindow | None = None
        self._folders_win: FoldersWindow | None = None
        self._qr_win: QrWindow | None = None
        self._terminal_qr_win: QrWindow | None = None
        self._doctor_win: DoctorWindow | None = None

    def _load_config(self) -> Config:
        ensure_config(self._paths.config_path, self._paths.example_config_path)
        return load_config(self._paths.config_path)

    def _get_prefs(self) -> DesktopPrefs:
        with self._prefs_lock:
            return self._prefs

    def _set_prefs(self, prefs: DesktopPrefs) -> None:
        with self._prefs_lock:
            self._prefs = prefs
        try:
            save_prefs(self._paths.prefs_path, prefs)
        except OSError as e:
            log.warning("Tercihler kaydedilemedi: %s", e)

    def _post_ui(self, fn: Callable[[], None]) -> None:
        self._ui_queue.put(fn)

    def run(self) -> int:
        guard = SingleInstanceGuard()
        if not guard.acquired:
            tmp_root = tk.Tk()
            tmp_root.withdraw()
            messagebox.showinfo(
                "kumanda",
                "kumanda zaten çalışıyor. Sistem tepsisindeki simgeyi kontrol edin.",
                parent=tmp_root,
            )
            tmp_root.destroy()
            return 0

        try:
            ensure_config(self._paths.config_path, self._paths.example_config_path)
        except OSError as e:
            log.error("config.toml oluşturulamadı: %s", e)

        root = tk.Tk()
        root.withdraw()
        self._root = root

        self._status_win = StatusWindow(
            root,
            on_start=self._runner.request_start,
            on_stop=self._runner.request_stop,
            get_details=self._status_details,
        )
        self._folders_win = FoldersWindow(
            root,
            config_path=self._paths.config_path,
            is_bridge_running=lambda: self._runner.snapshot.pid is not None,
            on_saved=self._on_folders_saved,
        )
        self._qr_win = QrWindow(
            root,
            fetch_pairing=self._fetch_pairing_url,
            post_ui=self._post_ui,
        )
        self._terminal_qr_win = QrWindow(
            root,
            fetch_pairing=self._fetch_terminal_qr,
            post_ui=self._post_ui,
            title="kumanda — Terminal anahtarı",
            intro="Uygulamada Terminal ekranını açıp bu QR kodu okutun.\n"
            "Terminal anahtarını içerir; kimseyle paylaşmayın.",
            describe=lambda _payload: "Terminal anahtarı (gizli)",
        )
        self._doctor_win = DoctorWindow(root, on_run=self._start_doctor)

        # Sleep prevention defaults to False; apply on the persistent UI thread.
        prefs = self._get_prefs()
        if prefs.prevent_sleep:
            if not self._sleep.set_enabled(True):
                prefs = DesktopPrefs(tailscale_enabled=prefs.tailscale_enabled, prevent_sleep=False)
                self._set_prefs(prefs)

        self._tray.update(
            self._runner.snapshot,
            tailscale_enabled=prefs.tailscale_enabled,
            prevent_sleep=prefs.prevent_sleep,
        )
        self._tray.start()
        self._runner.request_start()

        root.after(_UI_POLL_MS, self._poll_queue)
        root.after(_SWITCH_POLL_MS, self._poll_switches)
        try:
            root.mainloop()
        finally:
            self._sleep.close()
            guard.close()
        return 0

    def _poll_queue(self) -> None:
        if self._closing or self._root is None:
            return
        while True:
            try:
                fn = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:
                log.exception("UI işlemi sırasında beklenmedik hata")
        if not self._closing and self._root is not None:
            self._root.after(_UI_POLL_MS, self._poll_queue)

    def _poll_switches(self) -> None:
        """The CLI can change a switch too; keep the menu and the tooltip honest."""
        if self._closing or self._root is None:
            return
        current = self._read_switches()
        if current != self._shown_switches:
            self._shown_switches = current
            self._tray.update()
        self._root.after(_SWITCH_POLL_MS, self._poll_switches)

    def _on_bridge_state(self, snap: StateSnapshot) -> None:
        prefs = self._get_prefs()
        self._tray.update(
            snap,
            tailscale_enabled=prefs.tailscale_enabled,
            prevent_sleep=prefs.prevent_sleep,
        )
        if self._status_win is not None:
            self._status_win.refresh()
        if snap.external_bridge and not self._legacy_prompted:
            self._check_legacy_task_async()

    def _handle_action(self, action: str) -> None:
        if self._closing:
            return
        if action == "status" and self._status_win is not None:
            self._status_win.show()
        elif action == "start":
            self._runner.request_start()
        elif action == "stop":
            self._runner.request_stop()
        elif action == "qr" and self._qr_win is not None:
            self._qr_win.show()
        elif action == "folders" and self._folders_win is not None:
            self._folders_win.show()
        elif action == "toggle_tailscale":
            self._toggle_tailscale()
        elif action == "toggle_autostart":
            self._toggle_autostart()
        elif action == "toggle_sleep":
            self._toggle_sleep()
        elif action == "toggle_files_write":
            self._toggle_switch(switch_admin.FILES_WRITE, "Telefondan dosya yazma")
        elif action == "toggle_terminal":
            self._toggle_switch(switch_admin.TERMINAL, "Telefondan terminal")
        elif action == "terminal_qr" and self._terminal_qr_win is not None:
            self._terminal_qr_win.show()
        elif action == "doctor" and self._doctor_win is not None:
            self._doctor_win.show()
        elif action == "quit":
            self._quit()

    def _status_details(self) -> tuple[StateSnapshot, dict[str, str]]:
        snap = self._runner.snapshot
        prefs = self._get_prefs()
        info: dict[str, str] = {}
        try:
            cfg = load_config(self._paths.config_path)
            info["Adres"] = f"http://{cfg.host}:{cfg.port}/"
            info["İzinli klasör sayısı"] = str(len(cfg.allowed_roots))
        except ConfigError as e:
            info["Ayarlar"] = f"Geçersiz ({e})"
        info["Tailscale"] = "Açık" if prefs.tailscale_enabled else "Kapalı"
        info["Uykuyu engelle"] = "Açık" if prefs.prevent_sleep else "Kapalı"
        if snap.pid is not None:
            info["Köprü PID"] = str(snap.pid)
        elif snap.external_bridge:
            info["Köprü"] = "Dışarıdan çalışıyor (bu uygulama kapatmaz)"
        if snap.restart_attempt:
            info["Yeniden başlatma denemesi"] = str(snap.restart_attempt)
        info["Ayar dosyası"] = str(self._paths.config_path)
        return snap, info

    def _on_folders_saved(self, should_restart: bool) -> None:
        if should_restart:
            self._runner.request_restart()
        elif self._status_win is not None:
            self._status_win.refresh()

    def _fetch_pairing_url(self) -> tuple[str | None, str | None]:
        """Read token directly in-process and build the QR URL without logging it."""
        try:
            config = self._load_config()
        except ConfigError as e:
            return None, f"Ayarlar okunamadı: {e}"
        token = read_token(config.data_dir)
        if not token:
            return None, "Henüz erişim anahtarı oluşturulmamış. Önce köprüyü başlatın."
        prefs = self._get_prefs()
        tailscale_url: str | None = None
        notice: str | None = None
        if prefs.tailscale_enabled:
            try:
                status = TailscaleCli(find_tailscale(config.tailscale_cli_path)).status()
                check_ready(status)
                port = "" if config.tailscale_https_port == 443 else f":{config.tailscale_https_port}"
                tailscale_url = f"https://{status.dns_name}{port}/"
            except TailscaleError as e:
                notice = f"Tailscale adresi alınamadı; QR yalnızca yerel adresi içeriyor.\n{e}"
        return pairing_url(config.host, config.port, token, tailscale_url=tailscale_url), notice

    def _data_dir(self) -> Path:
        return self._load_config().data_dir

    def _read_switches(self) -> switches.Switches:
        try:
            return switches.load(self._data_dir())
        except (ConfigError, OSError):
            return switches.Switches()

    def _fetch_terminal_qr(self) -> tuple[str | None, str | None]:
        key = switches.read_terminal_key(self._data_dir())
        if key is None:
            return None, "Terminal anahtarı yok. 'Telefondan terminal'i kapatıp yeniden açın."
        return switches.terminal_qr_payload(key), None

    def _toggle_switch(self, target: str, title: str) -> None:
        current = self._read_switches()
        enabled = current.terminal if target == switch_admin.TERMINAL else current.files_write
        try:
            if enabled:
                switch_admin.turn_off(self._data_dir(), target, by="desktop")
            else:
                agreed = messagebox.askyesno(
                    title, f"{switch_admin.WARNINGS[target]}\n\nAçılsın mı?", icon="warning", default="no",
                    parent=self._root,
                )
                if not agreed:
                    return
                switch_admin.turn_on(self._data_dir(), target, by="desktop")
                if target == switch_admin.TERMINAL and self._terminal_qr_win is not None:
                    self._terminal_qr_win.show()
        except (ConfigError, OSError) as e:
            messagebox.showerror(title, f"Ayar değiştirilemedi: {e}", parent=self._root)
        finally:
            self._shown_switches = self._read_switches()
            self._tray.update()

    def _toggle_tailscale(self) -> None:
        cur = self._get_prefs()
        updated = DesktopPrefs(tailscale_enabled=not cur.tailscale_enabled, prevent_sleep=cur.prevent_sleep)
        self._set_prefs(updated)
        self._tray.update(tailscale_enabled=updated.tailscale_enabled)
        snap = self._runner.snapshot
        if snap.pid is not None and not snap.external_bridge:
            self._runner.request_restart()
        if self._status_win is not None:
            self._status_win.refresh()

    def _toggle_sleep(self) -> None:
        cur = self._get_prefs()
        target = not cur.prevent_sleep
        if not self._sleep.set_enabled(target):
            messagebox.showwarning(
                "Uykuyu engelle",
                "Uyku engelleme ayarı bu sistemde değiştirilemedi.",
                parent=self._root,
            )
            return
        updated = DesktopPrefs(tailscale_enabled=cur.tailscale_enabled, prevent_sleep=target)
        self._set_prefs(updated)
        self._tray.update(prevent_sleep=updated.prevent_sleep)
        if self._status_win is not None:
            self._status_win.refresh()

    def _toggle_autostart(self) -> None:
        if os.name != "nt":
            messagebox.showinfo(
                "Windows açılınca başlat",
                "Bu özellik yalnızca Windows'ta kullanılabilir.",
                parent=self._root,
            )
            return
        try:
            if self._autostart.is_enabled():
                self._autostart.disable()
            else:
                cfg_arg = None if is_frozen() else self._paths.config_path
                cmd = build_autostart_command(config_path=cfg_arg)
                self._autostart.enable(cmd)
                self._legacy_prompted = False
                self._check_legacy_task_async()
        except OSError as e:
            messagebox.showerror("Windows açılınca başlat", f"Kayıt defteri güncellenemedi: {e}", parent=self._root)
        self._tray.update()

    def _check_legacy_task_async(self) -> None:
        if os.name != "nt" or self._legacy_prompted:
            return
        self._legacy_prompted = True

        def worker() -> None:
            if self._autostart.legacy_task_exists():
                self._post_ui(self._offer_remove_legacy_task)

        threading.Thread(target=worker, name="legacy-task-check", daemon=True).start()

    def _offer_remove_legacy_task(self) -> None:
        if self._closing or self._root is None:
            return
        remove = messagebox.askyesno(
            "Eski başlatma görevi bulundu",
            "Görev Zamanlayıcı'da eski 'kumanda-bridge' oturum açılış görevi bulundu.\n\n"
            "Aynı anda iki köprü başlamaması için bu eski görev kaldırılsın mı?",
            default="no",
            parent=self._root,
        )
        if not remove:
            return
        try:
            removed = self._autostart.remove_legacy_task()
        except Exception as e:
            messagebox.showerror(
                "Eski görev kaldırılamadı",
                f"'kumanda-bridge' görevi silinemedi:\n{e}",
                parent=self._root,
            )
            return
        if removed:
            messagebox.showinfo(
                "Eski görev kaldırıldı",
                "Eski 'kumanda-bridge' görevi kaldırıldı. Çalışan eski bir köprü varsa "
                "Görev Yöneticisi'nden kapatabilirsiniz.",
                parent=self._root,
            )

    def _start_doctor(self) -> None:
        tailscale = self._get_prefs().tailscale_enabled
        config_path = self._paths.config_path

        def worker() -> None:
            try:
                ensure_config(config_path, self._paths.example_config_path)
            except OSError:
                pass
            items, error = _run_doctor_command(config_path, tailscale=tailscale)
            self._post_ui(lambda: self._on_doctor_done(items, error))

        threading.Thread(target=worker, name="doctor-run", daemon=True).start()

    def _on_doctor_done(self, items: list[dict[str, Any]] | None, error: str | None) -> None:
        if self._doctor_win is not None:
            self._doctor_win.show_results(items, error)

    def _quit(self) -> None:
        if self._closing:
            return
        self._closing = True
        for win in (self._qr_win, self._terminal_qr_win, self._status_win, self._folders_win, self._doctor_win):
            if win is not None:
                win.close()
        self._tray.stop()
        self._runner.shutdown(timeout=15.0)
        self._sleep.close()
        if self._root is not None:
            self._root.quit()
            self._root.destroy()
            self._root = None


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="kumanda-desktop",
        description="kumanda sistem tepsisi uygulaması.",
    )
    parser.add_argument("--config", type=Path, help="config.toml yolu")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    paths = resolve_paths(config_path=args.config)
    _configure_logging(paths.desktop_log_path)
    return DesktopApp(paths).run()
