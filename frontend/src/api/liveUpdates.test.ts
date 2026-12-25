import { QueryClient } from '@tanstack/react-query';
import { expect, it, vi } from 'vitest';
import { buildPoints, createWorld, SERVICE_ID } from '../mocks/world';
import { applyServerEvent, mergeMinute } from './liveUpdates';
import { keys } from './queries';

const NOW = Date.parse('2026-01-05T12:00:30Z');
const points = buildPoints(NOW - 5 * 60_000, NOW, 60, NOW);
const update = (minute: string) => ({
  minute,
  request_count: 999,
  error_count: 9,
  count_4xx: 7,
  p50_ms: 45,
  p95_ms: 321,
  p99_ms: 654,
});

it('updates the running minute in place and keeps the figures that are not in the message', () => {
  const last = points.at(-1);
  const merged = mergeMinute(points, update('2026-01-05T12:00:00Z'));
  expect(merged).toHaveLength(points.length);
  expect(merged.at(-1)).toMatchObject({
    request_count: 999,
    count_5xx: 9,
    p95_ms: 321,
    count_4xx: 7,
    p50_ms: 45,
    p99_ms: 654,
    auth_failure_count: last?.auth_failure_count,
  });
});

it('adds a new minute and ignores one that is too old', () => {
  const merged = mergeMinute(points, update('2026-01-05T12:01:00Z'));
  expect(merged).toHaveLength(points.length + 1);
  expect(merged.at(-1)).toMatchObject({ count_2xx: 983, count_4xx: 7, count_5xx: 9 });
  expect(mergeMinute(points, update('2026-01-05T11:00:00Z'))).toBe(points);
});

it('replaces a changed detection in every loaded list', () => {
  const client = new QueryClient();
  const [detection, other] = createWorld().detections;
  const key = [...keys.detections, 'list', { page: 1 }];
  client.setQueryData(key, { items: [detection, other] });
  applyServerEvent(client, SERVICE_ID, {
    id: '1',
    event: 'detection',
    data: JSON.stringify({ action: 'updated', detection: { ...detection, severity: 'LOW' } }),
  });
  expect(client.getQueryData(key)).toEqual({
    items: [{ ...detection, severity: 'LOW' }, other],
  });
});

it('reloads everything after a reset and survives broken data', () => {
  const client = new QueryClient();
  const invalidate = vi.spyOn(client, 'invalidateQueries');
  applyServerEvent(client, SERVICE_ID, { id: null, event: 'metrics', data: '{broken' });
  expect(invalidate).not.toHaveBeenCalled();
  applyServerEvent(client, SERVICE_ID, { id: null, event: 'reset', data: '{}' });
  expect(invalidate).toHaveBeenCalledWith({ queryKey: keys.detections });
});
