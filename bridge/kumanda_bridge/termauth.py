"""Terminal unlock: challenge-response, grants and the idle clock (TASARIM.md 5.1).

No I/O: the terminal key comes from a callable and the clock is injected.

The phone proves it knows the key shown as a QR on the PC by sending
``mac = base64url(HMAC-SHA256(key, "kumanda-terminal-unlock-v1\\0" + nonce))``,
where ``nonce`` is the ASCII text returned by ``terminal/challenge``. That is
all the bridge can verify; whether a finger or PIN was used is up to the phone.

Nonces, proofs, grants and the key are never logged.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import ipaddress
import secrets
import time
from collections.abc import Callable, Hashable
from dataclasses import dataclass

MAC_PREFIX = b"kumanda-terminal-unlock-v1\x00"
NONCE_SECONDS = 60
MAX_BAD_PROOFS = 5
LOCKOUT_SECONDS = 600

_LOCKED_MESSAGES = {
    "unlock_required": "terminal kilitli: telefonda kilidi açın",
    "idle": "terminal uzun süre kullanılmadığı için kilitlendi",
    "not_paired": "terminal eşleştirilmemiş: bilgisayarda 'switch terminal on' ile QR'ı gösterip okutun",
    "bad_proof": "terminal kilidi açılamadı",
    "too_many_attempts": "çok fazla hatalı deneme: 10 dakika sonra tekrar deneyin",
}
_DISABLED_MESSAGES = {
    "switched_off": "terminal kapalı: bilgisayardan açılmalı",
    "insecure_transport": "terminal şifrelenmemiş bir ağ bağlantısından kullanılamaz",
    "elevated": "köprü yönetici olarak çalışırken terminal kullanılamaz",
}


class TerminalLocked(Exception):
    """-32015 ``terminal locked``; ``reason`` goes into the error data."""

    def __init__(self, reason: str):
        super().__init__(_LOCKED_MESSAGES[reason])
        self.reason = reason


class TerminalDisabled(Exception):
    """-32008 ``feature disabled`` for the terminal."""

    feature = "terminal"

    def __init__(self, reason: str):
        super().__init__(_DISABLED_MESSAGES[reason])
        self.reason = reason


def check_transport(peer_host: str | None, *, elevated: bool) -> None:
    """Refuse the terminal over plain LAN connections and in an elevated bridge.

    Only a loopback TCP peer passes (``server.host`` on a LAN address has no
    TLS; Tailscale serve and adb arrive on loopback). Unknown peers are refused.
    """
    try:
        address = ipaddress.ip_address(peer_host or "")
    except ValueError:
        raise TerminalDisabled("insecure_transport") from None
    address = getattr(address, "ipv4_mapped", None) or address
    if not address.is_loopback:
        raise TerminalDisabled("insecure_transport")
    if elevated:
        raise TerminalDisabled("elevated")


def proof(key: bytes, nonce: str) -> str:
    """The ``mac`` a phone holding ``key`` sends for ``nonce``."""
    digest = hmac.new(key, MAC_PREFIX + nonce.encode("ascii"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _decode_mac(mac: object) -> bytes:
    if not isinstance(mac, str) or len(mac) > 64:
        return b""
    try:
        return base64.b64decode(mac + "=" * (-len(mac) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError):
        return b""


@dataclass
class _Grant:
    key_id: bytes  # a replaced or deleted key ends the grants made with the old one
    last_use: float


class TerminalAuth:
    def __init__(
        self,
        key: Callable[[], bytes | None],
        idle_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._key = key
        self.idle_seconds = idle_seconds
        self._clock = clock
        self._nonces: dict[Hashable, tuple[str, float]] = {}  # one per connection
        self._grants: dict[str, _Grant] = {}
        self._bad_proofs = 0
        self._locked_until: float | None = None

    def _read_key(self) -> bytes | None:
        """A key that cannot be read is no key: nothing here may stop the watchers."""
        try:
            return self._key()
        except Exception:
            return None

    @property
    def paired(self) -> bool:
        return bool(self._read_key())

    def _check_lockout(self) -> None:
        if self._locked_until is None:
            return
        if self._clock() < self._locked_until:
            raise TerminalLocked("too_many_attempts")
        self._locked_until = None

    def challenge(self, conn_id: Hashable) -> str:
        self._check_lockout()
        if not self._read_key():
            raise TerminalLocked("not_paired")
        nonce = secrets.token_urlsafe(32)
        self._nonces[conn_id] = (nonce, self._clock() + NONCE_SECONDS)
        return nonce

    def unlock(self, conn_id: Hashable, nonce: object, mac: object) -> str:
        """Return a new grant. The connection's nonce is used up, right or wrong."""
        self._check_lockout()
        key = self._read_key()
        if not key:
            raise TerminalLocked("not_paired")
        issued, expires = self._nonces.pop(conn_id, ("", 0.0))
        fresh = bool(issued) and nonce == issued and self._clock() < expires
        # The lockout is global: opening a new connection costs an attacker nothing.
        if not fresh or not hmac.compare_digest(_decode_mac(mac), _decode_mac(proof(key, issued))):
            self._bad_proofs += 1
            if self._bad_proofs >= MAX_BAD_PROOFS:
                self._bad_proofs = 0
                self._locked_until = self._clock() + LOCKOUT_SECONDS
                raise TerminalLocked("too_many_attempts")
            raise TerminalLocked("bad_proof")
        self._bad_proofs = 0
        grant = secrets.token_urlsafe(32)
        self._grants[grant] = _Grant(hashlib.sha256(key).digest(), self._clock())
        return grant

    def _problem(self, grant: object) -> str | None:
        """Why ``grant`` is no good, or None. Judged now, whether or not expire() ran."""
        entry = self._grants.get(grant) if isinstance(grant, str) else None
        if entry is None:
            return "unlock_required"
        if self._clock() - entry.last_use >= self.idle_seconds:
            return "idle"
        key = self._read_key()
        if not key or hashlib.sha256(key).digest() != entry.key_id:
            return "not_paired"
        return None

    def live(self, grant: str) -> bool:
        """Known, not idle and made with the current key. Reads the key."""
        return self._problem(grant) is None

    def fresh(self, grant: str) -> bool:
        """Known and not idle; reads no key, so it is cheap enough for every output chunk."""
        entry = self._grants.get(grant)
        return entry is not None and self._clock() - entry.last_use < self.idle_seconds

    def check(self, grant: object) -> None:
        """Require a live grant. Does not count as use."""
        reason = self._problem(grant)
        if reason:
            raise TerminalLocked(reason)

    def resume(self, grant: object) -> None:
        """A reconnected phone presents its grant; the idle clock keeps running."""
        self.check(grant)

    def use(self, grant: object) -> None:
        """Require a live grant and restart its idle clock (open and input only)."""
        self.check(grant)
        self._grants[grant].last_use = self._clock()  # type: ignore[index]

    def expire(self) -> list[str]:
        """Forget every dead grant and return them."""
        dead = [grant for grant in self._grants if self._problem(grant)]
        for grant in dead:
            del self._grants[grant]
        now = self._clock()
        self._nonces = {c: n for c, n in self._nonces.items() if n[1] > now}
        return dead

    def drop_connection(self, conn_id: Hashable) -> None:
        self._nonces.pop(conn_id, None)

    def revoke_all(self) -> None:
        self._grants.clear()
        self._nonces.clear()
