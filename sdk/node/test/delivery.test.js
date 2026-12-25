'use strict';

/* Queueing, retries and shutdown. */

const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { afterEach, beforeEach, mock, test } = require('node:test');
const { setTimeout: sleep } = require('node:timers/promises');
const { Client, backoff } = require('../src/client');
const { loadConfig } = require('../src/config');
const { closedUrl, eventually, startCollector } = require('./collector');

let collector;
let warn;

beforeEach(async () => {
  collector = await startCollector();
  warn = mock.method(console, 'warn', () => {});
});

afterEach(async () => {
  warn.mock.restore();
  await collector.close();
});

function make(options = {}, timing = undefined) {
  const settings = { key: 'agk_test', url: collector.url, flushIntervalMs: 50, ...options };
  return new Client(loadConfig(settings, {}), timing);
}

function fill(client, count) {
  for (let number = 0; number < count; number += 1) client.submit({ number });
}

/** Retries without waiting, and records what the wait was based on. */
function quick() {
  const waits = [];
  return {
    waits,
    backoff: (attempt, retryAfterMs) => {
      waits.push([attempt, retryAfterMs]);
      return 0;
    },
  };
}

test('a batch is sent when it is full', async () => {
  const client = make({ batchSize: 10, flushIntervalMs: 60_000 });
  fill(client, 25);
  await collector.waitForEvents(20);
  await sleep(100);
  assert.deepEqual(
    collector.requests.map((request) => request.batch.events.length),
    [10, 10],
  );
  assert.deepEqual(client.stats(), { captured: 25, sent: 20, dropped: 0, queued: 5 });
});

test('a batch is sent after the interval, small bodies without compression', async () => {
  fill(make(), 1);
  await collector.waitForEvents(1);
  const [{ batch, headers }] = collector.requests;
  assert.deepEqual(batch.sdk, { name: 'node', version: '1.0.0' });
  assert.equal(headers['content-encoding'], undefined);
});

test('the queue is bounded and drops the oldest events', async () => {
  const client = make({ queueSize: 50, flushIntervalMs: 60_000 });
  // The first batch starts with event 50 and is taken off the queue in the same turn.
  collector.delay = 30_000;
  for (let number = 0; number < 500; number += 1) {
    client.submit({ number });
    assert.ok(client.stats().queued <= 50);
  }
  assert.deepEqual(client.stats(), { captured: 500, sent: 0, dropped: 450, queued: 50 });
});

test('waiting events are dropped from the front', async () => {
  collector.delay = 300;
  const client = make({ queueSize: 20, batchSize: 10 });
  fill(client, 10);
  await collector.waitForEvents(10);
  for (let number = 100; number < 200; number += 1) client.submit({ number });
  await eventually(() => client.stats().sent === 20);
  assert.deepEqual(
    collector.requests[1].batch.events.map((event) => event.number),
    [190, 191, 192, 193, 194, 195, 196, 197, 198, 199],
  );
});

for (const status of [429, 500, 502, 503, 504]) {
  test(`status ${status} is retried with the same batch`, async () => {
    collector.answer = () =>
      collector.requests.length < 3 ? [status, { 'Retry-After': '7' }] : [202, {}];
    const timing = quick();
    const client = make({}, timing);
    fill(client, 2);
    await eventually(() => client.stats().sent === 2);
    assert.equal(collector.requests.length, 3);
    assert.equal(new Set(collector.requests.map((r) => r.raw.toString('hex'))).size, 1);
    assert.deepEqual(timing.waits, [
      [0, 7000],
      [1, 7000],
    ]);
  });
}

test('a batch is dropped after eight attempts, with at most one warning a minute', async () => {
  collector.answer = () => [503, {}];
  const client = make({}, quick());
  fill(client, 2);
  await eventually(() => client.stats().dropped === 2);
  fill(client, 2);
  await eventually(() => client.stats().dropped === 4);
  assert.equal(collector.requests.length, 16);
  assert.equal(warn.mock.callCount(), 1);
});

test('backoff grows, has jitter and respects Retry-After', () => {
  for (let attempt = 0; attempt < 12; attempt += 1) {
    const limit = Math.min(60_000, 1000 * 2 ** attempt);
    const waits = Array.from({ length: 200 }, () => backoff(attempt, null));
    assert.ok(waits.every((wait) => wait >= 0 && wait <= limit));
    assert.ok(Math.max(...waits) > limit / 2);
    assert.ok(new Set(waits).size > 100);
  }
  for (let count = 0; count < 100; count += 1) {
    const wait = backoff(0, 20_000);
    assert.ok(wait >= 20_000 && wait <= 21_000);
  }
  assert.ok(backoff(0, 1e12) <= 301_000);
});

for (const status of [401, 403]) {
  test(`status ${status} pauses capture for five minutes`, async () => {
    collector.answer = () => [status, {}];
    const client = make();
    fill(client, 5);
    await eventually(() => client.stats().dropped === 5);
    fill(client, 5);
    await sleep(150);
    assert.deepEqual(client.stats(), { captured: 10, sent: 0, dropped: 10, queued: 0 });
    assert.equal(collector.requests.length, 1);

    collector.answer = () => [202, {}];
    const later = Date.now() + 301_000;
    const clock = mock.method(Date, 'now', () => later);
    fill(client, 1);
    clock.mock.restore();
    await eventually(() => client.stats().sent === 1);
    assert.equal(warn.mock.callCount(), 1);
  });
}

test('a batch that is too large is split', async () => {
  collector.answer = ({ batch }) => [batch.events.length > 2 ? 413 : 202, {}];
  const client = make({ batchSize: 8 });
  fill(client, 8);
  await eventually(() => client.stats().sent === 8);
  const accepted = collector.requests.filter(({ batch }) => batch.events.length <= 2);
  assert.deepEqual(
    accepted.flatMap(({ batch }) => batch.events.map((event) => event.number)),
    [0, 1, 2, 3, 4, 5, 6, 7],
  );
  const ids = new Set(collector.requests.map(({ batch }) => batch.batch_id));
  assert.equal(ids.size, collector.requests.length);
});

test('a single event that is too large is dropped', async () => {
  collector.answer = () => [413, {}];
  const client = make();
  fill(client, 2);
  await eventually(() => client.stats().dropped === 2);
  assert.equal(collector.requests.length, 3);
});

test('other client errors and redirects are not retried', async () => {
  for (const answer of [
    [422, {}],
    [302, { Location: `${collector.url}/elsewhere` }],
  ]) {
    collector.requests.length = 0;
    collector.answer = () => answer;
    const client = make();
    fill(client, 1);
    await eventually(() => client.stats().dropped === 1);
    assert.deepEqual(
      collector.requests.map((request) => request.path),
      ['/api/v1/ingest'],
    );
  }
});

test('shutdown sends what is waiting', async () => {
  const client = make({ flushIntervalMs: 60_000, batchSize: 10 });
  fill(client, 25);
  await client.shutdown();
  assert.deepEqual(client.stats(), { captured: 25, sent: 25, dropped: 0, queued: 0 });
});

for (const mode of ['down', 'slow', 'retrying']) {
  test(`shutdown is limited to two seconds when the platform is ${mode}`, async () => {
    if (mode === 'slow') collector.delay = 30_000;
    collector.answer = () => [503, { 'Retry-After': '60' }];
    const client = make({ url: mode === 'down' ? await closedUrl() : collector.url });
    fill(client, 5);
    await sleep(200);
    const started = Date.now();
    await client.shutdown();
    assert.ok(Date.now() - started < 2500);
  });
}

test('a process with waiting events flushes them and ends on its own', async () => {
  const script = `
    const { Client } = require('./src/client');
    const { loadConfig } = require('./src/config');
    const client = new Client(loadConfig({ key: 'agk_test', url: '${collector.url}' }));
    client.submit({ number: 1 });
  `;
  const child = spawn(process.execPath, ['-e', script], { cwd: `${__dirname}/..` });
  const [code] = await new Promise((resolve) => child.on('exit', (...args) => resolve(args)));
  assert.equal(code, 0);
  assert.deepEqual(collector.events(), [{ number: 1 }]);
});
