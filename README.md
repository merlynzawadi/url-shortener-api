# url-shortener-api

A serverless URL shortener with click analytics, built on API Gateway, Lambda (Python 3.12, arm64), and DynamoDB, defined as infrastructure-as-code with AWS SAM. The focus is on secure defaults: input validation, least-privilege IAM, throttling, and observability.

## Architecture

```
                 POST /links  (API key)  ──►  CreateLink Lambda  ──►  Links table (PutItem)
Client ─► API Gateway
                 GET  /{code} (public)   ──►  Redirect Lambda    ──►  Links table (GetItem, UpdateItem)
                                                                  └─►  Clicks table (PutItem)
                 GET  /links/{code}/stats (API key) ► Stats Lambda ─►  Links (GetItem), Clicks (Query)
```

| Endpoint | Auth | What it does |
|----------|------|--------------|
| `POST /links` | API key | Body `{"url": "...", "expires_in_days": 30}` (expiry optional, 1 to 365). Returns `201` with the short URL. |
| `GET /{code}` | none | `302` redirect to the target and records the click. `404` if unknown, `410` if expired. |
| `GET /links/{code}/stats` | API key | Total clicks, clicks per day (UTC), top referrers, recent clicks. |

## Security decisions

- **URL validation on create (and re-checked at redirect):** only `http`/`https`, ports 80/443 only, max 2048 characters, no credentials in the URL, no whitespace or control characters. Private, loopback, link-local and reserved IPs are rejected, as are `localhost`, `.local`, `.internal` and single-label hosts. The last DNS label must be alphabetic, which blocks `127.1`, `0x7f.0.0.1` and `2130706433` style tricks.
- **Least-privilege IAM:** three functions, three separate roles. Each gets only the DynamoDB actions it uses on only the tables it uses (for example, the create function can only `PutItem` on the links table).
- **No overwrites:** short codes are generated with `secrets` and written with `attribute_not_exists(code)`, retrying on collision.
- **Code format enforced before any database call**, so malformed paths never reach DynamoDB.
- **Public URL built from API Gateway's request context**, never the client-controlled `Host` header.
- **Privacy:** clicks store the referrer hostname and a truncated user agent. No IP addresses are stored. Click records expire after 90 days via DynamoDB TTL.
- **Expiry enforced in code** as well as by TTL, because TTL deletion can lag by hours.
- **Analytics can't break redirects:** if recording a click fails, the redirect still succeeds and the error is logged.
- **Errors don't leak internals:** unexpected failures return a generic `500`.
- **Throttling:** usage plan (10 req/s, burst 20, 10,000/month) on the management endpoints, plus stage-level throttling (50 req/s, burst 100) that also covers the public redirect.
- **Data protection:** server-side encryption on both tables, point-in-time recovery on the links table.
- **Observability:** CloudWatch log groups with retention, alarms for API 5xx and redirect Lambda errors, optional SNS email notification.

## Run the tests (no AWS account needed)

```bash
pip install boto3 "moto[dynamodb]" pytest
python3 -m pytest tests -v
```

The tests use `moto` to mock DynamoDB with the same key schema as `template.yaml`. They cover validation (30 unsafe URL cases), code generation, collisions, expiry, click recording, analytics aggregation, and failure handling.

## Deploy

```bash
pip install aws-sam-cli
sam build
sam deploy --guided          # optional parameters: AlarmEmail, BaseUrl, StageName

# Get the API key value from the ApiKeyId output:
aws apigateway get-api-key --api-key <ApiKeyId> --include-value --query value --output text
```

```bash
API=https://<id>.execute-api.<region>.amazonaws.com/prod
KEY=<api key value>

curl -s -X POST "$API/links" -H "x-api-key: $KEY" -H "Content-Type: application/json" \
     -d '{"url": "https://example.com/some/long/path", "expires_in_days": 30}'

curl -i "$API/<code>"                              # 302 Location: https://example.com/...
curl -s "$API/links/<code>/stats" -H "x-api-key: $KEY"
```

## Status and limitations

- **Verified:** unit tests (52) pass against mocked DynamoDB, and `template.yaml` passes `cfn-lint`. **Not yet deployed to a real AWS account**, so API Gateway behaviour, IAM policies and alarms are unverified until you run the deploy steps above. If a deploy error appears, fix it and note it in this section.
- **API keys identify callers and enable throttling; they are not strong authentication.** For multiple users or per-user link ownership, add a Cognito or IAM authorizer and store the owner on each link.
- **A shortener can be abused to hide phishing links.** Validation blocks internal targets but cannot judge whether a public site is malicious. Production use should add a reputation check (for example Google Safe Browsing) and an abuse-report path.
- **Validation is syntactic.** A public hostname that resolves to a private IP is not detected. The service only redirects and never fetches the target, so this is not an SSRF risk here, but the stored URL is passed to the browser as is.
- **Stats read at most the newest 1,000 clicks** per request (`truncated` is set when there are more). `total_clicks` is always exact.
- **Custom domains:** set the `BaseUrl` parameter so short URLs use your domain.
- **Cost:** on-demand DynamoDB and Lambda mean a near-zero bill at low traffic. No NAT gateways or provisioned capacity.
