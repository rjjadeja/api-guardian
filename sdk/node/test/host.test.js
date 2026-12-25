'use strict';

/* The host application with the platform down, slow or failing. */

const assert = require('node:assert/strict');
const http = require('node:http');
const { mock, test } = require('node:test');
const express = require('express');
const { guardian } = require('../src');
const { close, closedUrl, listen, startCollector } = require('./collector');

const PATHS = ['/invoices/42?q=1', '/chunks', '/error', '/missing'];

function build(middleware) {
  const app = express();
  if (middleware) app.use(middleware);
  app.get('/invoices/:id', (req, res) => {
    res.status(201).set('X-Custom', 'kept').json({ id: req.params.id });
  });
  app.get('/chunks', (req, res) => {
    res.write('one,');
    res.write(Buffer.from('two,'));
    res.end('dGhyZWU=', 'base64');
  });
  app.get('/error', () => {
    throw new Error('application error');
  });
  app.use((error, req, res, _next) => res.status(500).send(error.message));
  return http.createServer(app);
}

function get(port, path) {
  const started = performance.now();
  return new Promise((resolve, reject) => {
    const request = http.get({ host: '127.0.0.1', port, path, agent: false }, async (res) => {
      const chunks = [];
      for await (const chunk of res) chunks.push(chunk);
      const headers = { ...res.headers, date: undefined };
      const answer = { status: res.statusCode, headers, body: Buffer.concat(chunks).toString() };
      resolve({ answer, elapsed: performance.now() - started });
    });
    request.on('error', reject);
  });
}

for (const mode of ['healthy', 'down', 'slow', 'failing', 'rejecting']) {
  test(`responses are unchanged and not delayed when the platform is ${mode}`, async () => {
    const warn = mock.method(console, 'warn', () => {});
    const collector = await startCollector();
    if (mode === 'slow') collector.delay = 30_000;
    const status = { failing: 500, rejecting: 401 }[mode] ?? 202;
    collector.answer = () => [status, {}];
    const url = mode === 'down' ? await closedUrl() : collector.url;

    const plain = build();
    const plainPort = await listen(plain);
    const expected = {};
    for (const path of PATHS) expected[path] = (await get(plainPort, path)).answer;
    await close(plain);

    // Every event is a batch of its own, so the sender is busy during all requests.
    const middleware = guardian({ key: 'agk_test', url, batchSize: 1 });
    const server = build(middleware);
    const port = await listen(server);
    for (let round = 0; round < 15; round += 1) {
      for (const path of PATHS) {
        const { answer, elapsed } = await get(port, path);
        assert.deepEqual(answer, expected[path]);
        assert.ok(elapsed < 1000, 'far below the 3 s timeout and the 30 s delay');
      }
    }
    assert.equal(middleware.stats().captured, 60);
    await middleware.shutdown(0);
    await close(server);
    await collector.close();
    warn.mock.restore();
  });
}
