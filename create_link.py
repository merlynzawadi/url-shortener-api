"""POST /links  (API key required) -> create a short link."""
import json
import os
import time

from botocore.exceptions import ClientError

import common

MAX_ATTEMPTS = 5
MAX_EXPIRY_DAYS = 365


def handler(event, context):
    try:
        body = json.loads(event.get("body") or "")
    except (ValueError, TypeError):
        return common.response(400, {"error": "request body must be valid JSON"})
    if not isinstance(body, dict):
        return common.response(400, {"error": "request body must be a JSON object"})

    ok, result = common.validate_url(body.get("url"))
    if not ok:
        return common.response(400, {"error": result})
    url = result

    now = int(time.time())
    item = {"url": url, "created_at": now, "click_count": 0}

    days = body.get("expires_in_days")
    if days is not None:
        if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= MAX_EXPIRY_DAYS:
            return common.response(
                400, {"error": f"expires_in_days must be an integer from 1 to {MAX_EXPIRY_DAYS}"}
            )
        item["expires_at"] = now + days * 86400

    table = common.links_table()
    for _ in range(MAX_ATTEMPTS):
        code = common.new_code()
        try:
            table.put_item(
                Item={"code": code, **item},
                ConditionExpression="attribute_not_exists(code)",  # never overwrite a link
            )
            break
        except ClientError as err:
            if err.response["Error"]["Code"] != "ConditionalCheckFailedException":
                common.logger.exception("create_link: DynamoDB error")
                return common.response(500, {"error": "internal error"})
    else:
        common.logger.error("create_link: could not find a free code in %d attempts", MAX_ATTEMPTS)
        return common.response(503, {"error": "could not allocate a short code, retry"})

    # Build the public URL from API Gateway's own request context, never from the
    # client-controlled Host header.
    ctx = event.get("requestContext") or {}
    base = os.environ.get("BASE_URL") or f"https://{ctx.get('domainName', '')}/{ctx.get('stage', '')}"
    payload = {"code": code, "short_url": f"{base.rstrip('/')}/{code}", "url": url}
    if "expires_at" in item:
        payload["expires_at"] = item["expires_at"]
    return common.response(201, payload)
