"""Access token handling and the QR pairing printout."""

from __future__ import annotations

import hmac
import ipaddress
import logging
import os
import re
import secrets
import socket
import sys
from pathlib import Path
from typing import TextIO
from urllib.parse import quote

log = logging.getLogger(__name__)

TOKEN_FILE_NAME = "token"
TOKEN_BYTES = 32  # 256 bits of entropy
_MAX_PROVIDED_LEN = 1024
_MIN_TOKEN_LEN = 32
_TOKEN_ALPHABET = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


def generate_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def _looks_like_token(value: str) -> bool:
    return len(value) >= _MIN_TOKEN_LEN and set(value) <= _TOKEN_ALPHABET


def read_token(data_dir: Path) -> str | None:
    """The saved token, or None when the file is missing or not a token."""
    try:
        value = (data_dir / TOKEN_FILE_NAME).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value if _looks_like_token(value) else None


def load_or_create_token(data_dir: Path, *, rotate: bool = False) -> tuple[str, bool]:
    """Return ``(token, created)``; a new token is written on first run or rotate."""
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / TOKEN_FILE_NAME
    if not rotate and path.exists():
        existing = path.read_text(encoding="utf-8").strip()
        if _looks_like_token(existing):
            return existing, False
        log.warning("Token dosyası geçersiz, yenisi üretiliyor: %s", path)
    token = generate_token()
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(token, encoding="utf-8")
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:  # best effort; Windows ignores most mode bits
        pass
    return token, True


def verify_token(expected: str, provided: object) -> bool:
    """Constant-time check. Anything but a non-empty, sane-length string fails."""
    if not expected or not isinstance(provided, str) or not provided:
        return False
    if len(provided) > _MAX_PROVIDED_LEN:
        return False
    return hmac.compare_digest(
        expected.encode("utf-8"), provided.encode("utf-8", "surrogatepass")
    )


def is_loopback_host(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def pairing_host(host: str) -> str:
    """Host for the pairing URL; wildcard binds are replaced by this machine's address."""
    if host in ("0.0.0.0", "::", ""):
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"
    return host


def local_address(host: str, port: int) -> str:
    """``http://host:port/`` of the bridge's own listener, as the phone should reach it."""
    h = pairing_host(host)
    try:
        if ipaddress.ip_address(h).version == 6:
            h = f"[{h}]"
    except ValueError:
        pass
    return f"http://{h}:{port}/"


def pairing_url(host: str, port: int, token: str, *, tailscale_url: str | None = None) -> str:
    """URL encoded in the QR code. The token rides in the #fragment, which
    browsers never send to the server, so it cannot end up in request logs.

    With ``tailscale_url`` (``https://<machine>.<tailnet>.ts.net/``) that is the
    main address and the local one follows as ``&addr=``; the app tries them in
    this order (SCHEMA.md §2).
    """
    local = local_address(host, port)
    if tailscale_url is None:
        return f"{local}#token={token}"
    return f"{tailscale_url}#token={token}&addr={quote(local, safe=':/[]')}"


MASK = "••••"
_TOKEN_IN_URL = re.compile(r"(token=)[^&\s]+")


def mask_token(text: str) -> str:
    """``text`` with every ``token=<value>`` shown as ``token=••••``."""
    return _TOKEN_IN_URL.sub(lambda m: m.group(1) + MASK, text)


def print_pairing(url: str, out: TextIO | None = None, *, qr: bool = True, show_url: bool = False) -> None:
    """QR code (which holds the token) and the pairing address, masked unless ``show_url``.

    Only for an interactive console: never call this with output going to a log file.
    """
    out = sys.stdout if out is None else out
    if qr:
        try:
            import qrcode

            code = qrcode.QRCode(border=1)
            code.add_data(url)
            code.make(fit=True)
            code.print_ascii(out=out, invert=True)
        except Exception as e:  # e.g. a console that cannot print block characters
            log.warning("QR kod basılamadı (%s); tam adres için --show-url.", e)
    shown = url if show_url else mask_token(url)
    hint = "" if show_url else "  (tam adres: --show-url)"
    print(f"Eşleştirme adresi: {shown}{hint}", file=out, flush=True)
