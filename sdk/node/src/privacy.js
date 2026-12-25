'use strict';

/*
 * Pseudonyms, address handling and the local comparison of identifiers. Everything that could
 * identify a person or a record passes through this module, and only its results are ever put
 * into an event.
 */

const { createHmac } = require('node:crypto');
const { isIPv4, isIPv6 } = require('node:net');

const SALT_LABEL = 'api-guardian/pseudonym/v1';
const PLAIN_ID = /^[A-Za-z0-9_.:@-]{1,64}$/;
const INTEGER = /^-?[0-9]{1,40}$/;

/**
 * @param {string} key
 * @param {string} value
 */
function hmac(key, value) {
  return createHmac('sha256', Buffer.from(key, 'utf8')).update(value, 'utf8').digest('hex');
}

/** @param {string} key */
function deriveSalt(key) {
  return hmac(key, SALT_LABEL);
}

/**
 * @param {string} salt
 * @param {string} value
 */
function pseudonym(salt, value) {
  return hmac(salt, value).slice(0, 16);
}

/**
 * @param {string} salt
 * @param {string} value
 * @param {boolean} hashed
 */
function clientIdentifier(salt, value, hashed) {
  return !hashed && PLAIN_ID.test(value) ? value : pseudonym(salt, value);
}

/** The URL parser gives the canonical short form. @param {string} address */
function shortIpv6(address) {
  return new URL(`http://[${address}]`).hostname.slice(1, -1);
}

/** @param {string} address canonical IPv6 address */
function groups(address) {
  const [head, tail] = address.split('::');
  const left = head ? head.split(':') : [];
  if (tail === undefined) return left;
  const right = tail ? tail.split(':') : [];
  return [...left, ...Array(8 - left.length - right.length).fill('0'), ...right];
}

/**
 * Return a canonical address, or null when the text is not an address.
 * @param {string | null | undefined} raw
 * @param {boolean} truncate
 * @returns {string | null}
 */
function normalizeIp(raw, truncate) {
  let text = (raw ?? '').trim();
  if (text.startsWith('[')) text = text.slice(1).split(']')[0];
  else if (text.split(':').length === 2) text = text.split(':')[0];
  text = text.split('%')[0];

  if (isIPv6(text)) {
    const parts = groups(shortIpv6(text));
    const mapped = parts.slice(0, 5).every((part) => part === '0') && parts[5] === 'ffff';
    if (!mapped) {
      return truncate ? shortIpv6(`${parts.slice(0, 3).join(':')}::`) : shortIpv6(text);
    }
    text = parts
      .slice(6)
      .map((part) => parseInt(part, 16))
      .map((value) => `${value >> 8}.${value & 255}`)
      .join('.');
  }
  if (!isIPv4(text)) return null;
  return truncate ? text.replace(/\d+$/, '0') : text;
}

/** Remembers the last numeric identifier per actor and route, in memory only. */
class SequenceTracker {
  /** @type {Map<string, bigint>} */
  #last = new Map();
  #capacity;

  constructor(capacity = 1000) {
    this.#capacity = capacity;
  }

  /**
   * @param {string | null} actor
   * @param {string} route
   * @param {string | null} value
   * @returns {boolean | null}
   */
  observe(actor, route, value) {
    if (actor === null || value === null || !INTEGER.test(value)) return null;
    const entry = `${actor}\n${route}`;
    const number = BigInt(value);
    const previous = this.#last.get(entry);
    this.#last.delete(entry);
    this.#last.set(entry, number);
    if (this.#last.size > this.#capacity) {
      this.#last.delete(/** @type {string} */ (this.#last.keys().next().value));
    }
    if (previous === undefined) return null;
    const difference = number > previous ? number - previous : previous - number;
    return difference >= 1n && difference <= 10n;
  }

  get size() {
    return this.#last.size;
  }
}

module.exports = { SequenceTracker, clientIdentifier, deriveSalt, normalizeIp, pseudonym };
