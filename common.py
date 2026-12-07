"""Shared helpers for the URL shortener Lambdas."""
import functools
import ipaddress
import json
import logging
import os
import re
import secrets
from urllib.parse import urlparse

import boto3

logger = logging.getLogger()
logger.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

# No look-alike characters (0/O, 1/l/I). 54 symbols ^ 7 chars is about 1.4e12 codes.
CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 7
CODE_RE = re.compile(rf"^[{re.escape(CODE_ALPHABET)}]{{{CODE_LENGTH}}}$")

MAX_URL_LENGTH = 2048
ALLOWED_PORTS = {None, 80, 443}
BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa", ".intranet")
# Last DNS label must be alphabetic (or punycode). This also rejects numeric tricks such as
# "127.1", "0x7f.0.0.1" or "2130706433" that some clients resolve to loopback addresses.
TLD_RE = re.compile(r"^(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})$")

SECURITY_HEADERS = {
    "Content-Type": "application/json",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}


@functools.lru_cache(maxsize=None)
def _dynamodb():
    return boto3.resource("dynamodb")


def links_table():
    return _dynamodb().Table(os.environ["LINKS_TABLE"])


def clicks_table():
    return _dynamodb().Table(os.environ["CLICKS_TABLE"])


def reset_clients():
    """Used by tests so each mocked AWS context gets a fresh client."""
    _dynamodb.cache_clear()


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def response(status: int, body=None, headers=None) -> dict:
    merged = dict(SECURITY_HEADERS)
    if headers:
        merged.update(headers)
    return {
        "statusCode": status,
        "headers": merged,
        "body": json.dumps(body) if body is not None else "",
    }


def get_header(event: dict, name: str, default: str = "") -> str:
    """Case-insensitive header lookup (API Gateway preserves the client's casing)."""
    wanted = name.lower()
    for key, value in (event.get("headers") or {}).items():
        if key.lower() == wanted:
            return value or default
    return default


def validate_url(raw) -> tuple[bool, str]:
    """Return (True, normalized_url) or (False, reason).

    This is a syntactic check only. It does not resolve DNS, so it cannot catch a public
    hostname that points at a private address. See README "Known limitations".
    """
    if not isinstance(raw, str) or not raw.strip():
        return False, "url is required"
    url = raw.strip()
    if len(url) > MAX_URL_LENGTH:
        return False, f"url must be at most {MAX_URL_LENGTH} characters"
    if any(ord(c) < 33 or ord(c) == 127 for c in url):
        return False, "url must not contain spaces or control characters"

    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError:
        return False, "url is malformed"

    if parsed.scheme not in ("http", "https"):
        return False, "only http and https urls are allowed"
    if parsed.username is not None or parsed.password is not None:
        return False, "urls containing credentials are not allowed"
    if port not in ALLOWED_PORTS:
        return False, "only ports 80 and 443 are allowed"

    host = (parsed.hostname or "").rstrip(".").lower()
    if not host:
        return False, "url must include a hostname"

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if not ip.is_global:
            return False, "private, loopback and link-local addresses are not allowed"
        return True, url

    if host == "localhost" or host.endswith(BLOCKED_SUFFIXES):
        return False, "internal hostnames are not allowed"
    if "." not in host or not TLD_RE.match(host.rsplit(".", 1)[1]):
        return False, "hostname is not a valid public domain"
    return True, url
