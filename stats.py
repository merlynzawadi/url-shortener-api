"""GET /links/{code}/stats  (API key required) -> click analytics."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal

from boto3.dynamodb.conditions import Key

import common

MAX_CLICKS_ANALYSED = 1000
RECENT_LIMIT = 10


def _plain(value):
    return int(value) if isinstance(value, Decimal) else value


def handler(event, context):
    code = (event.get("pathParameters") or {}).get("code", "")
    if not common.CODE_RE.match(code):
        return common.response(404, {"error": "not found"})

    link = common.links_table().get_item(Key={"code": code}).get("Item")
    if not link:
        return common.response(404, {"error": "not found"})

    result = common.clicks_table().query(
        KeyConditionExpression=Key("code").eq(code),
        ScanIndexForward=False,  # newest first
        Limit=MAX_CLICKS_ANALYSED,
    )
    clicks = result.get("Items", [])

    by_day = Counter(
        datetime.fromtimestamp(int(c["ts"]), tz=timezone.utc).strftime("%Y-%m-%d") for c in clicks
    )
    referrers = Counter(c.get("referrer", "direct") for c in clicks)

    return common.response(
        200,
        {
            "code": code,
            "url": link["url"],
            "created_at": _plain(link["created_at"]),
            "total_clicks": _plain(link.get("click_count", 0)),
            "analysed_clicks": len(clicks),
            "truncated": "LastEvaluatedKey" in result,
            "clicks_by_day": dict(sorted(by_day.items())),
            "top_referrers": [{"referrer": r, "clicks": n} for r, n in referrers.most_common(5)],
            "recent": [
                {"ts": _plain(c["ts"]), "referrer": c.get("referrer"), "user_agent": c.get("user_agent")}
                for c in clicks[:RECENT_LIMIT]
            ],
        },
    )
