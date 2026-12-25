'use strict';

/* What is captured, checked on the bytes that arrive at a real collector. */

const assert = require('node:assert/strict');
const http = require('node:http');
const { afterEach, beforeEach, describe, mock, test } = require('node:test');
const { guardian } = require('../src');
const { close, listen, startCollector } = require('./collector');

const KEY = 'agk_k3v9x2m7q4ab_SECRETKEYSECRETKEYSECRETKEYSECRETKEYSECRETKEY';
const FIELDS = [
  'ts',
  'method',
  'route',
  'status',
  'latency_ms',
  'response_bytes',
  'client_id',
  'ip',
  'credentials_present',
  'authenticated',
  'owner_id',
  'resource_hash',
  'resource_sequential',
];

for (const [version, name] of [
  [5, 'express'],
  [4, 'express4'],
]) {
  describe(`Express ${version}`, () => {
    const express = require(name);
    let collector;
    let servers;
    let warn;

    beforeEach(async () => {
      collector = await startCollector();
      servers = [];
      warn = mock.method(console, 'warn', () => {});
    });

    afterEach(async () => {
      warn.mock.restore();
      for (const server of servers) await close(server);
      await collector.close();
      for (const variable of Object.keys(process.env)) {
        if (variable.startsWith('API_GUARDIAN_')) delete process.env[variable];
      }
    });

    /** Builds an application with the middleware and returns a function that calls it. */
    async function serve(options, define) {
      const app = express();
      const middleware = guardian({
        key: KEY,
        url: collector.url,
        flushIntervalMs: 50,
        ...options,
      });
      app.use(middleware);
      define(app, middleware);
      app.use((error, req, res, _next) => res.status(500).json({ error: 'failed' }));
      const server = http.createServer(app);
      servers.push(server);
      const base = `http://127.0.0.1:${await listen(server)}`;
      const call = async (path, init) => {
        const response = await fetch(base + path, init);
        return { status: response.status, body: await response.text() };
      };
      return Object.assign(call, { middleware, base });
    }

    const invoices = (app) =>
      app.get('/invoices/:id', (req, res) => res.json({ id: req.params.id }));

    test('nothing private leaves the process', async () => {
      const call = await serve(
        {
          clientId: (req) => req.user,
          ownerId: () => 'planted-owner-raw',
          credentialCookies: ['session'],
        },
        (app) => {
          app.use(express.json());
          const router = express.Router();
          router.post('/invoices/:invoice', (req, res) => {
            req.user = 'planted-user-raw';
            res.set('X-Out', 'planted-response-header').json({ secret: 'planted-response-body' });
          });
          app.use('/tenants/:tenant', router);
          app.get('/fail/:name', () => {
            throw new Error('planted-exception');
          });
        },
      );
      // Many requests, so that the body is compressed and the search covers the real format.
      for (let number = 0; number < 20; number += 1) {
        await call(`/tenants/planted-tenant/invoices/planted-path-${number}?q=planted-query`, {
          method: 'POST',
          body: JSON.stringify({ card: 'planted-request-body' }),
          headers: {
            'Content-Type': 'application/json',
            Authorization: 'Bearer planted-token',
            'X-API-Key': 'planted-api-key',
            Cookie: 'session=planted-cookie; other=planted-other',
            'User-Agent': 'planted-agent',
            Referer: 'https://planted-referer.example',
            'X-Forwarded-For': '198.51.100.1',
          },
        });
      }
      await call('/fail/planted-path?token=planted-query');
      await call('/planted-unknown-path/123456789');

      const events = await collector.waitForEvents(22);
      assert.equal(events.length, 22);
      assert.ok(collector.requests.some((r) => r.headers['content-encoding'] === 'gzip'));
      for (const { path, text, headers, batch } of collector.requests) {
        assert.equal(path, '/api/v1/ingest');
        const visible = text + JSON.stringify({ ...headers, 'x-ingest-key': undefined });
        for (const forbidden of ['planted', '123456789', '198.51.100.1', 'SECRETKEY']) {
          assert.ok(!visible.includes(forbidden), forbidden);
        }
        assert.deepEqual(Object.keys(batch), ['batch_id', 'sent_at', 'sdk', 'events']);
      }
      for (const event of events) assert.deepEqual(Object.keys(event), FIELDS);

      assert.equal(events[0].route, '/tenants/{tenant}/invoices/{invoice}');
      assert.equal(events[0].credentials_present, true);
      assert.equal(events[0].authenticated, true);
      for (const field of ['client_id', 'owner_id', 'resource_hash']) {
        assert.match(events[0][field], /^[0-9a-f]{16}$/);
      }
      assert.deepEqual(
        events.slice(-2).map((event) => [event.status, event.route]),
        [
          [500, '/fail/{name}'],
          [404, '__unmatched__'],
        ],
      );
      assert.equal(events.at(-1).resource_hash, null);
    });

    test('event fields', async () => {
      const call = await serve({}, invoices);
      const { body } = await call('/invoices/41');
      await call('/invoices/42');
      await call('/invoices/42', { method: 'HEAD' });
      const [first, second, third] = await collector.waitForEvents(3);
      assert.match(first.ts, /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/);
      assert.equal(first.method, 'GET');
      assert.equal(first.status, 200);
      assert.ok(first.latency_ms >= 0);
      assert.equal(first.response_bytes, body.length);
      assert.equal(first.ip, '127.0.0.1');
      assert.equal(first.client_id, null);
      assert.equal(first.credentials_present, false);
      assert.equal(first.authenticated, null);
      assert.equal(first.resource_sequential, null);
      assert.equal(second.resource_sequential, true);
      assert.equal(third.method, 'HEAD');
      assert.equal(third.response_bytes, 0);
    });

    test('authenticated follows the status unless a hook decides', async () => {
      const define = (app) =>
        app.get('/private', (req, res) =>
          res.sendStatus(req.headers.authorization === 'good' ? 200 : 401),
        );
      const call = await serve({}, define);
      await call('/private', { headers: { Authorization: 'good' } });
      await call('/private', { headers: { Authorization: 'bad' } });
      const hooked = await serve({ authenticated: () => false }, define);
      await hooked('/private', { headers: { Authorization: 'good' } });
      const events = await collector.waitForEvents(3);
      assert.deepEqual(
        events.map((event) => event.authenticated),
        [true, false, false],
      );
    });

    test('routes of nested routers and applications are templates', async () => {
      const ok = (req, res) => res.send('ok');
      const call = await serve({}, (app) => {
        const deep = express.Router();
        deep.get('/', ok);
        deep.get('/leaf/:leaf', ok);
        const middle = express.Router();
        middle.use('/deep', deep);
        app.use('/tenants/:tenant/x', middle);

        const mounted = express();
        mounted.get('/items/:item', ok);
        app.use('/shops/:shop', mounted);

        app.get(['/one/:a', '/two/:b'], ok);
        app.get(/^\/pattern\/(\d+)$/, ok);
        const behindPattern = express.Router();
        behindPattern.get('/inner', ok);
        app.use(/^\/raw\/\d+/, behindPattern);
        app.use('/static', ok);
      });
      const paths = [
        '/tenants/acme77/x/deep',
        '/tenants/tenants/x/deep/leaf/5',
        '/shops/123456/items/7',
        '/two/beta',
        '/pattern/123456',
        '/raw/123456/inner',
        '/static/secret-file',
      ];
      for (const path of paths) assert.equal((await call(path)).status, 200, path);
      const events = await collector.waitForEvents(paths.length);
      assert.deepEqual(
        events.map((event) => event.route),
        [
          '/tenants/{tenant}/x/deep',
          '/tenants/{tenant}/x/deep/leaf/{leaf}',
          '/shops/{shop}/items/{item}',
          '/two/{b}',
          '__unmatched__',
          '__unmatched__',
          '__unmatched__',
        ],
      );
      assert.ok(!/acme77|123456|secret-file/.test(collector.requests[0].text));
    });

    test('OPTIONS, event streams and excluded routes are skipped', async () => {
      const call = await serve({ excludeRoutes: ['/health'] }, (app) => {
        app.disable('x-powered-by');
        app.get('/live', (req, res) => {
          res.writeHead(200, { 'Content-Type': 'text/event-stream' });
          res.end('data: 1\n\n');
        });
        app.get('/live2', (req, res) => res.type('text/event-stream').send('data: 2\n\n'));
        app.get('/health', (req, res) => res.send('ok'));
        invoices(app);
      });
      await call('/invoices/1', { method: 'OPTIONS' });
      assert.equal((await call('/live')).body, 'data: 1\n\n');
      await call('/live2');
      await call('/health');
      await call('/invoices/1');
      const events = await collector.waitForEvents(1);
      assert.deepEqual(
        events.map((event) => event.route),
        ['/invoices/{id}'],
      );
    });

    test('proxy and truncation options', async () => {
      const call = await serve({ trustProxy: true, truncateIp: true }, invoices);
      await call('/invoices/1', { headers: { 'X-Forwarded-For': '10.0.0.1, 198.51.100.44' } });
      await call('/invoices/1');
      const events = await collector.waitForEvents(2);
      assert.deepEqual(
        events.map((event) => event.ip),
        ['198.51.100.0', '127.0.0.0'],
      );
    });

    test('a failing hook gives null and never reaches the application', async () => {
      const broken = () => {
        throw new Error('hook');
      };
      const call = await serve(
        { clientId: broken, ownerId: () => Promise.reject(new Error('x')), authenticated: broken },
        invoices,
      );
      assert.equal((await call('/invoices/1')).body, '{"id":"1"}');
      const [event] = await collector.waitForEvents(1);
      assert.equal(event.client_id, null);
      assert.equal(event.owner_id, null);
      assert.equal(event.authenticated, null);
    });

    test('an error inside the SDK never reaches the application', async () => {
      const call = await serve({}, (app) => {
        app.get('/broken/:id', (req, res) => {
          Object.defineProperty(req, 'route', {
            get() {
              throw new Error('sdk');
            },
          });
          res.send('fine');
        });
        invoices(app);
      });
      assert.equal((await call('/broken/1')).body, 'fine');
      await call('/invoices/1');
      assert.equal((await collector.waitForEvents(1))[0].route, '/invoices/{id}');
    });

    test('an application error reaches the error handler unchanged', async () => {
      const original = new Error('from the application');
      let caught;
      const call = await serve({}, (app) => {
        app.get('/fail', () => {
          throw original;
        });
        app.use((error, req, res, next) => {
          caught = error;
          next(error);
        });
      });
      assert.equal((await call('/fail')).body, '{"error":"failed"}');
      assert.equal(caught, original);
      assert.equal((await collector.waitForEvents(1))[0].status, 500);
    });

    test('the kill switch stops capture and traffic', async () => {
      for (const value of ['false', '0', 'off', 'no', ' OFF ']) {
        process.env.API_GUARDIAN_ENABLED = value;
        const call = await serve({ enabled: true }, invoices);
        assert.equal((await call('/invoices/1')).status, 200);
        await call.middleware.shutdown();
        assert.equal(call.middleware.stats().captured, 0);
      }
      assert.equal(collector.requests.length, 0);
      assert.equal(warn.mock.callCount(), 0);
    });

    test('without a key capture is off with one warning', async () => {
      const call = await serve({ key: undefined }, invoices);
      for (let count = 0; count < 3; count += 1) {
        assert.equal((await call('/invoices/1')).status, 200);
      }
      assert.equal(warn.mock.callCount(), 1);
      assert.match(warn.mock.calls[0].arguments[0], /API_GUARDIAN_KEY/);
      assert.equal(collector.requests.length, 0);
    });

    test('settings come from the environment', async () => {
      process.env.API_GUARDIAN_KEY = KEY;
      process.env.API_GUARDIAN_URL = `${collector.url}/`;
      process.env.API_GUARDIAN_TRUNCATE_IP = 'true';
      const call = await serve({ key: undefined, url: undefined }, invoices);
      await call('/invoices/1');
      assert.equal((await collector.waitForEvents(1))[0].ip, '127.0.0.0');
      assert.equal(collector.requests[0].headers['x-ingest-key'], KEY);
    });
  });
}

test('invalid options switch capture off instead of failing', () => {
  const warn = mock.method(console, 'warn', () => {});
  for (const options of [
    { key: KEY, url: 'file:///etc/passwd' },
    { key: 'bad\nkey' },
    { key: KEY, queueSize: 'many' },
    { key: KEY, credentialCookies: 5 },
  ]) {
    assert.deepEqual(guardian(options).stats(), { captured: 0, sent: 0, dropped: 0, queued: 0 });
  }
  assert.equal(warn.mock.callCount(), 4);
  warn.mock.restore();
});
