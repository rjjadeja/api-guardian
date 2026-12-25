# API Guardian for Node.js

Middleware for Express 4 and 5, which also works in NestJS on Express. It reports metadata of each request to API Guardian, in the background, without changing the request or the response. It has no runtime dependencies and needs Node.js 18 or newer.

## Quick start

The package is not published to npm. Install the release from GitHub:

```bash
npm install https://github.com/rjjadeja/api-guardian/releases/download/node-v1.0.0/api-guardian-node-1.0.0.tgz
```

Add the middleware before your routes:

```js
const { guardian } = require('@api-guardian/node');

app.use(guardian({ clientId: (req) => req.user?.id }));
```

In NestJS, add it in `main.ts`:

```ts
import { guardian } from '@api-guardian/node';

app.use(guardian({ clientId: (req) => req.user?.id }));
```

Set the key from the setup screen and start your application:

```bash
export API_GUARDIAN_KEY=agk_...
export API_GUARDIAN_URL=http://localhost:8083
```

## What is sent

For each request: time, method, route template, status, latency, response size, a hashed client id, the IP address, whether credentials were present, whether the request was authenticated, a hashed owner id, a hash of the last path parameter, and whether a numeric identifier was close to the previous one of the same client.

**Never sent:** request or response bodies, header values, query strings, tokens, the raw path, and raw identifiers. The tests plant distinctive values in all of these places and search the exact bytes that reach a local collector. To see for yourself what your application sends, run the print collector and point the SDK at it:

```bash
python sdk/tools/print_collector.py --port 9000
```

Client and owner ids are pseudonyms, not anonymous data: somebody who knows the salt or the ingestion key can test guesses. By default the salt is derived from the ingestion key, so replacing the key starts new client histories. **For production, set a private salt** with `API_GUARDIAN_HASH_SALT` and keep it when you replace keys.

`OPTIONS` requests, event streams and WebSockets are not captured.

## Options

| Option              | Variable                   | Default                                                                         |
| ------------------- | -------------------------- | ------------------------------------------------------------------------------- |
| `key`               | `API_GUARDIAN_KEY`         | none; without a key nothing is captured                                         |
| `url`               | `API_GUARDIAN_URL`         | `http://localhost:8083`                                                         |
| `enabled`           | `API_GUARDIAN_ENABLED`     | true; the variable wins over code                                               |
| `hashSalt`          | `API_GUARDIAN_HASH_SALT`   | derived from the key                                                            |
| `hashClientId`      |                            | true; owner ids are always hashed                                               |
| `truncateIp`        | `API_GUARDIAN_TRUNCATE_IP` | false; true keeps only /24 or /48                                               |
| `trustProxy`        | `API_GUARDIAN_TRUST_PROXY` | false; true takes the last address in `X-Forwarded-For`                         |
| `clientId`          |                            | hook: who called                                                                |
| `ownerId`           |                            | hook: who owns the resource; needed to notice cross tenant access               |
| `authenticated`     |                            | hook; by default null without credentials, false for status 401, otherwise true |
| `credentialCookies` |                            | names of cookies that count as credentials                                      |
| `excludeRoutes`     |                            | route templates to skip, for example `/health`                                  |
| `queueSize`         |                            | 10,000 events; the oldest are dropped first                                     |
| `batchSize`         |                            | 200 events, at most 500                                                         |
| `flushIntervalMs`   |                            | 5000                                                                            |
| `timeoutMs`         |                            | 3000 for one whole request                                                      |

Hooks are plain functions that receive the request after your application has handled it. They can read anything your code stored on `req`. A hook that fails gives null.

## Safety

- Capture runs after the response has been sent, and an error inside the SDK or a hook never reaches your application.
- `API_GUARDIAN_ENABLED=false` switches capture and all traffic off at the next start.
- Failed batches are retried up to 8 times with growing, random pauses, or as long as `Retry-After` asks. A rejected key pauses capture for 5 minutes.
- `stats()` on the middleware returns `captured`, `sent`, `dropped` and `queued`.
- When the process runs out of work, waiting events get at most 2 seconds to be sent. `process.exit()` and signals skip this, so call `await middleware.shutdown()` in your own shutdown handler if the last events matter.

## Sample application

```bash
cd sdk/node
npm install
API_GUARDIAN_KEY=agk_... node examples/express-app/server.js
curl -H "Authorization: Bearer demo-token-anna" http://localhost:3000/invoices/7
```

## Development

```bash
npm run lint
npm run typecheck
npm test
npm run build      # lists the files of the package
```

[`../test-vectors/privacy.json`](../test-vectors/privacy.json) holds inputs and results that the Python and the Node SDK must both reproduce.
