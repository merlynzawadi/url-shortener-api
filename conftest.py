import os
import pathlib
import sys

import boto3
import pytest
from moto import mock_aws

os.environ.update(
    AWS_ACCESS_KEY_ID="testing",
    AWS_SECRET_ACCESS_KEY="testing",
    AWS_DEFAULT_REGION="us-east-1",
    LINKS_TABLE="links-test",
    CLICKS_TABLE="clicks-test",
)
os.environ.pop("BASE_URL", None)

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "src"))

import common  # noqa: E402


@pytest.fixture()
def tables():
    """Fresh mocked DynamoDB tables with the same key schema as template.yaml."""
    with mock_aws():
        common.reset_clients()
        ddb = boto3.resource("dynamodb")
        links = ddb.create_table(
            TableName="links-test",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "code", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "code", "KeyType": "HASH"}],
        )
        clicks = ddb.create_table(
            TableName="clicks-test",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": "code", "AttributeType": "S"},
                {"AttributeName": "click_id", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "code", "KeyType": "HASH"},
                {"AttributeName": "click_id", "KeyType": "RANGE"},
            ],
        )
        yield links, clicks
        common.reset_clients()


def api_event(body=None, code=None, headers=None):
    """Minimal API Gateway REST proxy event."""
    import json

    return {
        "body": json.dumps(body) if isinstance(body, (dict, list)) else body,
        "pathParameters": {"code": code} if code else None,
        "headers": headers or {},
        "requestContext": {"domainName": "abc123.execute-api.us-east-1.amazonaws.com", "stage": "prod"},
    }
