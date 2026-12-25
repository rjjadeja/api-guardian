'use strict';

const assert = require('node:assert/strict');
const { test } = require('node:test');
const vectors = require('../../test-vectors/privacy.json');
const {
  SequenceTracker,
  clientIdentifier,
  deriveSalt,
  normalizeIp,
  pseudonym,
} = require('../src/privacy');

test('derived salt matches the shared vectors', () => {
  for (const { key, salt } of vectors.derived_salt) assert.equal(deriveSalt(key), salt);
});

test('pseudonyms match the shared vectors', () => {
  assert.ok(vectors.pseudonym.length >= 30);
  for (const { salt, value, hash } of vectors.pseudonym) {
    assert.equal(pseudonym(salt, value), hash, JSON.stringify(value));
  }
});

test('client identifiers without hashing match the shared vectors', () => {
  for (const { salt, value, expected } of vectors.client_identifier_without_hashing) {
    assert.equal(clientIdentifier(salt, value, false), expected);
  }
});

test('addresses match the shared vectors', () => {
  for (const { input, full, truncated } of vectors.ip) {
    assert.equal(normalizeIp(input, false), full, input);
    assert.equal(normalizeIp(input, true), truncated, input);
  }
});

test('sequences match the shared vectors', () => {
  for (const steps of vectors.sequence) {
    const tracker = new SequenceTracker();
    for (const { actor, route, value, expected } of steps) {
      assert.equal(tracker.observe(actor, route, value), expected, `${actor} ${route} ${value}`);
    }
  }
});

test('the sequence tracker forgets the least recently used entry', () => {
  const tracker = new SequenceTracker(2);
  tracker.observe('a', '/x', '1');
  tracker.observe('b', '/x', '1');
  tracker.observe('a', '/x', '2');
  tracker.observe('c', '/x', '1');
  assert.equal(tracker.size, 2);
  assert.equal(tracker.observe('a', '/x', '3'), true);
  assert.equal(tracker.observe('b', '/x', '2'), null);
});
