import { expect, it } from 'vitest';
import type { MetricPoint } from '../api/types';
import { completeOnly, toRows, uncoveredGaps } from './series';
import { timeTicks } from './ticks';

const START = Date.parse('2026-01-05T12:00:00Z');
const point = (minute: number, covered = true): MetricPoint => ({
  ts: new Date(START + minute * 60_000).toISOString(),
  covered,
  request_count: covered ? 300 : 0,
  count_2xx: 0,
  count_3xx: 0,
  count_4xx: 10,
  count_5xx: 5,
  auth_failure_count: 0,
  p50_ms: null,
  p95_ms: null,
  p99_ms: null,
});

it('shows counts as a rate per minute for every step', () => {
  expect(toRows([point(0)], 300)[0]).toMatchObject({ requests: 60, errors4xx: 2, errors5xx: 1 });
});

it('leaves a gap where the platform was not running, instead of a drop to zero', () => {
  expect(toRows([point(0, false)], 60)[0]?.requests).toBeNull();
  const gaps = uncoveredGaps(
    [point(0), point(1, false), point(2, false), point(3), point(4, false)],
    60,
  );
  expect(gaps).toEqual([
    { from: START + 60_000, to: START + 180_000 },
    { from: START + 240_000, to: START + 300_000 },
  ]);
});

it('leaves out the bucket that is still filling up', () => {
  expect(completeOnly([point(0), point(1)], 60, START + 90_000)).toHaveLength(1);
});

it('puts a small number of ticks on round times', () => {
  const ticks = timeTicks(START + 13_000, START + 3_600_000);
  expect(ticks.length).toBeLessThanOrEqual(7);
  expect(ticks.every((at) => at % 600_000 === 0)).toBe(true);
});
