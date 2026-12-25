'use strict';

/* Express middleware that records metadata of each request after the response was sent. */

const { Client } = require('./client');
const { CaptureDisabled, loadConfig } = require('./config');
const { SequenceTracker, clientIdentifier, normalizeIp, pseudonym } = require('./privacy');
const { describeRoute } = require('./routes');

const METHODS = new Set(['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE']);
const MAX_LATENCY_MS = 600_000;
const NO_STATS = { captured: 0, sent: 0, dropped: 0, queued: 0 };

/**
 * @typedef {import('node:http').IncomingMessage & import('./routes').RoutedRequest} Request
 * @typedef {import('node:http').ServerResponse} Response
 */

/**
 * @param {import('./index').GuardianOptions} [options]
 * @returns {import('./index').GuardianMiddleware}
 */
function guardian(options) {
  const recorder = createRecorder(options);

  /** @type {(req: Request, res: Response, next: (error?: unknown) => void) => void} */
  const middleware = (req, res, next) => {
    try {
      if (recorder && METHODS.has(req.method ?? '')) recorder.observe(req, res);
    } catch {
      // Monitoring must never affect the request.
    }
    next();
  };
  return Object.assign(middleware, {
    stats: () => recorder?.client.stats() ?? { ...NO_STATS },
    shutdown: async (/** @type {number | undefined} */ limitMs) =>
      recorder?.client.shutdown(limitMs),
  });
}

/** @param {import('./index').GuardianOptions} [options] */
function createRecorder(options) {
  try {
    return new Recorder(loadConfig(options));
  } catch (error) {
    if (!(error instanceof CaptureDisabled)) {
      console.warn('API Guardian: capture is off, an option is not valid');
    } else if (error.message) {
      console.warn(`API Guardian: ${error.message}`);
    }
    return null;
  }
}

class Recorder {
  #config;
  #sequences = new SequenceTracker();

  /** @param {import('./config').Config} config */
  constructor(config) {
    this.#config = config;
    this.client = new Client(config);
  }

  /**
   * @param {Request} req
   * @param {Response} res
   */
  observe(req, res) {
    const ts = new Date().toISOString();
    const started = process.hrtime.bigint();
    // The peer address is gone once the connection is closed.
    const peer = req.socket.remoteAddress;
    const size = countBytes(res);
    let recorded = false;

    const record = () => {
      if (recorded) return;
      recorded = true;
      try {
        // Without headers the client went away before the application answered.
        if (!res.headersSent || isEventStream(res)) return;
        const latency = Number(process.hrtime.bigint() - started) / 1e6;
        const event = this.#event(req, res, { ts, latency, peer, size: size() });
        if (event) this.client.submit(event);
      } catch {
        // Monitoring must never affect the application.
      }
    };
    res.once('finish', record);
    res.once('close', record);
  }

  /**
   * @param {Request} req
   * @param {Response} res
   * @param {{ ts: string, latency: number, peer: string | undefined, size: number }} seen
   */
  #event(req, res, { ts, latency, peer, size }) {
    const config = this.#config;
    const { route, resource } = describeRoute(req);
    if (config.excludeRoutes.has(route)) return null;

    const client = text(call(config.clientId, req));
    const clientId = client && clientIdentifier(config.hashSalt, client, config.hashClientId);
    const owner = text(call(config.ownerId, req));
    const ip = this.#ip(req, peer);
    const credentials = this.#credentialsPresent(req);
    return {
      ts,
      method: req.method,
      route,
      status: res.statusCode,
      latency_ms: Math.round(Math.min(latency, MAX_LATENCY_MS) * 100) / 100,
      response_bytes: req.method === 'HEAD' ? 0 : size,
      client_id: clientId,
      ip,
      credentials_present: credentials,
      authenticated: this.#authenticated(req, credentials, res.statusCode),
      owner_id: owner && pseudonym(config.hashSalt, owner),
      resource_hash: resource && pseudonym(config.hashSalt, resource),
      resource_sequential: this.#sequences.observe(clientId ?? ip, route, resource),
    };
  }

  /**
   * @param {Request} req
   * @param {boolean} credentials
   * @param {number} status
   */
  #authenticated(req, credentials, status) {
    if (this.#config.authenticated) {
      const decision = call(this.#config.authenticated, req);
      return decision === null || decision === undefined ? null : Boolean(decision);
    }
    return credentials ? status !== 401 : null;
  }

  /** @param {Request} req */
  #credentialsPresent(req) {
    if ('authorization' in req.headers || 'x-api-key' in req.headers) return true;
    const names = this.#config.credentialCookies;
    if (names.size === 0) return false;
    const cookies = (req.headers.cookie ?? '').split(';');
    return cookies.some((pair) => names.has(pair.split('=')[0].trim()));
  }

  /**
   * @param {Request} req
   * @param {string | undefined} peer
   */
  #ip(req, peer) {
    const { trustProxy, truncateIp } = this.#config;
    if (trustProxy) {
      const forwarded = String(req.headers['x-forwarded-for'] ?? '').split(',');
      const address = normalizeIp(forwarded.at(-1), truncateIp);
      if (address) return address;
    }
    return normalizeIp(peer, truncateIp);
  }
}

/**
 * Count body bytes on their way out. Arguments and results of both methods stay as they are.
 * @param {Response} res
 */
function countBytes(res) {
  let total = 0;
  let nested = false;
  for (const name of /** @type {const} */ (['write', 'end'])) {
    const original = /** @type {(...args: any[]) => any} */ (res[name]);
    /** @type {any} */ (res)[name] = function (/** @type {any[]} */ ...args) {
      const [chunk, encoding] = args;
      // Some response classes call write() from end().
      if (nested) return original.apply(this, args);
      if (typeof chunk === 'string') {
        total += Buffer.byteLength(
          chunk,
          typeof encoding === 'string' ? toEncoding(encoding) : 'utf8',
        );
      } else if (chunk instanceof Uint8Array) {
        total += chunk.byteLength;
      }
      nested = true;
      try {
        return original.apply(this, args);
      } finally {
        nested = false;
      }
    };
  }
  return () => total;
}

/** @param {string} encoding */
function toEncoding(encoding) {
  return Buffer.isEncoding(encoding) ? encoding : 'utf8';
}

/** @param {Response} res */
function isEventStream(res) {
  const type = res.getHeader('content-type');
  if (type !== undefined) return /^text\/event-stream/i.test(String(type));
  // Headers given to writeHead() directly are only found in the text that was sent.
  const sent = /** @type {{ _header?: unknown }} */ (/** @type {unknown} */ (res))._header;
  return /^content-type:\s*text\/event-stream/im.test(String(sent ?? ''));
}

/**
 * @param {((req: any) => unknown) | undefined} hook
 * @param {Request} req
 */
function call(hook, req) {
  if (!hook) return null;
  try {
    const value = hook(req);
    if (value instanceof Promise) {
      // Hooks must be plain functions. A rejection here must not become an unhandled one.
      value.catch(() => {});
      return null;
    }
    return value;
  } catch {
    return null;
  }
}

/** @param {unknown} value */
function text(value) {
  return value === null || value === undefined ? null : String(value) || null;
}

module.exports = { guardian };
