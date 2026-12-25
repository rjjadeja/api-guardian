import type { Recommendation } from '../../api/types';
import { formatNumber } from '../../lib/format';

/** Where the limit lies compared with what clients really do. */
export function LimitScale({ item }: { item: Recommendation }) {
  const { p50_per_minute: p50, p995_per_minute: p995, max_per_minute: max } = item;
  const limit = item.limit_per_minute;
  const top = Math.max(max, limit) * 1.04;
  const place = (value: number) => `${(value / top) * 100}%`;
  const affected = item.affected_client_minutes;
  return (
    <div className="scale">
      <div
        className="scale__plot"
        role="img"
        aria-label={`Half of the samples are at or below ${formatNumber(p50)}, 99.5 percent at or below ${formatNumber(p995)}, the highest is ${formatNumber(max)}. The limit is ${formatNumber(limit)}.`}
      >
        <span className="scale__max" style={{ width: place(max) }} />
        <span className="scale__p995" style={{ width: place(p995) }} />
        <span className="scale__p50" style={{ width: place(p50) }} />
        <span className="scale__limit" style={{ left: place(limit) }} />
      </div>
      <p className="muted small num">
        median {formatNumber(p50)}, 99.5% {formatNumber(p995)}, highest {formatNumber(max)}
      </p>
      <p className="muted small num">
        {affected === 0
          ? 'No past sample is above the limit'
          : `${formatNumber(affected)} of ${formatNumber(item.client_minutes)} past samples are above the limit`}
      </p>
    </div>
  );
}
