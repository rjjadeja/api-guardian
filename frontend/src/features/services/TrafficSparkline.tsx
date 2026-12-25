import { useMetrics } from '../../api/queries';
import type { Service } from '../../api/types';
import { completeOnly, toRows } from '../../charts/series';
import { sparklinePath } from '../../charts/sparkline';

const WIDTH = 130;
const HEIGHT = 30;

/** Requests of the last hour. The scale starts at zero and is separate for every service. */
export function TrafficSparkline({ service }: { service: Service }) {
  const metrics = useMetrics(service.id, { hours: 1, step: 60, endpoint: null });
  if (!metrics.data) return <span className="sparkline" />;
  const rows = toRows(completeOnly(metrics.data.points, metrics.data.step), metrics.data.step);
  const path = sparklinePath(
    rows.map((row) => row.requests),
    WIDTH,
    HEIGHT,
  );
  return (
    <svg
      className="sparkline"
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      role="img"
      aria-label={`Requests to ${service.name} in the last hour`}
    >
      <path d={path} />
    </svg>
  );
}
