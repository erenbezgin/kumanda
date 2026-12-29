"""In-memory PC presence reported by a local Dynamic Island client.

Presence expires 60 seconds after the last refresh and immediately when the
reporting connection drops. It never approves, denies or hides approvals: the
phone only uses it to decide whether to delay a notification.
"""

from __future__ import annotations

import asyncio
import ipaddress
import time
from collections.abc import Callable

PRESENCE_TTL_SECONDS = 60.0
_EARLY_TIMER_RETRY_SECONDS = 0.02


def is_loopback_peer(peer_host: str | None) -> bool:
    """True only for loopback TCP peer addresses (IPv4, IPv6 or IPv4-mapped IPv6)."""
    try:
        address = ipaddress.ip_address(peer_host or "")
    except ValueError:
        return False
    address = getattr(address, "ipv4_mapped", None) or address
    return bool(address.is_loopback)


class Presence:
    def __init__(
        self,
        on_change: Callable[[bool], None],
        *,
        ttl_seconds: float = PRESENCE_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._on_change = on_change
        self.ttl_seconds = float(ttl_seconds)
        self._clock = clock
        self._owner: str | None = None
        self._at_pc = False
        self._expires_at: float | None = None
        self._timer: asyncio.TimerHandle | None = None

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None

    def _arm_timer(self) -> None:
        self._cancel_timer()
        if not self._at_pc or self._expires_at is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        remaining = self._expires_at - self._clock()
        delay = remaining if remaining > 0 else _EARLY_TIMER_RETRY_SECONDS
        self._timer = loop.call_later(delay, self._on_timer)

    def _on_timer(self) -> None:
        self._timer = None
        if not self._at_pc or self._expires_at is None:
            return
        if self._clock() >= self._expires_at:
            self._clear(notify=True)
            return
        # Loop clock can fire slightly before wall/monotonic expiry on Windows; re-arm.
        self._arm_timer()

    def _clear(self, *, notify: bool) -> None:
        self._cancel_timer()
        was_at_pc = self._at_pc
        self._owner = None
        self._at_pc = False
        self._expires_at = None
        if notify and was_at_pc:
            self._on_change(False)

    def expire(self) -> bool:
        """Clear stale presence if past expiry; returns True if state changed to False."""
        if self._at_pc and self._expires_at is not None and self._clock() >= self._expires_at:
            self._clear(notify=True)
            return True
        return False

    @property
    def at_pc(self) -> bool:
        self.expire()
        return self._at_pc

    def state(self) -> dict[str, bool]:
        return {"atPc": self.at_pc}

    def set(self, conn_id: str, at_pc: bool) -> dict[str, bool]:
        self.expire()
        if at_pc:
            was_at_pc = self._at_pc
            self._owner = conn_id
            self._at_pc = True
            self._expires_at = self._clock() + self.ttl_seconds
            self._arm_timer()
            if not was_at_pc:
                self._on_change(True)
        elif self._owner == conn_id:
            self._clear(notify=True)
        return self.state()

    def drop_connection(self, conn_id: str) -> None:
        if self._owner == conn_id:
            self._clear(notify=True)
        else:
            self.expire()

    def stop(self) -> None:
        self._cancel_timer()
