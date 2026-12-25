import type { HealthSummary } from '../../api/types';

const LABELS = { HEALTHY: 'Healthy', DEGRADED: 'Degraded', UNHEALTHY: 'Unhealthy' } as const;
const TONES = { HEALTHY: 'good', DEGRADED: 'medium', UNHEALTHY: 'critical' } as const;

export function healthText(summary: HealthSummary): string {
  if (summary.state === 'WAITING_FOR_DATA') return 'Waiting for data';
  if (summary.state === 'NO_RECENT_DATA') return 'No recent data';
  return summary.label ? LABELS[summary.label] : 'Unknown';
}

export function HealthTag({ summary }: { summary: HealthSummary }) {
  const tone = summary.state === 'OK' && summary.label ? `tag--${TONES[summary.label]}` : '';
  return (
    <span className={`tag ${tone}`}>
      {summary.state === 'OK' && summary.label && (
        <span className="dot" style={{ background: `var(--${TONES[summary.label]})` }} />
      )}
      {healthText(summary)}
    </span>
  );
}
