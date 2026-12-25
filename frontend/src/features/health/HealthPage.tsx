import { Radio, Siren } from 'lucide-react';
import { Link } from 'react-router';
import { useDetections, useHealth, useIncident } from '../../api/queries';
import type { ServiceHealth } from '../../api/types';
import { formatMs, formatNumber, formatRatio } from '../../lib/format';
import { between, formatDuration, formatTime } from '../../lib/time';
import { EndpointName, SeverityMark } from '../../ui/Marks';
import { Panel } from '../../ui/Panel';
import { EmptyState, QueryView, Skeleton } from '../../ui/States';
import { DetectionDrawer } from '../detections/DetectionDrawer';
import { DetectionItem } from '../detections/DetectionItem';
import { useCurrentService } from '../services/ServiceLayout';
import { LearningNotice } from './LearningNotice';
import { MetricsPanel } from './MetricsPanel';
import { ScorePanel } from './ScorePanel';

export function HealthPage() {
  const service = useCurrentService();
  const health = useHealth(service.id);

  if (service.health.state === 'WAITING_FOR_DATA') {
    return (
      <section className="panel">
        <EmptyState
          icon={Radio}
          title="Waiting for data"
          action={
            <Link className="button button--primary" to={`/services/${service.id}/setup`}>
              Connect this service
            </Link>
          }
        >
          No request has arrived yet. Add the SDK to your application, and this page fills up within
          seconds of the first request.
        </EmptyState>
      </section>
    );
  }

  return (
    <div className="stack">
      <LearningNotice learning={service.learning} />
      <QueryView query={health} loading={<Skeleton height={112} />}>
        {(data) => <ScorePanel health={data} />}
      </QueryView>
      <div className="health-grid">
        <MetricsPanel serviceId={service.id} />
        <div className="stack">
          {service.active_incident_id && <ActiveIncident id={service.active_incident_id} />}
          <RecentDetections serviceId={service.id} />
        </div>
      </div>
      {health.data && <BusiestEndpoints health={health.data} />}
      <DetectionDrawer />
    </div>
  );
}

function ActiveIncident({ id }: { id: string }) {
  const incident = useIncident(id).data;
  if (!incident) return <Skeleton height={150} />;
  const first = incident.first_degraded_endpoint;
  return (
    <section className="panel callout" aria-label="Active incident">
      <div className="row spread">
        <span className="row">
          <Siren size={15} aria-hidden />
          <strong>Active incident</strong>
        </span>
        <SeverityMark severity={incident.severity} />
      </div>
      <p>{incident.title}</p>
      {first && (
        <p className="small">
          <span className="muted">First to degrade</span>
          <br />
          <EndpointName method={first.method} route={first.route} />
        </p>
      )}
      <div className="row spread small">
        <span className="muted">
          For {formatDuration(between(incident.started_at, incident.last_activity_at))}
        </span>
        <Link to={`/incidents/${incident.id}`}>Open the timeline</Link>
      </div>
    </section>
  );
}

function RecentDetections({ serviceId }: { serviceId: string }) {
  const detections = useDetections({ page: 1, serviceId, pageSize: 6 });
  return (
    <Panel
      title="Recently flagged for review"
      aside={
        <Link className="small" to={`/detections?service=${serviceId}`}>
          All
        </Link>
      }
      flush
    >
      <QueryView query={detections}>
        {(page) =>
          page.items.length === 0 ? (
            <EmptyState title="Nothing flagged">
              Unusual patterns in this service appear here.
            </EmptyState>
          ) : (
            <ul className="detection-list">
              {page.items.map((detection) => (
                <DetectionItem key={detection.id} detection={detection} />
              ))}
            </ul>
          )
        }
      </QueryView>
    </Panel>
  );
}

function BusiestEndpoints({ health }: { health: ServiceHealth }) {
  if (health.endpoints.length === 0) return null;
  return (
    <Panel
      title="Busiest endpoints"
      aside={
        <span className="muted small num">
          {formatTime(health.window_start)} to {formatTime(health.window_end)}
        </span>
      }
      flush
    >
      <div className="table-wrap">
        <table className="table table--rows">
          <thead>
            <tr>
              <th>Endpoint</th>
              <th className="right">Requests per min</th>
              <th className="right">Server errors</th>
              <th className="right">p50</th>
              <th className="right">p95</th>
              <th className="right">p99</th>
            </tr>
          </thead>
          <tbody>
            {health.endpoints.map((item) => (
              <tr key={item.endpoint_id}>
                <td>
                  <Link to={`?endpoint=${item.endpoint_id}`} className="plain-link">
                    <EndpointName method={item.method} route={item.route} />
                  </Link>
                </td>
                <td className="right">{formatNumber(item.requests_per_minute)}</td>
                <td className={(item.error_ratio ?? 0) >= 0.05 ? 'right bad' : 'right'}>
                  {formatRatio(item.error_ratio)}
                </td>
                <td className="right">{formatMs(item.latency.p50_ms)}</td>
                <td className="right">{formatMs(item.latency.p95_ms)}</td>
                <td className="right">{formatMs(item.latency.p99_ms)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
