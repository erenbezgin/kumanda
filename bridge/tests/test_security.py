import io

import pytest

from kumanda_bridge.security import (
    TOKEN_FILE_NAME,
    generate_token,
    is_loopback_host,
    load_or_create_token,
    pairing_url,
    print_pairing,
    verify_token,
)


def test_generated_tokens_are_long_urlsafe_and_unique():
    tokens = {generate_token() for _ in range(200)}
    assert len(tokens) == 200
    for t in tokens:
        assert len(t) >= 43
        assert set(t) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


def test_token_is_created_once_then_reused(tmp_path):
    data = tmp_path / "data"
    token, created = load_or_create_token(data)
    assert created and (data / TOKEN_FILE_NAME).read_text(encoding="utf-8") == token
    again, created_again = load_or_create_token(data)
    assert (again, created_again) == (token, False)


def test_rotate_replaces_token(tmp_path):
    token, _ = load_or_create_token(tmp_path)
    rotated, created = load_or_create_token(tmp_path, rotate=True)
    assert created and rotated != token
    assert not verify_token(rotated, token)


def test_corrupt_token_file_is_regenerated(tmp_path):
    (tmp_path / TOKEN_FILE_NAME).write_text("short", encoding="utf-8")
    token, created = load_or_create_token(tmp_path)
    assert created and token != "short"


def test_verify_accepts_only_the_exact_token():
    token = generate_token()
    assert verify_token(token, token)
    assert not verify_token(token, token[:-1])
    assert not verify_token(token, token + "x")
    assert not verify_token(token, token.upper() if token != token.upper() else token.lower())


@pytest.mark.parametrize("provided", [None, "", 123, b"bytes", ["list"], {"t": 1}, "ğüşİ", "\ud800", "a" * 5000])
def test_verify_rejects_bad_input_without_raising(provided):
    assert not verify_token(generate_token(), provided)


def test_verify_with_empty_expected_never_passes():
    assert not verify_token("", "")
    assert not verify_token("", "anything")


def test_pairing_url_keeps_token_out_of_the_query_string():
    url = pairing_url("127.0.0.1", 8765, "abc")
    assert url == "http://127.0.0.1:8765/#token=abc"
    assert "?" not in url


def test_pairing_url_brackets_ipv6():
    assert pairing_url("::1", 9000, "t") == "http://[::1]:9000/#token=t"


def test_loopback_detection():
    assert is_loopback_host("127.0.0.1")
    assert is_loopback_host("localhost")
    assert is_loopback_host("::1")
    assert not is_loopback_host("0.0.0.0")
    assert not is_loopback_host("192.168.1.10")


def test_print_pairing_writes_qr_and_url():
    out = io.StringIO()
    print_pairing("http://127.0.0.1:8765/#token=abc", out)
    text = out.getvalue()
    assert "Eşleştirme adresi: http://127.0.0.1:8765/#token=abc" in text
    assert len(text.splitlines()) > 10  # the QR block itself


def test_pairing_url_with_tailscale_puts_it_first_and_keeps_the_local_address():
    url = pairing_url("127.0.0.1", 8765, "abc", tailscale_url="https://pc.tail1234.ts.net/")
    assert url == "https://pc.tail1234.ts.net/#token=abc&addr=http://127.0.0.1:8765/"
    v6 = pairing_url("::1", 8765, "abc", tailscale_url="https://pc.tail1234.ts.net:8443/")
    assert v6.endswith("#token=abc&addr=http://[::1]:8765/")
