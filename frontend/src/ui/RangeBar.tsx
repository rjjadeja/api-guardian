import { formatExpected, formatValue } from '../lib/format';

interface Props {
  observed: number;
  low: number | null;
  high: number | null;
  unit: string | null;
}

/** The observed value on one scale with its usual range. */
export function RangeBar({ observed, low, high, unit }: Props) {
  const expected = formatExpected(low, high, unit);
  if (expected === null) return null;
  const from = low ?? 0;
  const to = high ?? from;
  const maximum = Math.max(observed, to, from) * 1.06 || 1;
  const place = (value: number) => `${Math.min(100, Math.max(0, (value / maximum) * 100))}%`;
  return (
    <div
      className="range"
      role="img"
      aria-label={`Observed ${formatValue(observed, unit)}, usually ${expected}`}
    >
      <div className="range__track" />
      <div
        className="range__usual"
        style={{ left: place(from), width: `calc(${place(to)} - ${place(from)})` }}
      />
      <div className="range__value" style={{ left: place(observed) }} />
    </div>
  );
}
