"""QR pairing window: click-only, auto-closes after 2 minutes, never logs tokens."""

from __future__ import annotations

import threading
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from kumanda_bridge.security import mask_token

QR_AUTO_CLOSE_SECONDS = 120
_CANVAS_SIZE = 280
_QUIET_ZONE = 16


def _render_qr_canvas(canvas: tk.Canvas, url: str) -> None:
    """Draw a QR code directly onto a Tk canvas (no temp files, no token logs)."""
    import qrcode

    code = qrcode.QRCode(border=0)
    code.add_data(url)
    code.make(fit=True)
    matrix = code.get_matrix()
    canvas.delete("all")
    n = len(matrix)
    if n == 0:
        return
    usable = _CANVAS_SIZE - 2 * _QUIET_ZONE
    cell = max(2, usable // n)
    board = cell * n
    offset = (_CANVAS_SIZE - board) // 2
    canvas.create_rectangle(0, 0, _CANVAS_SIZE, _CANVAS_SIZE, fill="#ffffff", outline="")
    for r, row in enumerate(matrix):
        y0 = offset + r * cell
        for c, filled in enumerate(row):
            if filled:
                x0 = offset + c * cell
                canvas.create_rectangle(x0, y0, x0 + cell, y0 + cell, fill="#000000", outline="")


def _format_countdown(seconds: int) -> str:
    mins, secs = divmod(max(0, seconds), 60)
    return f"{mins}:{secs:02d}"


class QrWindow:
    """Displays the pairing QR briefly and clears/closes itself automatically."""

    def __init__(
        self,
        root: tk.Tk,
        *,
        fetch_pairing: Callable[[], tuple[str | None, str | None]],
        post_ui: Callable[[Callable[[], None]], None],
        auto_close_seconds: int = QR_AUTO_CLOSE_SECONDS,
        title: str = "kumanda — QR ile Eşleştir",
        intro: str = "Telefon uygulamasından bu QR kodu okutun.\nErişim anahtarını içerir; kimseyle paylaşmayın.",
        describe: Callable[[str], str] = mask_token,
    ):
        self._root = root
        self._fetch_pairing = fetch_pairing
        self._post_ui = post_ui
        self._auto_close_seconds = auto_close_seconds
        self._title, self._intro, self._describe = title, intro, describe
        self._window: tk.Toplevel | None = None
        self._canvas: tk.Canvas | None = None
        self._addr_var = tk.StringVar(value="")
        self._info_var = tk.StringVar(value="")
        self._timer_var = tk.StringVar(value="")
        self._after_id: str | None = None
        self._remaining = 0
        self._generation = 0

    def show(self) -> None:
        if self._window is not None and self._window.winfo_exists():
            self._window.deiconify()
            self._window.lift()
            self._window.focus_force()
            self._start_refresh()
            return

        win = tk.Toplevel(self._root)
        win.title(self._title)
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", self.close)
        self._window = win

        frame = ttk.Frame(win, padding=16)
        frame.pack(fill="both", expand=True)

        ttk.Label(
            frame,
            text=self._intro,
            wraplength=_CANVAS_SIZE + 40,
            justify="center",
        ).pack(pady=(0, 10))

        canvas = tk.Canvas(
            frame,
            width=_CANVAS_SIZE,
            height=_CANVAS_SIZE,
            bg="#ffffff",
            highlightthickness=1,
            highlightbackground="#d1d5db",
        )
        canvas.pack()
        self._canvas = canvas

        ttk.Label(frame, textvariable=self._addr_var, wraplength=_CANVAS_SIZE + 40, justify="center").pack(
            pady=(10, 4)
        )
        ttk.Label(
            frame,
            textvariable=self._info_var,
            foreground="#b45309",
            wraplength=_CANVAS_SIZE + 40,
            justify="center",
        ).pack(pady=(0, 4))
        ttk.Label(frame, textvariable=self._timer_var, foreground="#6b7280").pack(pady=(0, 10))

        ttk.Button(frame, text="Kapat", command=self.close).pack()
        self._start_refresh()

    def _start_refresh(self) -> None:
        self._generation += 1
        gen = self._generation
        self._remaining = self._auto_close_seconds
        self._addr_var.set("Eşleştirme adresi hazırlanıyor...")
        self._info_var.set("")
        if self._canvas is not None:
            self._canvas.delete("all")
        self._schedule_tick()

        def worker() -> None:
            url: str | None = None
            notice: str | None = None
            try:
                url, notice = self._fetch_pairing()
            except Exception as e:
                notice = mask_token(str(e))
            self._post_ui(lambda: self._apply_result(gen, url, notice))

        threading.Thread(target=worker, name="qr-fetch", daemon=True).start()

    def _apply_result(self, gen: int, url: str | None, notice: str | None) -> None:
        if gen != self._generation or self._window is None or not self._window.winfo_exists():
            return
        if not url:
            self._addr_var.set("")
            self._info_var.set(notice or "QR kod oluşturulamadı.")
            return
        if self._canvas is not None:
            try:
                _render_qr_canvas(self._canvas, url)
            except Exception as e:
                self._info_var.set(f"QR kod çizilemedi: {mask_token(str(e))}")
                return
        # Never show the raw secret as copyable text; only what `describe` lets through.
        self._addr_var.set(self._describe(url))
        self._info_var.set(notice or "")

    def _schedule_tick(self) -> None:
        if self._after_id is not None and self._window is not None:
            try:
                self._window.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None
        if self._window is None or not self._window.winfo_exists():
            return
        self._timer_var.set(f"{_format_countdown(self._remaining)} sonra kendiliğinden kapanır.")
        if self._remaining <= 0:
            self.close()
            return
        self._remaining -= 1
        self._after_id = self._window.after(1000, self._schedule_tick)

    def close(self) -> None:
        self._generation += 1
        win, self._window = self._window, None
        after_id, self._after_id = self._after_id, None
        if after_id is not None and win is not None:
            try:
                win.after_cancel(after_id)
            except tk.TclError:
                pass
        if self._canvas is not None:
            try:
                self._canvas.delete("all")
            except tk.TclError:
                pass
            self._canvas = None
        self._addr_var.set("")
        self._info_var.set("")
        self._timer_var.set("")
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass
