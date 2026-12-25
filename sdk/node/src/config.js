'use strict';

const { deriveSalt } = require('./privacy');

const DEFAULT_URL = 'http://localhost:8083';
const MAX_BATCH_SIZE = 500;
const FALSE = new Set(['false', '0', 'off', 'no']);
const TRUE = new Set(['true', '1', 'on', 'yes']);

/** Capture stays off. The message is a warning for the log, or empty when it was asked for. */
class CaptureDisabled extends Error {}

/** @param {string | undefined} raw */
function flag(raw) {
  const value = (raw ?? '').trim().toLowerCase();
  if (FALSE.has(value)) return false;
  return TRUE.has(value) ? true : undefined;
}

/**
 * @param {number | undefined} value
 * @param {number} fallback
 * @param {number} minimum
 */
function number(value, fallback, minimum) {
  const result = value === undefined ? fallback : Number(value);
  if (!Number.isFinite(result)) throw new CaptureDisabled('a numeric option is not a number');
  return Math.max(minimum, Math.floor(result));
}

/** @param {string} url */
function isHttpUrl(url) {
  try {
    return ['http:', 'https:'].includes(new URL(url).protocol);
  } catch {
    return false;
  }
}

/**
 * @param {import('./index').GuardianOptions} options
 * @param {Record<string, string | undefined>} env
 */
function loadConfig(options = {}, env = process.env) {
  // The variable wins over code, so an operator can switch capture off without a release.
  if (!(flag(env.API_GUARDIAN_ENABLED) ?? options.enabled ?? true)) throw new CaptureDisabled('');

  const key = String(options.key || env.API_GUARDIAN_KEY || '').trim();
  if (!key) {
    throw new CaptureDisabled('API_GUARDIAN_KEY is not set, no request metadata is captured');
  }
  if (!/^[\x20-\x7e]+$/.test(key)) {
    throw new CaptureDisabled('the ingestion key is not valid, no request metadata is captured');
  }
  const url = String(options.url || env.API_GUARDIAN_URL || DEFAULT_URL)
    .trim()
    .replace(/\/+$/, '');
  if (!isHttpUrl(url)) {
    throw new CaptureDisabled('the API Guardian URL is not valid, no request metadata is captured');
  }
  const queueSize = number(options.queueSize, 10_000, 1);
  return {
    key,
    url,
    hashSalt: options.hashSalt || env.API_GUARDIAN_HASH_SALT || deriveSalt(key),
    hashClientId: options.hashClientId ?? true,
    truncateIp: options.truncateIp ?? flag(env.API_GUARDIAN_TRUNCATE_IP) ?? false,
    trustProxy: options.trustProxy ?? flag(env.API_GUARDIAN_TRUST_PROXY) ?? false,
    clientId: options.clientId,
    ownerId: options.ownerId,
    authenticated: options.authenticated,
    credentialCookies: new Set(options.credentialCookies),
    excludeRoutes: new Set(options.excludeRoutes),
    queueSize,
    batchSize: Math.min(number(options.batchSize, 200, 1), MAX_BATCH_SIZE, queueSize),
    flushIntervalMs: number(options.flushIntervalMs, 5000, 50),
    timeoutMs: number(options.timeoutMs, 3000, 50),
  };
}

/** @typedef {ReturnType<typeof loadConfig>} Config */

module.exports = { CaptureDisabled, loadConfig };
