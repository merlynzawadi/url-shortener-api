"""GET /{code}  (public) -> 302 redirect and record the click."""
import time
import uuid
from urllib.parse import urlparse

import common

CLICK_TTL_SECONDS = 90 * 86400


def _record_click(code: str, event: dict, now_ms: int) -> None:
    referrer_host = urlparse(common.get_header(event, "Referer")).hostname or "direct"
    common.links_table().update_item(
        Key={"code": code},
        UpdateExpression="ADD click_count :one",
        ExpressionAttributeValues={":one": 1},
    )
    common.clicks_table().put_item(
        Item={
            "code": code,
            # zero-padded millisecond timestamp sorts chronologically; suffix avoids collisions
            "click_id": f"{now_ms:013d}#{uuid.uuid4().hex[:8]}",
            "ts": now_ms // 1000,
            "referrer": referrer_host[:100],
            "user_agent": common.get_header(event, "User-Agent")[:150],
            "expires_at": now_ms // 1000 + CLICK_TTL_SECONDS,
        }
    )


def handler(event, context):
    code = (event.get("pathParameters") or {}).get("code", "")
    if not common.CODE_RE.match(code):
        return common.response(404, {"error": "not found"})

    item = common.links_table().get_item(Key={"code": code}).get("Item")
    if not item:
        return common.response(404, {"error": "not found"})

    now_ms = int(time.time() * 1000)
    expires_at = item.get("expires_at")
    # DynamoDB TTL deletion can lag by hours, so enforce expiry here as well.
    if expires_at is not None and int(expires_at) <= now_ms // 1000:
        return common.response(410, {"error": "this link has expired"})

    # Defense in depth: never redirect to something that would fail today's validation.
    ok, target = common.validate_url(item["url"])
    if not ok:
        common.logger.warning("redirect: stored url for %s failed validation", code)
        return common.response(404, {"error": "not found"})

    try:
        _record_click(code, event, now_ms)
    except Exception:  # analytics must never break the redirect
        common.logger.exception("redirect: failed to record click for %s", code)

    return common.response(302, None, {"Location": target})
