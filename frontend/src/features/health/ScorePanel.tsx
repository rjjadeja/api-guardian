import type { ServiceHealth } from '../../api/types';
import { formatMs, formatNumber, formatRatio, NONE } from '../../lib/format';
import { healthText } from '../services/HealthScore';

const PENALTIES = [
  { key: 'errors', label: 'Server errors', color: 'var(--series-5xx)' },
  { key: 'latency', label: 'Latency', color: 'var(--series-p95)' },
  { key: 'incident', label: 'Active incident', color: 'var(--series-4xx)' },
] as const;

/** The score with the points it lost, so that nobody has to guess what it means. */
export function ScorePanel({ health }: { health: ServiceHealth }) {
  const { summary, penalties, latency } = health;
  const lost = PENALTIES.filter(({ key }) => penalties[key] >= 0.5);
  return (
    <section className="panel score" aria-label="Health score">
      <div className="score__main">
        <p className="muted small">Health score</p>
        <p className="score__value">
          {summary.score ?? NONE}
          <span>{healthText(summary)}</span>
        </p>
        {summary.score !== null && (
          <>
            <div className="score__bar" aria-hidden>
              <span style={{ flexGrow: summary.score, background: 'var(--good)' }} />
              {lost.map(({ key, color }) => (
                <span key={key} style={{ flexGrow: penalties[key], background: color }} />
              ))}
            </div>
            <ul className="score__lost">
              {lost.length === 0 && <li>No points lost</li>}
              {lost.map(({ key, label, color }) => (
                <li key={key}>
                  <span className="dot" style={{ background: color }} />
                  {label} <strong className="num">−{Math.round(penalties[key])}</strong>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
      <dl className="score__facts">
        <Fact label="Requests per minute" value={formatNumber(summary.requests_per_minute)} />
        <Fact label="Server errors" value={formatRatio(summary.error_ratio)} />
        <Fact label="p50 latency" value={formatMs(latency.p50_ms)} />
        <Fact label="p95 latency" value={formatMs(latency.p95_ms)} />
        <Fact label="p99 latency" value={formatMs(latency.p99_ms)} />
      </dl>
    </section>
  );
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}
