import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import type { Evidence } from '../api/types';
import { formatExpected, formatValue } from '../lib/format';
import { formatTime } from '../lib/time';
import { timeTicks } from './ticks';

interface Row {
  at: number;
  observed: number;
  usual: [number, number] | null;
}

export function evidenceRows(evidence: Evidence[]): Row[] {
  return evidence.map((item) => ({
    at: Date.parse(item.window_end),
    observed: item.observed,
    usual:
      item.expected_low === null && item.expected_high === null
        ? null
        : [item.expected_low ?? 0, item.expected_high ?? item.expected_low ?? 0],
  }));
}

/** The observed value in each firing window, over the band that is usual at that time. */
export function EvidenceChart({ evidence, unit }: { evidence: Evidence[]; unit: string }) {
  const rows = evidenceRows(evidence);
  const hasUsual = rows.some((row) => row.usual !== null);
  const first = rows[0]?.at ?? 0;
  const last = rows.at(-1)?.at ?? 0;
  return (
    <figure className="chart">
      <figcaption className="chart__head">
        <h3>Observed in each window</h3>
        {hasUsual && (
          <ul className="legend">
            <li>
              <span className="legend__line" style={{ background: 'var(--critical)' }} />
              Observed
            </li>
            <li>
              <span className="legend__box" style={{ background: 'var(--usual)' }} />
              Usual range
            </li>
          </ul>
        )}
      </figcaption>
      <ResponsiveContainer width="100%" height={170}>
        <ComposedChart data={rows} margin={{ top: 6, right: 8, bottom: 0, left: 0 }}>
          <CartesianGrid vertical={false} stroke="var(--grid)" />
          <XAxis
            dataKey="at"
            type="number"
            domain={['dataMin', 'dataMax']}
            ticks={timeTicks(first, last, 6)}
            tickFormatter={formatTime}
            tick={{ fill: 'var(--ink-3)', fontSize: 11.5 }}
            tickLine={false}
            axisLine={{ stroke: 'var(--axis)' }}
          />
          <YAxis
            width={60}
            tickCount={4}
            domain={[0, 'auto']}
            tickFormatter={(value: number) => formatValue(value, unit)}
            tick={{ fill: 'var(--ink-3)', fontSize: 11.5 }}
            tickLine={false}
            axisLine={false}
          />
          <Tooltip
            isAnimationActive={false}
            cursor={{ stroke: 'var(--ink-3)', strokeWidth: 1 }}
            content={({ active, payload }) => {
              const row = payload[0]?.payload as Row | undefined;
              if (!active || !row) return null;
              return (
                <div className="chart-tip">
                  <p className="muted">Window until {formatTime(row.at)}</p>
                  <p>
                    <strong>{formatValue(row.observed, unit)}</strong> observed
                  </p>
                  {row.usual && <p>{formatExpected(row.usual[0], row.usual[1], unit)} usual</p>}
                </div>
              );
            }}
          />
          <Area
            dataKey="usual"
            stroke="none"
            fill="var(--usual)"
            fillOpacity={0.7}
            isAnimationActive={false}
            activeDot={false}
          />
          <Line
            dataKey="observed"
            stroke="var(--critical)"
            strokeWidth={2}
            isAnimationActive={false}
            dot={rows.length <= 12 ? { r: 3, fill: 'var(--critical)', strokeWidth: 0 } : false}
            activeDot={{ r: 4, stroke: 'var(--surface)', strokeWidth: 2 }}
          />
        </ComposedChart>
      </ResponsiveContainer>
    </figure>
  );
}
