import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ReferenceArea,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { formatDateTime, formatDay, formatTime } from '../lib/time';
import type { ChartRow, Gap } from './series';
import { timeTicks } from './ticks';

export interface Series {
  key: Exclude<keyof ChartRow, 'at'>;
  label: string;
  color: string;
  area?: boolean;
}

interface Props {
  title: string;
  rows: ChartRow[];
  series: Series[];
  gaps: Gap[];
  format: (value: number) => string;
  height: number;
  /** Only the lowest chart of a group shows the time. */
  timeAxis?: boolean;
}

const DAY = 86_400_000;

export function TimeSeries({ title, rows, series, gaps, format, height, timeAxis = false }: Props) {
  const first = rows[0]?.at ?? 0;
  const last = rows.at(-1)?.at ?? 0;
  const formatTick = last - first > 2 * DAY ? formatDay : formatTime;
  return (
    <figure className="chart">
      <figcaption className="chart__head">
        <h3>{title}</h3>
        {series.length > 1 && (
          <ul className="legend">
            {series.map(({ key, label, color }) => (
              <li key={key}>
                <span className="legend__line" style={{ background: color }} />
                {label}
              </li>
            ))}
          </ul>
        )}
      </figcaption>
      <ResponsiveContainer width="100%" height={height}>
        <ComposedChart
          data={rows}
          syncId="metrics"
          margin={{ top: 6, right: 4, bottom: 0, left: 0 }}
        >
          <CartesianGrid vertical={false} stroke="var(--grid)" />
          <XAxis
            dataKey="at"
            type="number"
            domain={['dataMin', 'dataMax']}
            ticks={timeTicks(first, last)}
            tickFormatter={formatTick}
            tick={timeAxis ? { fill: 'var(--ink-3)', fontSize: 11.5 } : false}
            height={timeAxis ? 24 : 4}
            tickLine={false}
            axisLine={{ stroke: 'var(--axis)' }}
          />
          <YAxis
            width={56}
            tickCount={4}
            tickFormatter={format}
            tick={{ fill: 'var(--ink-3)', fontSize: 11.5 }}
            tickLine={false}
            axisLine={false}
          />
          {gaps.map((gap) => (
            <ReferenceArea
              key={gap.from}
              x1={gap.from}
              x2={gap.to}
              fill="var(--usual)"
              fillOpacity={0.45}
              ifOverflow="hidden"
            />
          ))}
          <Tooltip
            isAnimationActive={false}
            cursor={{ stroke: 'var(--ink-3)', strokeWidth: 1 }}
            content={({ active, payload }) => {
              const row = payload[0]?.payload as ChartRow | undefined;
              if (!active || !row) return null;
              return (
                <div className="chart-tip">
                  <p className="muted">{formatDateTime(row.at)}</p>
                  {series.map(({ key, label, color }) => {
                    const value = row[key];
                    return (
                      <p key={key}>
                        <span className="legend__line" style={{ background: color }} />
                        <strong>{value === null ? 'no data' : format(value)}</strong> {label}
                      </p>
                    );
                  })}
                </div>
              );
            }}
          />
          {series.map(({ key, color, area }) =>
            area ? (
              <Area
                key={key}
                dataKey={key}
                stroke={color}
                strokeWidth={2}
                fill={color}
                fillOpacity={0.1}
                isAnimationActive={false}
                dot={false}
                activeDot={{ r: 4, stroke: 'var(--surface)', strokeWidth: 2 }}
              />
            ) : (
              <Line
                key={key}
                dataKey={key}
                stroke={color}
                strokeWidth={2}
                isAnimationActive={false}
                dot={false}
                activeDot={{ r: 4, stroke: 'var(--surface)', strokeWidth: 2 }}
              />
            ),
          )}
        </ComposedChart>
      </ResponsiveContainer>
    </figure>
  );
}
