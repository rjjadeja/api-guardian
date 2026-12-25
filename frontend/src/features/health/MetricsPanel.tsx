import { useMemo, useState } from 'react';
import { useEndpoints, useMetrics, type MetricStep } from '../../api/queries';
import type { MetricSeries } from '../../api/types';
import { completeOnly, toRows, uncoveredGaps, type ChartRow } from '../../charts/series';
import { TimeSeries, type Series } from '../../charts/TimeSeries';
import { formatCompact, formatMs, formatNumber } from '../../lib/format';
import { formatDateTime } from '../../lib/time';
import { useQueryParams } from '../../lib/useQueryParams';
import { Button } from '../../ui/Button';
import { FilterSelect, Segmented } from '../../ui/Field';
import { EmptyState, QueryView } from '../../ui/States';

const RANGES = [
  { value: '1h', label: '1 hour', hours: 1, step: 60 },
  { value: '6h', label: '6 hours', hours: 6, step: 60 },
  { value: '24h', label: '24 hours', hours: 24, step: 300 },
  { value: '7d', label: '7 days', hours: 168, step: 3600 },
] as const satisfies { value: string; label: string; hours: number; step: MetricStep }[];

const TRAFFIC: Series[] = [
  { key: 'requests', label: 'requests', color: 'var(--series-traffic)', area: true },
];
const ERRORS: Series[] = [
  { key: 'errors5xx', label: '5xx', color: 'var(--series-5xx)' },
  { key: 'errors4xx', label: '4xx', color: 'var(--series-4xx)' },
];
const LATENCY: Series[] = [
  { key: 'p99', label: 'p99', color: 'var(--series-p99)' },
  { key: 'p95', label: 'p95', color: 'var(--series-p95)' },
  { key: 'p50', label: 'p50', color: 'var(--series-p50)' },
];

const formatRate = (value: number) => (value < 10 ? formatNumber(value) : formatCompact(value));

export function MetricsPanel({ serviceId }: { serviceId: string }) {
  const params = useQueryParams();
  const [asTable, setAsTable] = useState(false);
  const selected =
    params.oneOf(
      'range',
      RANGES.map((range) => range.value),
    ) ?? '1h';
  const range = RANGES.find((candidate) => candidate.value === selected) ?? RANGES[0];
  const endpoint = params.positive('endpoint') ?? null;
  const metrics = useMetrics(serviceId, { hours: range.hours, step: range.step, endpoint });
  const endpoints = useEndpoints(serviceId, { page: 1, sort: '-requests_24h' }, 100);

  return (
    <section className="panel" aria-label="Traffic, errors and latency">
      <div className="panel__head">
        <div className="filters">
          <Segmented
            label="Time range"
            value={selected}
            options={RANGES.map(({ value, label }) => ({ value, label }))}
            onChange={(value) => {
              params.update({ range: value === '1h' ? null : value });
            }}
          />
          <FilterSelect
            label="Endpoint"
            value={endpoint ?? ''}
            onChange={(event) => {
              params.update({ endpoint: event.target.value || null });
            }}
          >
            <option value="">All endpoints</option>
            {endpoints.data?.items.map((item) => (
              <option key={item.id} value={item.id}>
                {item.method} {item.route}
              </option>
            ))}
          </FilterSelect>
        </div>
        <Button
          variant="quiet"
          small
          aria-pressed={asTable}
          onClick={() => {
            setAsTable(!asTable);
          }}
        >
          {asTable ? 'Show charts' : 'Show as table'}
        </Button>
      </div>
      <div className={metrics.isPlaceholderData ? 'panel__body stale' : 'panel__body'}>
        <QueryView query={metrics}>
          {(series) => <MetricsContent series={series} asTable={asTable} />}
        </QueryView>
      </div>
    </section>
  );
}

function MetricsContent({ series, asTable }: { series: MetricSeries; asTable: boolean }) {
  const { rows, gaps } = useMemo(() => {
    const points = completeOnly(series.points, series.step);
    return { rows: toRows(points, series.step), gaps: uncoveredGaps(points, series.step) };
  }, [series]);

  if (rows.every((row) => !row.requests)) {
    return (
      <EmptyState title="No requests in this period">
        Choose a longer period, or check on the setup screen whether the SDK is sending.
      </EmptyState>
    );
  }
  if (asTable) return <MetricsTable rows={rows} />;
  const shared = { rows, gaps };
  return (
    <div className="chart-group">
      <TimeSeries
        {...shared}
        title="Requests per minute"
        series={TRAFFIC}
        format={formatRate}
        height={132}
      />
      <TimeSeries
        {...shared}
        title="Errors per minute"
        series={ERRORS}
        format={formatRate}
        height={112}
      />
      <TimeSeries
        {...shared}
        title="Latency"
        series={LATENCY}
        format={formatMs}
        height={152}
        timeAxis
      />
      {gaps.length > 0 && (
        <p className="muted small">
          Shaded: API Guardian was not running, so nothing is known about this time.
        </p>
      )}
    </div>
  );
}

function MetricsTable({ rows }: { rows: ChartRow[] }) {
  return (
    // The table scrolls, so it has to be reachable by keyboard.
    // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
    <div className="table-wrap metrics-table" tabIndex={0} role="region" aria-label="Figures">
      <table className="table">
        <thead>
          <tr>
            <th>Time</th>
            <th className="right">Requests per min</th>
            <th className="right">4xx per min</th>
            <th className="right">5xx per min</th>
            <th className="right">p50</th>
            <th className="right">p95</th>
            <th className="right">p99</th>
          </tr>
        </thead>
        <tbody>
          {rows.toReversed().map((row) => (
            <tr key={row.at}>
              <td className="nowrap num">{formatDateTime(row.at)}</td>
              <td className="right">{formatNumber(row.requests)}</td>
              <td className="right">{formatNumber(row.errors4xx)}</td>
              <td className="right">{formatNumber(row.errors5xx)}</td>
              <td className="right">{formatMs(row.p50)}</td>
              <td className="right">{formatMs(row.p95)}</td>
              <td className="right">{formatMs(row.p99)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
