import { expect, it } from 'vitest';
import { createWorld, INCIDENT_ID } from '../../mocks/world';
import { buildCascade } from './cascade';

const NOW = Date.now();

function incident() {
  const found = createWorld(NOW).incidents.find((item) => item.id === INCIDENT_ID);
  if (!found) throw new Error('missing incident');
  return found;
}

it('orders the endpoints by the start of their first pattern', () => {
  const cascade = buildCascade(incident(), NOW);
  expect(
    cascade?.lanes.map((lane) => [lane.label, lane.delayMinutes, lane.firstToDegrade]),
  ).toEqual([
    ['GET /customers/{id}', 0, true],
    ['GET /invoices/{id}', 3, false],
    ['POST /payments', 4, false],
    ['GET /invoices', 5, false],
  ]);
  expect(cascade?.lanes.every((lane) => lane.bars.length === 2)).toBe(true);
});

it('keeps every mark inside the axis and shows the traffic change before the first lane', () => {
  const cascade = buildCascade(incident(), NOW);
  const bars = cascade?.lanes.flatMap((lane) => lane.bars) ?? [];
  for (const bar of bars) {
    expect(bar.left).toBeGreaterThanOrEqual(0);
    expect(bar.left + bar.width).toBeLessThanOrEqual(1.000001);
    expect(bar.detectedAt).toBeGreaterThan(bar.left);
    expect(bar.continuing).toBe(true);
  }
  expect(cascade?.markers[0]?.position).toBeLessThan(bars[0]?.left ?? 0);
});

it('has nothing to draw without detections', () => {
  expect(buildCascade({ ...incident(), detections: [] })).toBeNull();
});
