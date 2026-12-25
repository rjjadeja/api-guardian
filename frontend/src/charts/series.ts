import type { MetricPoint } from '../api/types';

/** One bucket, ready to draw. Null leaves a gap in the line. */
export interface ChartRow {
  at: number;
  requests: number | null;
  errors4xx: number | null;
  errors5xx: number | null;
  p50: number | null;
  p95: number | null;
  p99: number | null;
}

/** Counts become a rate per minute, so that the scale does not change with the range. */
export function toRows(points: MetricPoint[], step: number): ChartRow[] {
  const minutes = step / 60;
  return points.map((point) => {
    const rate = (count: number) => (point.covered ? count / minutes : null);
    return {
      at: Date.parse(point.ts),
      requests: rate(point.request_count),
      errors4xx: rate(point.count_4xx),
      errors5xx: rate(point.count_5xx),
      p50: point.p50_ms,
      p95: point.p95_ms,
      p99: point.p99_ms,
    };
  });
}

export interface Gap {
  from: number;
  to: number;
}

/** Periods in which the platform was not running, as opposed to periods without traffic. */
export function uncoveredGaps(points: MetricPoint[], step: number): Gap[] {
  const gaps: Gap[] = [];
  for (const point of points) {
    if (point.covered) continue;
    const from = Date.parse(point.ts);
    const to = from + step * 1000;
    const last = gaps.at(-1);
    if (last?.to === from) last.to = to;
    else gaps.push({ from, to });
  }
  return gaps;
}

/** The last bucket is still filling up. Drawing it would look like a drop in traffic. */
export function completeOnly(points: MetricPoint[], step: number, now = Date.now()) {
  return points.filter((point) => Date.parse(point.ts) + step * 1000 <= now);
}
