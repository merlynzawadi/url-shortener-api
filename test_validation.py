import pytest

import common


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com",
        "http://example.com/path?q=1#frag",
        "https://sub.domain.example.co.ke:443/a/b",
        "https://8.8.8.8/dns",
        "https://xn--bcher-kva.example/",
    ],
)
def test_accepts_public_urls(url):
    ok, result = common.validate_url(url)
    assert ok, result


@pytest.mark.parametrize(
    "url, why",
    [
        (None, "missing"),
        ("", "empty"),
        ("   ", "blank"),
        (123, "not a string"),
        ("javascript:alert(1)", "javascript scheme"),
        ("data:text/html,<script>alert(1)</script>", "data scheme"),
        ("file:///etc/passwd", "file scheme"),
        ("ftp://example.com/x", "ftp scheme"),
        ("//example.com", "no scheme"),
        ("https://user:pass@example.com", "credentials"),
        ("https://localhost/admin", "localhost"),
        ("https://app.localhost/", "localhost suffix"),
        ("https://printer.local/", ".local"),
        ("https://db.internal/", ".internal"),
        ("https://intranet/", "single-label host"),
        ("http://127.0.0.1/", "loopback"),
        ("http://127.1/", "short-form loopback"),
        ("http://0x7f.0.0.1/", "hex loopback"),
        ("http://2130706433/", "decimal loopback"),
        ("http://10.0.0.5/", "private 10/8"),
        ("http://192.168.1.1/", "private 192.168/16"),
        ("http://172.16.0.1/", "private 172.16/12"),
        ("http://169.254.169.254/latest/meta-data/", "cloud metadata"),
        ("http://[::1]/", "ipv6 loopback"),
        ("http://[fd00::1]/", "ipv6 unique local"),
        ("https://example.com:8080/", "non-standard port"),
        ("https://example.com/has space", "space in url"),
        ("https://example.com/\nX-Injected: 1", "newline"),
        ("https://", "no host"),
        ("https://example.com/" + "a" * 2100, "too long"),
    ],
)
def test_rejects_unsafe_urls(url, why):
    ok, _ = common.validate_url(url)
    assert not ok, f"should reject: {why}"


def test_code_alphabet_and_length():
    codes = {common.new_code() for _ in range(500)}
    assert len(codes) > 495  # effectively no collisions
    assert all(common.CODE_RE.match(c) for c in codes)
    assert not any(ch in c for c in codes for ch in "0O1lI")
