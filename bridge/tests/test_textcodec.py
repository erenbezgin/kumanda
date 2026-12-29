"""Text decoding, binary detection and exact round-trip encoding tests."""

from __future__ import annotations

import codecs

import pytest

from kumanda_bridge import textcodec
from kumanda_bridge.textcodec import EncodingError, TextFile, decode, encode

SAMPLE_TR = "satır bir: şğıöçü\nsatır iki: ŞĞİÖÇÜ"
SAMPLE_UNICODE = "satır bir: şğıöçü 🚀\nsatır iki: merhaba"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16-le", "utf-16-be", "cp1254"])
@pytest.mark.parametrize("eol", ["lf", "crlf"])
@pytest.mark.parametrize("trailing_newline", [False, True])
def test_round_trip_exact(monkeypatch, encoding, eol, trailing_newline):
    monkeypatch.setattr(textcodec, "default_ansi_encoding", lambda: "cp1254")
    base = SAMPLE_TR if encoding == "cp1254" else SAMPLE_UNICODE
    text = base + ("\n" if trailing_newline else "")
    raw = encode(text, encoding, eol)

    # Verify BOMs are preserved on encode and no extra trailing newline is added.
    if encoding == "utf-8-sig":
        assert raw.startswith(codecs.BOM_UTF8)
    elif encoding == "utf-16-le":
        assert raw.startswith(codecs.BOM_UTF16_LE)
    elif encoding == "utf-16-be":
        assert raw.startswith(codecs.BOM_UTF16_BE)
    elif encoding == "utf-8":
        assert not raw.startswith(codecs.BOM_UTF8)

    decoded = decode(raw)
    assert decoded is not None
    assert decoded == TextFile(text=text, encoding=encoding, eol=eol, editable=True)
    assert "\r" not in decoded.text
    assert not decoded.text.startswith("\ufeff")
    assert encode(decoded.text, decoded.encoding, decoded.eol) == raw


def test_empty_and_bom_only_and_single_line_round_trip(monkeypatch):
    monkeypatch.setattr(textcodec, "default_ansi_encoding", lambda: "cp1254")

    for raw, expected_encoding in [
        (b"", "utf-8"),
        (codecs.BOM_UTF8, "utf-8-sig"),
        (codecs.BOM_UTF16_LE, "utf-16-le"),
        (codecs.BOM_UTF16_BE, "utf-16-be"),
    ]:
        decoded = decode(raw)
        assert decoded == TextFile(text="", encoding=expected_encoding, eol="lf", editable=True)
        assert encode(decoded.text, decoded.encoding, decoded.eol) == raw

    single_ansi = "şğıöçü".encode("cp1254")
    decoded = decode(single_ansi)
    assert decoded == TextFile(text="şğıöçü", encoding="cp1254", eol="lf", editable=True)
    assert encode(decoded.text, decoded.encoding, decoded.eol) == single_ansi


def test_ansi_fallback_respects_configured_code_page(monkeypatch):
    monkeypatch.setattr(textcodec, "default_ansi_encoding", lambda: "cp1252")
    raw = "café\r\nnaïve".encode("cp1252")
    decoded = decode(raw)
    assert decoded == TextFile(text="café\nnaïve", encoding="cp1252", eol="crlf", editable=True)
    assert encode(decoded.text, decoded.encoding, decoded.eol) == raw


def test_mixed_not_editable(monkeypatch):
    monkeypatch.setattr(textcodec, "default_ansi_encoding", lambda: "cp1254")

    # Mixed CRLF and LF.
    mixed = decode(b"bir\r\niki\nuc\r\n")
    assert mixed == TextFile(text="bir\niki\nuc\n", encoding="utf-8", eol="mixed", editable=False)
    assert "\r" not in mixed.text

    # Bare CR line endings.
    bare_cr = decode(b"bir\riki\ruc")
    assert bare_cr == TextFile(text="bir\niki\nuc", encoding="utf-8", eol="mixed", editable=False)

    # Mixed line endings in UTF-16-LE.
    utf16_mixed = decode(codecs.BOM_UTF16_LE + "a\r\nb\nc".encode("utf-16-le"))
    assert utf16_mixed == TextFile(text="a\nb\nc", encoding="utf-16-le", eol="mixed", editable=False)

    # Once the user explicitly picks lf or crlf, encoding succeeds; "mixed" is refused.
    assert encode(mixed.text, mixed.encoding, "lf") == b"bir\niki\nuc\n"
    assert encode(mixed.text, mixed.encoding, "crlf") == b"bir\r\niki\r\nuc\r\n"
    with pytest.raises(ValueError):
        encode(mixed.text, mixed.encoding, "mixed")

    # Undefined byte in cp1254 (0x81) cannot round-trip cleanly -> read-only.
    lossy = decode(b"merhaba \x81 dunya\n")
    assert lossy is not None
    assert lossy.encoding == "cp1254"
    assert lossy.editable is False


def test_binary_detection():
    # NUL byte in non-UTF-16 data.
    assert decode(b"\x00") is None
    assert decode(b"hello\x00world\n") is None
    assert decode(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") is None
    # UTF-16 without BOM has NUL bytes and is rejected as binary.
    assert decode("hello world".encode("utf-16-le")) is None
    # UTF-16 with BOM is accepted despite NUL bytes in ASCII characters.
    assert decode(codecs.BOM_UTF16_LE + "hello\n".encode("utf-16-le")) is not None
    assert decode(codecs.BOM_UTF16_BE + "hello\n".encode("utf-16-be")) is not None
    # Malformed UTF-16 with BOM, UTF-32 LE BOM (contains U+0000), or control chars in UTF-16.
    assert decode(codecs.BOM_UTF16_LE + b"A") is None  # odd byte length
    assert decode(codecs.BOM_UTF16_LE + b"\x00\xd8") is None  # lone surrogate
    assert decode(b"\xff\xfe\x00\x00A\x00\x00\x00") is None  # UTF-32 LE
    assert decode(codecs.BOM_UTF16_LE + ("a" * 50 + "\x01").encode("utf-16-le")) is None

    # Control-character threshold: <= 1% is allowed, > 1% is binary.
    assert decode(b"a" * 99 + b"\x01") is not None
    assert decode(b"a" * 98 + b"\x01\x02") is None
    assert decode(b"a" * 98 + b"\x01") is None  # 1/99 > 1%
    assert decode(b"a" * 50 + b"\x7f") is None  # DEL is a control byte

    # Allowed control characters (\t, \n, \r, \f, \x1b) never trigger binary detection.
    ansi_log = b"\x1b[32mOK\x1b[0m\tcol2\f\r\n" * 10
    decoded = decode(ansi_log)
    assert decoded is not None and decoded.editable is True


def test_unencodable_character_fails():
    with pytest.raises(EncodingError):
        encode("merhaba 🚀", "cp1254", "lf")
    with pytest.raises(EncodingError):
        encode("日本語", "cp1254", "crlf")
    with pytest.raises(EncodingError):
        encode("ğüşiöç", "cp1252", "lf")
    with pytest.raises(EncodingError):
        encode("bad \ud800 surrogate", "utf-8", "lf")
    with pytest.raises(EncodingError):
        encode("bad \ud800 surrogate", "utf-16-le", "lf")
    for bad_encoding in ("base64", "rot_13", "no-such-encoding", ""):
        with pytest.raises(EncodingError):
            encode("hello", bad_encoding, "lf")
    with pytest.raises(ValueError):
        encode("line1\r\nline2", "utf-8", "crlf")
    with pytest.raises(ValueError):
        encode("line1\n", "utf-8", "cr")
