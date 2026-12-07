import json
import time
from unittest import mock

from botocore.exceptions import ClientError

import common
import create_link
import redirect
import stats
from conftest import api_event


def create(url="https://example.com/page", **extra):
    resp = create_link.handler(api_event({"url": url, **extra}), None)
    return resp, (json.loads(resp["body"]) if resp["body"] else None)


# ---------------------------------------------------------------- create

def test_create_returns_201_with_short_url(tables):
    resp, body = create()
    assert resp["statusCode"] == 201
    assert common.CODE_RE.match(body["code"])
    assert body["short_url"] == f"https://abc123.execute-api.us-east-1.amazonaws.com/prod/{body['code']}"
    item = tables[0].get_item(Key={"code": body["code"]})["Item"]
    assert item["url"] == "https://example.com/page" and item["click_count"] == 0


def test_create_uses_base_url_env_when_set(tables, monkeypatch):
    monkeypatch.setenv("BASE_URL", "https://go.example.org/")
    _, body = create()
    assert body["short_url"] == f"https://go.example.org/{body['code']}"


def test_create_ignores_host_header(tables):
    event = api_event({"url": "https://example.com"}, headers={"Host": "evil.example"})
    body = json.loads(create_link.handler(event, None)["body"])
    assert "evil.example" not in body["short_url"]


def test_create_rejects_bad_input(tables):
    for payload in ["not json", "[]", '"str"', None]:
        resp = create_link.handler(api_event(payload), None)
        assert resp["statusCode"] == 400
    assert create("javascript:alert(1)")[0]["statusCode"] == 400
    assert create("http://169.254.169.254/")[0]["statusCode"] == 400


def test_create_expiry_validation(tables):
    assert create(expires_in_days=7)[0]["statusCode"] == 201
    for bad in [0, -1, 366, "7", 1.5, True]:
        assert create(expires_in_days=bad)[0]["statusCode"] == 400, bad


def test_create_retries_on_code_collision(tables):
    _, first = create()
    codes = iter([first["code"], first["code"], "AAAAAAA"])
    with mock.patch.object(common, "new_code", lambda: next(codes)):
        resp, body = create("https://example.org")
    assert resp["statusCode"] == 201 and body["code"] == "AAAAAAA"
    # the original link was not overwritten
    assert tables[0].get_item(Key={"code": first["code"]})["Item"]["url"] == "https://example.com/page"


def test_create_gives_up_after_repeated_collisions(tables):
    _, first = create()
    with mock.patch.object(common, "new_code", lambda: first["code"]):
        resp, _ = create("https://example.org")
    assert resp["statusCode"] == 503


def test_create_hides_internal_errors(tables):
    boom = ClientError({"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "secret detail"}}, "PutItem")
    with mock.patch.object(common, "links_table") as lt:
        lt.return_value.put_item.side_effect = boom
        resp, body = create()
    assert resp["statusCode"] == 500 and body == {"error": "internal error"}


# -------------------------------------------------------------- redirect

def test_redirect_302_counts_and_records_click(tables):
    _, body = create("https://example.com/landing")
    event = api_event(code=body["code"], headers={"referer": "https://news.example.net/story", "User-Agent": "pytest"})
    resp = redirect.handler(event, None)
    assert resp["statusCode"] == 302
    assert resp["headers"]["Location"] == "https://example.com/landing"
    assert resp["headers"]["Cache-Control"] == "no-store"
    assert int(tables[0].get_item(Key={"code": body["code"]})["Item"]["click_count"]) == 1
    clicks = tables[1].scan()["Items"]
    assert len(clicks) == 1 and clicks[0]["referrer"] == "news.example.net"
    assert "ip" not in clicks[0]  # no client IPs stored


def test_redirect_unknown_and_malformed_codes_return_404(tables):
    assert redirect.handler(api_event(code="ZZZZZZZ"), None)["statusCode"] == 404
    for bad in ["short", "has space", "../etc/pw", "0OIl1ab", "a" * 50, ""]:
        assert redirect.handler(api_event(code=bad or None), None)["statusCode"] == 404


def test_redirect_expired_link_returns_410(tables):
    tables[0].put_item(Item={"code": "AAAAAAA", "url": "https://example.com", "created_at": 1, "click_count": 0,
                             "expires_at": int(time.time()) - 10})
    assert redirect.handler(api_event(code="AAAAAAA"), None)["statusCode"] == 410
    assert tables[1].scan()["Items"] == []  # expired visits are not counted


def test_redirect_refuses_stored_url_that_fails_validation(tables):
    tables[0].put_item(Item={"code": "AAAAAAA", "url": "javascript:alert(1)", "created_at": 1, "click_count": 0})
    assert redirect.handler(api_event(code="AAAAAAA"), None)["statusCode"] == 404


def test_redirect_survives_analytics_failure(tables):
    _, body = create("https://example.com/landing")
    with mock.patch.object(common, "clicks_table", side_effect=RuntimeError("clicks table down")):
        resp = redirect.handler(api_event(code=body["code"]), None)
    assert resp["statusCode"] == 302


# ----------------------------------------------------------------- stats

def test_stats_aggregates_clicks(tables):
    _, body = create("https://example.com/landing")
    code = body["code"]
    for ref in ["https://a.example/x", "https://a.example/y", "https://b.example/", ""]:
        redirect.handler(api_event(code=code, headers={"Referer": ref} if ref else {}), None)
    resp = stats.handler(api_event(code=code), None)
    data = json.loads(resp["body"])
    assert resp["statusCode"] == 200
    assert data["total_clicks"] == 4 and data["analysed_clicks"] == 4 and data["truncated"] is False
    assert sum(data["clicks_by_day"].values()) == 4
    assert data["top_referrers"][0] == {"referrer": "a.example", "clicks": 2}
    assert len(data["recent"]) == 4


def test_stats_unknown_code_404(tables):
    assert stats.handler(api_event(code="ZZZZZZZ"), None)["statusCode"] == 404
    assert stats.handler(api_event(code="bad!"), None)["statusCode"] == 404


def test_stats_only_counts_clicks_for_requested_code(tables):
    _, a = create("https://example.com/a")
    _, b = create("https://example.com/b")
    redirect.handler(api_event(code=a["code"]), None)
    redirect.handler(api_event(code=b["code"]), None)
    redirect.handler(api_event(code=b["code"]), None)
    assert json.loads(stats.handler(api_event(code=a["code"]), None)["body"])["total_clicks"] == 1
    assert json.loads(stats.handler(api_event(code=b["code"]), None)["body"])["total_clicks"] == 2
