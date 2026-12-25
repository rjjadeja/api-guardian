'use strict';

const http = require('node:http');
const net = require('node:net');
const { gunzipSync } = require('node:zlib');
const { setTimeout: sleep } = require('node:timers/promises');

/**
 * A real HTTP server that records the exact bytes it receives.
 * `answer` returns `[status, headers]`; `delay` holds every answer back.
 */
async function startCollector() {
  const requests = [];
  const collector = { url: '', requests, answer: () => [202, {}], delay: 0 };
  const server = http.createServer(async (req, res) => {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const raw = Buffer.concat(chunks);
    const text = (req.headers['content-encoding'] === 'gzip' ? gunzipSync(raw) : raw).toString();
    const received = { path: req.url, headers: req.headers, raw, text, batch: JSON.parse(text) };
    requests.push(received);
    const [status, headers] = collector.answer(received);
    if (collector.delay) await sleep(collector.delay, undefined, { ref: false });
    res.writeHead(status, headers).end();
  });
  collector.url = `http://127.0.0.1:${await listen(server)}`;
  collector.events = () => requests.flatMap((request) => request.batch.events);
  collector.waitForEvents = async (count) => {
    await eventually(() => collector.events().length >= count);
    return collector.events();
  };
  collector.close = () => close(server);
  return collector;
}

async function listen(server) {
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  return server.address().port;
}

async function close(server) {
  server.closeAllConnections();
  await new Promise((resolve) => server.close(resolve));
}

async function eventually(condition, limitMs = 10_000) {
  const end = Date.now() + limitMs;
  while (!condition()) {
    if (Date.now() > end) throw new Error('condition was not met in time');
    await sleep(10);
  }
}

/** An address on which nothing listens. */
async function closedUrl() {
  const server = net.createServer();
  const port = await listen(server);
  await new Promise((resolve) => server.close(resolve));
  return `http://127.0.0.1:${port}`;
}

module.exports = { close, closedUrl, eventually, listen, startCollector };
