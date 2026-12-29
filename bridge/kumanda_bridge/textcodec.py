"""Text file decoding, binary detection and exact round-trip encoding (TASARIM §4.5).

Decoded text always uses LF line endings. A file is marked ``editable`` only
when re-encoding its decoded text reproduces the original bytes exactly; mixed
line endings and lossy ANSI decodes are therefore read-only until the user
explicitly picks an encoding or line-ending style.
"""

from __future__ import annotations

import codecs
import locale
import os
import re
from dataclasses import dataclass

# ASCII control characters permitted in plain text files (TAB, LF, FF, CR, ESC).
_ALLOWED_CTRL_BYTES = frozenset((0x09, 0x0A, 0x0C, 0x0D, 0x1B))
# Every byte that is NOT a forbidden ASCII control character (used with bytes.translate).
_NON_CTRL_BYTES = bytes(
    b for b in range(256) if (b >= 0x20 and b != 0x7F) or b in _ALLOWED_CTRL_BYTES
)
_CTRL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0e-\x1a\x1c-\x1f\x7f]")

VALID_EOLS = frozenset({"lf", "crlf"})
UNICODE_ENCODINGS = frozenset({"utf-8", "utf-8-sig", "utf-16-le", "utf-16-be"})
WINDOWS_ANSI_ENCODINGS = frozenset({
    "cp874",
    "cp932",
    "cp936",
    "cp949",
    "cp950",
    "cp1250",
    "cp1251",
    "cp1252",
    "cp1253",
    "cp1254",
    "cp1255",
    "cp1256",
    "cp1257",
    "cp1258",
})
_ALLOWED_ENCODINGS = UNICODE_ENCODINGS | WINDOWS_ANSI_ENCODINGS


class EncodingError(ValueError):
    """Text cannot be encoded with the requested character encoding."""


@dataclass(frozen=True)
class TextFile:
    text: str
    encoding: str
    eol: str  # "lf" | "crlf" | "mixed"
    editable: bool


def default_ansi_encoding() -> str:
    """This machine's Windows ANSI code page (e.g. ``cp1254``), or a safe fallback."""
    if os.name == "nt":
        try:
            import ctypes

            cp = int(ctypes.windll.kernel32.GetACP())
            if cp and cp != 65001:
                name = f"cp{cp}"
                codecs.lookup(name)
                return name
        except (AttributeError, LookupError, OSError, ValueError):
            pass
    enc = locale.getpreferredencoding(False)
    if enc:
        try:
            canonical = codecs.lookup(enc).name
            if canonical != "utf-8":
                return canonical
        except LookupError:
            pass
    return "cp1252"


def _is_binary_bytes(raw: bytes) -> bool:
    if not raw:
        return False
    if b"\x00" in raw:
        return True
    ctrl = len(raw.translate(None, _NON_CTRL_BYTES))
    return ctrl * 100 > len(raw)


def _is_binary_text(text: str) -> bool:
    if not text:
        return False
    if "\x00" in text:
        return True
    ctrl = len(_CTRL_CHAR_RE.findall(text))
    return ctrl * 100 > len(text)


def _detect_eol(decoded: str) -> tuple[str, str]:
    """Normalize line endings to LF and report ``lf``, ``crlf`` or ``mixed``."""
    crlf = decoded.count("\r\n")
    lf_only = decoded.count("\n") - crlf
    cr_only = decoded.count("\r") - crlf
    if cr_only > 0 or (crlf > 0 and lf_only > 0):
        return decoded.replace("\r\n", "\n").replace("\r", "\n"), "mixed"
    if crlf > 0:
        return decoded.replace("\r\n", "\n"), "crlf"
    return decoded, "lf"


def decode(raw: bytes) -> TextFile | None:
    """Decode raw bytes to a LF-only :class:`TextFile`, or ``None`` if binary."""
    encoding: str
    decoded: str

    # UTF-16 BOM is checked first because UTF-16 text legitimately contains NUL bytes.
    if raw.startswith(codecs.BOM_UTF16_LE):
        encoding = "utf-16-le"
        try:
            decoded = raw[2:].decode("utf-16-le")
        except UnicodeDecodeError:
            return None
        if _is_binary_text(decoded):
            return None
    elif raw.startswith(codecs.BOM_UTF16_BE):
        encoding = "utf-16-be"
        try:
            decoded = raw[2:].decode("utf-16-be")
        except UnicodeDecodeError:
            return None
        if _is_binary_text(decoded):
            return None
    else:
        if _is_binary_bytes(raw):
            return None
        if raw.startswith(codecs.BOM_UTF8):
            try:
                decoded = raw.decode("utf-8-sig")
                encoding = "utf-8-sig"
            except UnicodeDecodeError:
                encoding = default_ansi_encoding()
                decoded = raw.decode(encoding, errors="replace")
        else:
            try:
                decoded = raw.decode("utf-8")
                encoding = "utf-8"
            except UnicodeDecodeError:
                encoding = default_ansi_encoding()
                decoded = raw.decode(encoding, errors="replace")

    text, eol = _detect_eol(decoded)
    editable = False
    if eol in VALID_EOLS:
        try:
            editable = encode(text, encoding, eol) == raw
        except (EncodingError, ValueError):
            editable = False
    return TextFile(text=text, encoding=encoding, eol=eol, editable=editable)


def encode(text: str, encoding: str, eol: str) -> bytes:
    """Encode LF-only ``text`` with ``encoding`` and ``eol`` (``lf`` or ``crlf``).

    Preserves BOMs for ``utf-8-sig``, ``utf-16-le`` and ``utf-16-be``, adds no
    trailing newline, and raises :class:`EncodingError` if any character cannot
    be represented in ``encoding``.
    """
    if not isinstance(text, str):
        raise ValueError("metin bir dize olmalı")
    if "\r" in text:
        raise ValueError("metin yalnızca LF satır sonu içermeli")
    if eol not in VALID_EOLS:
        raise ValueError(f"desteklenmeyen satır sonu: {eol!r}")
    if not isinstance(encoding, str):
        raise EncodingError(f"desteklenmeyen karakter kodlaması: {encoding!r}")
    enc = encoding.strip().lower()
    allowed = _ALLOWED_ENCODINGS | {default_ansi_encoding().lower()}
    if enc not in allowed:
        raise EncodingError(f"desteklenmeyen karakter kodlaması: {encoding!r}")

    body = text.replace("\n", "\r\n") if eol == "crlf" else text
    try:
        if enc == "utf-16-le":
            return codecs.BOM_UTF16_LE + body.encode("utf-16-le")
        if enc == "utf-16-be":
            return codecs.BOM_UTF16_BE + body.encode("utf-16-be")
        return body.encode(enc)
    except UnicodeEncodeError as e:
        raise EncodingError(f"metin {enc} kodlamasıyla yazılamıyor: {e.reason}") from e
