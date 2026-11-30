"""Tailscale identity check for connections that came through `tailscale serve`.

`tailscale serve` proxies tailnet requests to the bridge's Tailscale port
(``[tailscale] local_port``) and adds ``Tailscale-User-Login`` naming the
person whose device made the request; it drops any such header the client
sent itself. Those headers are trusted only on that port, and only when the
connection really comes from the Tailscale service (see peer.py). Requests on
the bridge's normal port never look at them. The token is checked as before.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from .peer import PeerCheck

log = logging.getLogger(__name__)

LOGIN_HEADER = b"tailscale-user-login"


@dataclass(frozen=True)
class TailscaleGuard:
    """Who may use the bridge through ``tailscale serve`` on ``port``."""

    port: int
    allowed_logins: frozenset[str]
    peer_check: PeerCheck | None = None

    @classmethod
    def create(cls, port: int, logins: Iterable[str], peer_check: PeerCheck | None) -> TailscaleGuard:
        allowed = frozenset(login.strip().casefold() for login in logins if login.strip())
        if not allowed:
            raise ValueError("at least one Tailscale login must be allowed")
        return cls(port, allowed, peer_check)

    def applies(self, scope: dict[str, Any]) -> bool:
        server = scope.get("server")
        return bool(server) and len(server) >= 2 and server[1] == self.port

    def verify(self, scope: dict[str, Any]) -> tuple[str | None, str | None]:
        """``(login, None)`` when allowed, else ``(login or None, reason)``."""
        if self.peer_check is not None:
            client = scope.get("client")
            if not client or len(client) < 2:
                return None, "istemci adresi yok"
            reason = self.peer_check(int(client[1]), self.port)
            if reason:
                return None, f"tailscale serve üzerinden gelmiyor: {reason}"
        values = [v for k, v in scope.get("headers", []) if k.lower() == LOGIN_HEADER]
        if len(values) != 1:
            return None, ("Tailscale-User-Login başlığı yok (etiketli bir cihaz ya da Funnel olabilir)"
                          if not values else "birden fazla Tailscale-User-Login başlığı")
        try:
            login = values[0].decode("utf-8").strip()
        except UnicodeDecodeError:
            return None, "Tailscale-User-Login okunamadı"
        if login.casefold() not in self.allowed_logins:
            return login, f"{login} hesabına izin verilmiyor ([tailscale] allowed_logins)"
        return login, None


class TailscaleIdentityMiddleware:
    """ASGI middleware applying :class:`TailscaleGuard` on its port."""

    def __init__(self, app: Any, guard: TailscaleGuard):
        self.app = app
        self.guard = guard

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] in ("http", "websocket") and self.guard.applies(scope):
            # The TCP table lookup is a system call; keep it off the event loop.
            login, reason = await asyncio.to_thread(self.guard.verify, scope)
            if reason:
                log.warning("Tailscale bağlantısı reddedildi: %s", reason)
                await _deny(scope, send)
                return
            if scope["type"] == "websocket":
                log.info("Tailscale üzerinden bağlantı: %s", login)
        await self.app(scope, receive, send)


async def _deny(scope: dict[str, Any], send: Any) -> None:
    if scope["type"] == "websocket":
        # Closing before accept makes the server answer the handshake with HTTP 403.
        await send({"type": "websocket.close", "code": 1008})
        return
    body = "Bu Tailscale hesabının köprüye erişim izni yok.\n".encode()
    await send({"type": "http.response.start", "status": 403,
                "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                            (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})
