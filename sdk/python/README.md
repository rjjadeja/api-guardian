# API Guardian for Python

ASGI middleware for FastAPI and Starlette. It reports metadata of each request to API Guardian, in the background, without touching the request or the response. It has no runtime dependencies and needs Python 3.10 or newer.

## Quick start

The package is not published to PyPI. Install it from GitHub:

```bash
pip install "git+https://github.com/rjjadeja/api-guardian.git#subdirectory=sdk/python"
```

Add the middleware:

```python
from apiguardian import GuardianMiddleware

app.add_middleware(
    GuardianMiddleware,
    client_id=lambda request: getattr(request.state, "user_id", None),
)
```

Set the key from the setup screen and start your application:

```bash
export API_GUARDIAN_KEY=agk_...
export API_GUARDIAN_URL=http://localhost:8083
```

Middleware added last runs first. Add this one last, so that it also sees requests that other middleware answers.

## What is sent

For each request: time, method, route template, status, latency, response size, a hashed client id, the IP address, whether credentials were present, whether the request was authenticated, a hashed owner id, a hash of the last path parameter, and whether a numeric identifier was close to the previous one of the same client.

**Never sent:** request or response bodies, header values, query strings, tokens, the raw path, and raw identifiers. The tests plant distinctive values in all of these places and search the exact bytes that reach a local collector. To see for yourself what your application sends, run the print collector and point the SDK at it:

```bash
python sdk/tools/print_collector.py --port 9000
```

Client and owner ids are pseudonyms, not anonymous data: somebody who knows the salt or the ingestion key can test guesses. By default the salt is derived from the ingestion key, so replacing the key starts new client histories. **For production, set a private salt** with `API_GUARDIAN_HASH_SALT` and keep it when you replace keys.

`OPTIONS` requests, event streams and WebSockets are not captured.

## Options

| Option | Variable | Default |
|---|---|---|
| `key` | `API_GUARDIAN_KEY` | none; without a key nothing is captured |
| `url` | `API_GUARDIAN_URL` | `http://localhost:8083` |
| `enabled` | `API_GUARDIAN_ENABLED` | true; the variable wins over code |
| `hash_salt` | `API_GUARDIAN_HASH_SALT` | derived from the key |
| `hash_client_id` | | true; owner ids are always hashed |
| `truncate_ip` | `API_GUARDIAN_TRUNCATE_IP` | false; true keeps only /24 or /48 |
| `trust_proxy` | `API_GUARDIAN_TRUST_PROXY` | false; true takes the last address in `X-Forwarded-For` |
| `client_id` | | hook: who called |
| `owner_id` | | hook: who owns the resource; needed to notice cross tenant access |
| `authenticated` | | hook; by default null without credentials, false for status 401, otherwise true |
| `credential_cookies` | | names of cookies that count as credentials |
| `exclude_routes` | | route templates to skip, for example `/health` |
| `queue_size` | | 10,000 events; the oldest are dropped first |
| `batch_size` | | 200 events, at most 500 |
| `flush_interval` | | 5 seconds |
| `timeout` | | 3 seconds for one whole request |

Hooks are plain functions that receive the request after your application has handled it. They read what your code stored in `request.state`. A hook that fails gives null.

## Safety

- Capture runs after the response has been sent, and an error inside the SDK or a hook never reaches your application.
- `API_GUARDIAN_ENABLED=false` switches capture and all traffic off at the next start.
- Failed batches are retried up to 8 times with growing, random pauses, or as long as `Retry-After` asks. A rejected key pauses capture for 5 minutes.
- `apiguardian.stats()` returns `captured`, `sent`, `dropped` and `queued`.
- When the interpreter exits, waiting events get at most 2 seconds to be sent. The sender is a daemon thread.

## Sample application

```bash
cd sdk/python
python -m venv .venv
.venv/bin/pip install -e ".[dev]"        # Windows: .venv\Scripts\pip
API_GUARDIAN_KEY=agk_... .venv/bin/uvicorn --app-dir examples/fastapi_app main:app --port 3001
curl -H "Authorization: Bearer demo-token-anna" http://localhost:3001/invoices/7
```

## Development

```bash
ruff check . && ruff format --check . && mypy
pytest
python -m build
```

[`../test-vectors/privacy.json`](../test-vectors/privacy.json) holds inputs and results that the Python and the Node SDK must both reproduce.
