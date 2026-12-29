"""System tray icon rendering (Pillow) and menu integration (pystray)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from kumanda_bridge.switches import Switches

from .state import BridgeState, STATE_COLORS, StateSnapshot


def create_icon_image(state: BridgeState, size: int = 64) -> Any:
    """Draw a high-contrast rounded badge showing the bridge state color."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img, "RGBA")
    pad = max(2, size // 16)
    # Dark circular frame for visibility on both light and dark Windows taskbars.
    draw.ellipse((pad, pad, size - pad, size - pad), fill="#1f2937", outline="#f9fafb", width=max(1, size // 24))
    inner = max(6, size // 5)
    draw.ellipse((inner, inner, size - inner, size - inner), fill=STATE_COLORS[state])
    # Tiny inner highlight for crisp readability at 16x16.
    if size >= 24:
        h_pad = int(size * 0.36)
        draw.ellipse((h_pad, h_pad, size - h_pad, size - h_pad), fill="#ffffff38")
    return img


class TrayController:
    """Wraps ``pystray.Icon``; menu callbacks only invoke ``post_action``."""

    def __init__(
        self,
        post_action: Callable[[str], None],
        *,
        is_autostart_enabled: Callable[[], bool],
        read_switches: Callable[[], Switches] = Switches,
    ):
        self._post_action = post_action
        self._is_autostart_enabled = is_autostart_enabled
        self._read_switches = read_switches
        self._lock = threading.Lock()
        self._snapshot = StateSnapshot()
        self._tailscale_enabled = False
        self._prevent_sleep = False
        self._icon: Any = None
        self._thread: threading.Thread | None = None
        self._images: dict[BridgeState, Any] = {}

    def _get_image(self, state: BridgeState) -> Any:
        if state not in self._images:
            self._images[state] = create_icon_image(state)
        return self._images[state]

    def _build_menu(self) -> Any:
        import pystray

        item = pystray.MenuItem
        return pystray.Menu(
            item("Durum", lambda _icon, _item: self._post_action("status"), default=True),
            pystray.Menu.SEPARATOR,
            item(
                "Başlat",
                lambda _icon, _item: self._post_action("start"),
                enabled=lambda _item: self._snapshot_copy().can_start,
            ),
            item(
                "Durdur",
                lambda _icon, _item: self._post_action("stop"),
                enabled=lambda _item: self._snapshot_copy().can_stop,
            ),
            pystray.Menu.SEPARATOR,
            item("QR göster", lambda _icon, _item: self._post_action("qr")),
            item("İzinli klasörler", lambda _icon, _item: self._post_action("folders")),
            pystray.Menu.SEPARATOR,
            item(
                "Tailscale ile yayınla",
                lambda _icon, _item: self._post_action("toggle_tailscale"),
                checked=lambda _item: self._get_flag("tailscale"),
            ),
            item(
                "Windows açılınca başlat",
                lambda _icon, _item: self._post_action("toggle_autostart"),
                checked=lambda _item: self._safe_autostart_check(),
            ),
            item(
                "Uykuyu engelle",
                lambda _icon, _item: self._post_action("toggle_sleep"),
                checked=lambda _item: self._get_flag("sleep"),
            ),
            pystray.Menu.SEPARATOR,
            item(
                "Telefondan dosya yazma",
                lambda _icon, _item: self._post_action("toggle_files_write"),
                checked=lambda _item: self._switches().files_write,
            ),
            item(
                "Telefondan terminal",
                lambda _icon, _item: self._post_action("toggle_terminal"),
                checked=lambda _item: self._switches().terminal,
            ),
            item(
                "Terminal QR'ı göster",
                lambda _icon, _item: self._post_action("terminal_qr"),
                enabled=lambda _item: self._switches().terminal,
            ),
            pystray.Menu.SEPARATOR,
            item("Tanı", lambda _icon, _item: self._post_action("doctor")),
            pystray.Menu.SEPARATOR,
            item("Çık", lambda _icon, _item: self._post_action("quit")),
        )

    def _snapshot_copy(self) -> StateSnapshot:
        with self._lock:
            return self._snapshot

    def _get_flag(self, which: str) -> bool:
        with self._lock:
            return self._tailscale_enabled if which == "tailscale" else self._prevent_sleep

    def _switches(self) -> Switches:
        try:
            return self._read_switches()
        except Exception:
            return Switches()

    def _title(self, snap: StateSnapshot) -> str:
        return f"kumanda — {snap.label}" + (" · telefondan terminal AÇIK" if self._switches().terminal else "")

    def _safe_autostart_check(self) -> bool:
        try:
            return bool(self._is_autostart_enabled())
        except Exception:
            return False

    def start(self) -> None:
        import pystray

        snap = self._snapshot_copy()
        self._icon = pystray.Icon(
            "kumanda",
            icon=self._get_image(snap.state),
            title=self._title(snap),
            menu=self._build_menu(),
        )
        self._thread = threading.Thread(target=self._icon.run, name="pystray", daemon=True)
        self._thread.start()

    def update(
        self,
        snapshot: StateSnapshot | None = None,
        *,
        tailscale_enabled: bool | None = None,
        prevent_sleep: bool | None = None,
    ) -> None:
        with self._lock:
            if snapshot is not None:
                self._snapshot = snapshot
            if tailscale_enabled is not None:
                self._tailscale_enabled = tailscale_enabled
            if prevent_sleep is not None:
                self._prevent_sleep = prevent_sleep
            snap = self._snapshot
        if self._icon is None:
            return
        try:
            self._icon.icon = self._get_image(snap.state)
            self._icon.title = self._title(snap)
            self._icon.update_menu()
        except Exception:
            pass

    def stop(self) -> None:
        if self._icon is None:
            return
        try:
            self._icon.stop()
        except Exception:
            pass
        if self._thread is not None:
            self._thread.join(timeout=3.0)
        self._icon = None
