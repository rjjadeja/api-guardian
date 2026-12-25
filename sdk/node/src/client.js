'use strict';

/* Bounded queue and background sender. */

const { randomUUID } = require('node:crypto');
const { promisify } = require('node:util');
const gzip = promisify(require('node:zlib').gzip);
const { version } = require('../package.json');

const MAX_ATTEMPTS = 8;
const MAX_BACKOFF_MS = 60_000;
const MAX_RETRY_AFTER_MS = 300_000;
const REJECTED_PAUSE_MS = 300_000;
const SHUTDOWN_LIMIT_MS = 2000;
const GZIP_ABOVE = 1024;
const RETRY_STATUS = new Set([429, 500, 502, 503, 504]);

/**
 * @typedef {Record<string, unknown>} Event
 * @typedef {{ status: number, retryAfterMs: number | null }} Reply
 */

/**
 * Milliseconds to wait after failed attempt number `attempt`, counted from zero.
 * @param {number} attempt
 * @param {number | null} retryAfterMs
 */
function backoff(attempt, retryAfterMs) {
  const wait = Math.random() * Math.min(MAX_BACKOFF_MS, 1000 * 2 ** attempt);
  const minimum = Math.min(retryAfterMs ?? 0, MAX_RETRY_AFTER_MS);
  return minimum > wait ? minimum + Math.random() * 1000 : wait;
}

/** @param {string | null} value */
function parseRetryAfter(value) {
  if (!value) return null;
  const milliseconds = /^\d+$/.test(value) ? Number(value) * 1000 : Date.parse(value) - Date.now();
  return Number.isNaN(milliseconds) ? null : Math.max(0, milliseconds);
}

/** @type {Set<Client>} */
const clients = new Set();

// The event loop is empty, so the process is about to end. Timers never keep it alive.
process.once('beforeExit', () => {
  for (const client of clients) void client.shutdown();
});

class Client {
  /** @type {Event[]} */
  #queue = [];
  #captured = 0;
  #sent = 0;
  #dropped = 0;
  #inFlight = 0;
  #pausedUntil = 0;
  #closing = false;
  #deadline = Infinity;
  #lastWarning = -Infinity;
  #keyWarningSent = false;
  /** @type {NodeJS.Timeout | undefined} */
  #timer;
  /** @type {Promise<void> | undefined} */
  #sending;
  /** Ends a wait between two attempts. @type {(() => void) | undefined} */
  #interrupt;
  #config;
  #wait;

  /**
   * @param {import('./config').Config} config
   * @param {{ backoff: typeof backoff }} timing
   */
  constructor(config, timing = { backoff }) {
    this.#config = config;
    this.#wait = timing.backoff;
    clients.add(this);
  }

  /** @param {Event} event */
  submit(event) {
    if (this.#closing) return;
    this.#captured += 1;
    if (Date.now() < this.#pausedUntil) {
      this.#dropped += 1;
      return;
    }
    // The batch in flight counts as well, so memory use has one fixed limit.
    if (this.#queue.length + this.#inFlight >= this.#config.queueSize) {
      this.#dropped += 1;
      if (this.#queue.length === 0) return;
      this.#queue.shift();
    }
    this.#queue.push(event);
    this.#schedule();
  }

  stats() {
    return {
      captured: this.#captured,
      sent: this.#sent,
      dropped: this.#dropped,
      queued: this.#queue.length + this.#inFlight,
    };
  }

  /** Send what is waiting, for at most `limitMs`, and stop. */
  async shutdown(limitMs = SHUTDOWN_LIMIT_MS) {
    if (!this.#closing) {
      this.#closing = true;
      this.#deadline = Date.now() + limitMs;
      this.#interrupt?.();
    }
    /** @type {NodeJS.Timeout | undefined} */
    let limit;
    const expired = new Promise((resolve) => {
      limit = setTimeout(resolve, limitMs);
    });
    await Promise.race([this.#drain(), expired]);
    clearTimeout(limit);
  }

  async #drain() {
    await this.#sending;
    while (this.#queue.length > 0 && Date.now() < this.#deadline) await this.#flush();
  }

  #schedule() {
    if (this.#sending || this.#closing || this.#queue.length === 0) return;
    if (this.#queue.length >= this.#config.batchSize) void this.#flush();
    else if (!this.#timer) {
      this.#timer = setTimeout(() => void this.#flush(), this.#config.flushIntervalMs).unref();
    }
  }

  #flush() {
    clearTimeout(this.#timer);
    this.#timer = undefined;
    this.#sending ??= this.#deliver(this.#queue.splice(0, this.#config.batchSize))
      .catch((error) => {
        this.#settle(this.#inFlight, false);
        this.#warn(`sending failed: ${error instanceof Error ? error.name : 'unknown error'}`);
      })
      .finally(() => {
        this.#sending = undefined;
        this.#schedule();
      });
    return this.#sending;
  }

  /** @param {Event[]} events */
  async #deliver(events) {
    this.#inFlight = events.length;
    const parts = [events];
    for (let part = parts.shift(); part; part = parts.shift()) {
      const status = await this.#send(part);
      if (status === 413 && part.length > 1) {
        const middle = Math.floor(part.length / 2);
        parts.unshift(part.slice(0, middle), part.slice(middle));
        continue;
      }
      this.#settle(part.length, status === 202);
      if (status === 401 || status === 403) return this.#pause();
    }
  }

  /**
   * Send one batch with retries. Resolves to the final status, or null without an answer.
   * @param {Event[]} events
   */
  async #send(events) {
    const { body, headers } = await this.#encode(events);
    /** @type {Reply | null} */
    let reply = null;
    for (let attempt = 0; attempt < MAX_ATTEMPTS; attempt += 1) {
      const timeout = Math.min(this.#config.timeoutMs, this.#deadline - Date.now());
      if (timeout <= 0) break;
      reply = await this.#post(body, headers, timeout);
      if (reply && !RETRY_STATUS.has(reply.status)) {
        if (![202, 401, 403, 413].includes(reply.status)) {
          this.#warn(`the platform rejected a batch with status ${reply.status}`);
        }
        return reply.status;
      }
      if (attempt + 1 < MAX_ATTEMPTS) {
        await this.#sleep(this.#wait(attempt, reply?.retryAfterMs ?? null));
        if (this.#closing) break;
      }
    }
    this.#warn(`the platform cannot be reached, ${events.length} events were dropped`);
    return reply?.status ?? null;
  }

  /** @param {Event[]} events */
  async #encode(events) {
    const document = {
      batch_id: randomUUID(),
      sent_at: new Date().toISOString(),
      sdk: { name: 'node', version },
      events,
    };
    /** @type {Uint8Array<ArrayBuffer>} */
    let body = Buffer.from(JSON.stringify(document));
    /** @type {Record<string, string>} */
    const headers = {
      'Content-Type': 'application/json',
      'User-Agent': `api-guardian-node/${version}`,
      'X-Ingest-Key': this.#config.key,
    };
    if (body.length > GZIP_ABOVE) {
      body = await gzip(body);
      headers['Content-Encoding'] = 'gzip';
    }
    return { body, headers };
  }

  /**
   * @param {Uint8Array<ArrayBuffer>} body
   * @param {Record<string, string>} headers
   * @param {number} timeout
   * @returns {Promise<Reply | null>}
   */
  async #post(body, headers, timeout) {
    try {
      const response = await fetch(`${this.#config.url}/api/v1/ingest`, {
        method: 'POST',
        headers,
        body,
        // A redirect would send the ingestion key to another address.
        redirect: 'manual',
        signal: AbortSignal.timeout(timeout),
      });
      await response.body?.cancel();
      return {
        status: response.status,
        retryAfterMs: parseRetryAfter(response.headers.get('retry-after')),
      };
    } catch {
      return null;
    }
  }

  /** @param {number} milliseconds */
  #sleep(milliseconds) {
    if (this.#closing) return Promise.resolve();
    return new Promise((/** @type {(value?: undefined) => void} */ resolve) => {
      const timer = setTimeout(resolve, milliseconds).unref();
      this.#interrupt = () => {
        clearTimeout(timer);
        resolve();
      };
    });
  }

  /**
   * @param {number} count
   * @param {boolean} sent
   */
  #settle(count, sent) {
    this.#inFlight -= count;
    if (sent) this.#sent += count;
    else this.#dropped += count;
  }

  #pause() {
    this.#settle(this.#inFlight, false);
    this.#dropped += this.#queue.length;
    this.#queue = [];
    this.#pausedUntil = Date.now() + REJECTED_PAUSE_MS;
    if (!this.#keyWarningSent) {
      this.#keyWarningSent = true;
      console.warn(
        'API Guardian: the ingestion key was rejected, events are discarded for 5 minutes',
      );
    }
  }

  /** @param {string} message */
  #warn(message) {
    const now = Date.now();
    if (now - this.#lastWarning < 60_000) return;
    this.#lastWarning = now;
    console.warn(`API Guardian: ${message}`);
  }
}

module.exports = { Client, backoff };
