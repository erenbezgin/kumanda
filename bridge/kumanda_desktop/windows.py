"""Simple Turkish tkinter windows: Status, Allowed Folders, and Diagnostics."""

from __future__ import annotations

import os
import tkinter as tk
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from kumanda_bridge.config import ConfigError
from kumanda_bridge.security import mask_token

from .settings import check_allowed_root, read_raw_allowed_roots, write_allowed_roots
from .state import StateSnapshot


def _raise_or_create(current: tk.Toplevel | None) -> tk.Toplevel | None:
    if current is not None and current.winfo_exists():
        current.deiconify()
        current.lift()
        current.focus_force()
        return current
    return None


# ------------------------------------------------------------------ Status


class StatusWindow:
    """Shows the current bridge state, details, and Start/Stop controls."""

    def __init__(
        self,
        root: tk.Tk,
        *,
        on_start: Callable[[], None],
        on_stop: Callable[[], None],
        get_details: Callable[[], tuple[StateSnapshot, dict[str, str]]],
    ):
        self._root = root
        self._on_start = on_start
        self._on_stop = on_stop
        self._get_details = get_details
        self._window: tk.Toplevel | None = None
        self._dot: tk.Canvas | None = None
        self._dot_id: int | None = None
        self._label_var = tk.StringVar()
        self._msg_var = tk.StringVar()
        self._meta_var = tk.StringVar()
        self._start_btn: ttk.Button | None = None
        self._stop_btn: ttk.Button | None = None

    def show(self) -> None:
        if _raise_or_create(self._window) is not None:
            self.refresh()
            return
        win = tk.Toplevel(self._root)
        win.title("kumanda — Durum")
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", self.close)
        self._window = win

        frame = ttk.Frame(win, padding=16)
        frame.pack(fill="both", expand=True)

        header = ttk.Frame(frame)
        header.pack(fill="x", pady=(0, 8))
        dot = tk.Canvas(header, width=18, height=18, highlightthickness=0)
        dot.pack(side="left", padx=(0, 8))
        self._dot = dot
        self._dot_id = dot.create_oval(2, 2, 16, 16, fill="#6b7280", outline="")
        ttk.Label(header, textvariable=self._label_var, font=("Segoe UI", 12, "bold")).pack(side="left")

        ttk.Label(frame, textvariable=self._msg_var, wraplength=400, justify="left").pack(
            fill="x", pady=(0, 10)
        )
        ttk.Label(frame, textvariable=self._meta_var, wraplength=400, justify="left", foreground="#4b5563").pack(
            fill="x", pady=(0, 14)
        )

        btns = ttk.Frame(frame)
        btns.pack(fill="x")
        self._start_btn = ttk.Button(btns, text="Başlat", command=self._on_start)
        self._start_btn.pack(side="left", padx=(0, 6))
        self._stop_btn = ttk.Button(btns, text="Durdur", command=self._on_stop)
        self._stop_btn.pack(side="left")
        ttk.Button(btns, text="Kapat", command=self.close).pack(side="right")

        self.refresh()

    def refresh(self) -> None:
        if self._window is None or not self._window.winfo_exists():
            return
        snap, info = self._get_details()
        self._label_var.set(snap.label)
        self._msg_var.set(mask_token(snap.message))
        lines = [f"{k}: {v}" for k, v in info.items()]
        self._meta_var.set("\n".join(lines))
        if self._dot is not None and self._dot_id is not None:
            self._dot.itemconfigure(self._dot_id, fill=snap.color)
        if self._start_btn is not None:
            self._start_btn.configure(state="normal" if snap.can_start else "disabled")
        if self._stop_btn is not None:
            self._stop_btn.configure(state="normal" if snap.can_stop else "disabled")

    def close(self) -> None:
        win, self._window = self._window, None
        self._dot = None
        self._dot_id = None
        self._start_btn = None
        self._stop_btn = None
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass


# ------------------------------------------------------------ Allowed folders


class FoldersWindow:
    """Edits ``allowed_roots`` in config.toml via safe validation and atomic save."""

    def __init__(
        self,
        root: tk.Tk,
        *,
        config_path: Path,
        is_bridge_running: Callable[[], bool],
        on_saved: Callable[[bool], None],
    ):
        self._root = root
        self._config_path = config_path
        self._is_bridge_running = is_bridge_running
        self._on_saved = on_saved
        self._window: tk.Toplevel | None = None
        self._listbox: tk.Listbox | None = None
        self._entries: list[str] = []

    def show(self) -> None:
        if _raise_or_create(self._window) is not None:
            return
        try:
            self._entries = read_raw_allowed_roots(self._config_path)
        except ConfigError as e:
            messagebox.showerror("kumanda — İzinli klasörler", str(e), parent=self._root)
            return

        win = tk.Toplevel(self._root)
        win.title("kumanda — İzinli klasörler")
        win.geometry("560x360")
        win.minsize(420, 260)
        win.protocol("WM_DELETE_WINDOW", self.close)
        self._window = win

        frame = ttk.Frame(win, padding=14)
        frame.pack(fill="both", expand=True)

        ttk.Label(
            frame,
            text=(
                "Oturumlar yalnızca bu klasörlerde açılabilir. Sürücü kökü, kullanıcı ana "
                "klasörünün kökü, Windows, Program Files ve TEMP klasörleri kabul edilmez."
            ),
            wraplength=520,
            justify="left",
        ).pack(fill="x", pady=(0, 8))

        list_frame = ttk.Frame(frame)
        list_frame.pack(fill="both", expand=True)
        scrollbar = ttk.Scrollbar(list_frame, orient="vertical")
        listbox = tk.Listbox(list_frame, yscrollcommand=scrollbar.set, activestyle="none")
        scrollbar.configure(command=listbox.yview)
        listbox.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self._listbox = listbox

        btns = ttk.Frame(frame)
        btns.pack(fill="x", pady=(10, 0))
        ttk.Button(btns, text="Klasör ekle...", command=self._add_folder).pack(side="left", padx=(0, 6))
        ttk.Button(btns, text="Seçiliyi kaldır", command=self._remove_selected).pack(side="left")
        ttk.Button(btns, text="İptal", command=self.close).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Kaydet", command=self._save).pack(side="right")

        self._reload_listbox()

    def _reload_listbox(self) -> None:
        if self._listbox is None:
            return
        self._listbox.delete(0, tk.END)
        for entry in self._entries:
            suffix = "" if os.path.isdir(entry) else "  (bulunamadı)"
            self._listbox.insert(tk.END, f"{entry}{suffix}")

    def _add_folder(self) -> None:
        if self._window is None:
            return
        chosen = filedialog.askdirectory(title="İzinli proje klasörü seçin", parent=self._window)
        if not chosen:
            return
        reason = check_allowed_root(chosen)
        if reason is not None:
            messagebox.showwarning("Klasör kabul edilmedi", f"{chosen}\n\n{reason}", parent=self._window)
            return
        norm = os.path.normcase(os.path.realpath(chosen))
        existing_norms = {os.path.normcase(os.path.realpath(e)) for e in self._entries}
        if norm in existing_norms:
            messagebox.showinfo("Bilgi", "Bu klasör zaten listede.", parent=self._window)
            return
        self._entries.append(os.path.normpath(chosen))
        self._reload_listbox()

    def _remove_selected(self) -> None:
        if self._listbox is None:
            return
        selection = self._listbox.curselection()
        if not selection:
            return
        for idx in reversed(selection):
            del self._entries[idx]
        self._reload_listbox()

    def _save(self) -> None:
        if self._window is None:
            return
        try:
            write_allowed_roots(self._config_path, self._entries)
        except (ConfigError, OSError) as e:
            messagebox.showerror("Kaydedilemedi", str(e), parent=self._window)
            return
        restart = False
        if self._is_bridge_running():
            restart = messagebox.askyesno(
                "Köprü yeniden başlatılsın mı?",
                "İzinli klasörler kaydedildi. Değişikliğin geçerli olması için çalışan "
                "köprü şimdi yeniden başlatılsın mı?",
                parent=self._window,
            )
        self.close()
        self._on_saved(restart)

    def close(self) -> None:
        win, self._window = self._window, None
        self._listbox = None
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass


# --------------------------------------------------------------- Diagnostics


_DOCTOR_STATUS_META: dict[str, tuple[str, str]] = {
    "ok": ("TAMAM", "#15803d"),
    "pass": ("TAMAM", "#15803d"),
    "warn": ("UYARI", "#b45309"),
    "warning": ("UYARI", "#b45309"),
    "fail": ("SORUN", "#b91c1c"),
    "error": ("SORUN", "#b91c1c"),
    "skip": ("ATLANDI", "#4b5563"),
}


class DoctorWindow:
    """Runs ``kumanda_bridge doctor --json`` off-thread and renders each check."""

    def __init__(self, root: tk.Tk, *, on_run: Callable[[], None]):
        self._root = root
        self._on_run = on_run
        self._window: tk.Toplevel | None = None
        self._text: tk.Text | None = None
        self._rerun_btn: ttk.Button | None = None

    def show(self) -> None:
        if _raise_or_create(self._window) is not None:
            return
        win = tk.Toplevel(self._root)
        win.title("kumanda — Tanı")
        win.geometry("620x420")
        win.minsize(460, 300)
        win.protocol("WM_DELETE_WINDOW", self.close)
        self._window = win

        frame = ttk.Frame(win, padding=14)
        frame.pack(fill="both", expand=True)

        text_frame = ttk.Frame(frame)
        text_frame.pack(fill="both", expand=True)
        scrollbar = ttk.Scrollbar(text_frame, orient="vertical")
        text = tk.Text(
            text_frame,
            wrap="word",
            yscrollcommand=scrollbar.set,
            state="disabled",
            font=("Segoe UI", 9),
            padx=8,
            pady=8,
        )
        scrollbar.configure(command=text.yview)
        text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        text.tag_configure("title", font=("Segoe UI", 9, "bold"))
        text.tag_configure("fix", foreground="#1d4ed8")
        text.tag_configure("muted", foreground="#4b5563")
        for key, (_label, color) in _DOCTOR_STATUS_META.items():
            text.tag_configure(f"st_{key}", foreground=color, font=("Segoe UI", 9, "bold"))
        self._text = text

        btns = ttk.Frame(frame)
        btns.pack(fill="x", pady=(10, 0))
        self._rerun_btn = ttk.Button(btns, text="Yeniden çalıştır", command=self._trigger)
        self._rerun_btn.pack(side="left")
        ttk.Button(btns, text="Kapat", command=self.close).pack(side="right")

        self._trigger()

    def _trigger(self) -> None:
        self._set_running()
        self._on_run()

    def _set_running(self) -> None:
        if self._rerun_btn is not None:
            self._rerun_btn.configure(state="disabled")
        self._replace_content(lambda t: t.insert(tk.END, "Kontroller çalıştırılıyor...\n", "muted"))

    def show_results(self, items: Sequence[Mapping[str, Any]] | None, error: str | None) -> None:
        if self._window is None or not self._window.winfo_exists():
            return
        if self._rerun_btn is not None:
            self._rerun_btn.configure(state="normal")

        def render(t: tk.Text) -> None:
            if error:
                t.insert(tk.END, "SORUN  ", "st_error")
                t.insert(tk.END, "Tanı çalıştırılamadı\n", "title")
                t.insert(tk.END, f"{mask_token(error)}\n", "muted")
                return
            if not items:
                t.insert(tk.END, "Hiç kontrol sonucu dönmedi.\n", "muted")
                return
            for entry in items:
                raw_status = str(entry.get("status") or "").lower()
                label, _color = _DOCTOR_STATUS_META.get(raw_status, (raw_status.upper() or "BİLGİ", "#374151"))
                tag = f"st_{raw_status}" if raw_status in _DOCTOR_STATUS_META else "title"
                title = mask_token(str(entry.get("title") or entry.get("id") or "Kontrol"))
                detail = mask_token(str(entry.get("detail") or "")).strip()
                fix = mask_token(str(entry.get("fix") or "")).strip()
                t.insert(tk.END, f"[{label}] ", tag)
                t.insert(tk.END, f"{title}\n", "title")
                if detail:
                    t.insert(tk.END, f"  {detail}\n")
                if fix:
                    t.insert(tk.END, f"  Düzeltme: {fix}\n", "fix")
                t.insert(tk.END, "\n")

        self._replace_content(render)

    def _replace_content(self, writer: Callable[[tk.Text], None]) -> None:
        if self._text is None:
            return
        self._text.configure(state="normal")
        self._text.delete("1.0", tk.END)
        writer(self._text)
        self._text.configure(state="disabled")

    def close(self) -> None:
        win, self._window = self._window, None
        self._text = None
        self._rerun_btn = None
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass
