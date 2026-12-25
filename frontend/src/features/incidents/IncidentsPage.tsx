import { FileText, ShieldCheck } from 'lucide-react';
import { Link } from 'react-router';
import { useIncidents, useServices, type IncidentFilters } from '../../api/queries';
import type { Incident } from '../../api/types';
import { useServiceStream } from '../../api/useServiceStream';
import { INCIDENT_STATES, incidentStateLabel, SEVERITIES, severityLabel } from '../../lib/labels';
import { between, formatDuration } from '../../lib/time';
import { useQueryParams } from '../../lib/useQueryParams';
import { FilterSelect } from '../../ui/Field';
import { EndpointName, IncidentStateTag, Moment, SeverityMark } from '../../ui/Marks';
import { Pagination } from '../../ui/Pagination';
import { EmptyState, QueryView } from '../../ui/States';
import { PageHeader } from '../layout/PageHeader';
import { LiveIndicator } from '../services/ServiceLayout';

export function IncidentsPage() {
  const params = useQueryParams();
  const services = useServices(1, 100).data?.items ?? [];
  const serviceId = params.text('service') || undefined;
  const streamed = serviceId ?? (services.length === 1 ? services[0]?.id : undefined);
  useServiceStream(streamed);
  const filters: IncidentFilters = {
    page: params.positive('page') ?? 1,
    serviceId,
    severity: params.oneOf('severity', SEVERITIES),
    state: params.oneOf('state', INCIDENT_STATES),
  };
  const incidents = useIncidents(filters);
  const filtered = Boolean(serviceId ?? filters.severity ?? filters.state);

  return (
    <div className="page">
      <PageHeader
        title="Incidents"
        description="Detections of one service that happened together, in order"
        actions={<LiveIndicator serviceId={streamed} />}
      />
      <div className="filters">
        <FilterSelect
          label="Service"
          value={serviceId ?? ''}
          onChange={(event) => {
            params.update({ service: event.target.value });
          }}
        >
          <option value="">All services</option>
          {services.map((service) => (
            <option key={service.id} value={service.id}>
              {service.name}
            </option>
          ))}
        </FilterSelect>
        <FilterSelect
          label="State"
          value={filters.state ?? ''}
          onChange={(event) => {
            params.update({ state: event.target.value });
          }}
        >
          <option value="">Any state</option>
          {INCIDENT_STATES.map((state) => (
            <option key={state} value={state}>
              {incidentStateLabel[state]}
            </option>
          ))}
        </FilterSelect>
        <FilterSelect
          label="Severity"
          value={filters.severity ?? ''}
          onChange={(event) => {
            params.update({ severity: event.target.value });
          }}
        >
          <option value="">Any severity</option>
          {SEVERITIES.map((severity) => (
            <option key={severity} value={severity}>
              {severityLabel[severity]}
            </option>
          ))}
        </FilterSelect>
      </div>
      <section className="panel" aria-label="Incidents">
        <QueryView query={incidents}>
          {(page) =>
            page.items.length === 0 ? (
              <EmptyState
                icon={ShieldCheck}
                title={filtered ? 'No incident matches' : 'No incidents'}
              >
                {filtered
                  ? 'Change the filters to see others.'
                  : 'When a detection of medium severity or higher occurs, it opens an incident here.'}
              </EmptyState>
            ) : (
              <>
                <div className={`table-wrap ${incidents.isPlaceholderData ? 'stale' : ''}`}>
                  <table className="table table--rows">
                    <thead>
                      <tr>
                        <th>Severity</th>
                        <th>Incident</th>
                        <th>First to degrade</th>
                        <th className="right">Detections</th>
                        <th>State</th>
                        <th>Started</th>
                        <th className="right">Duration</th>
                      </tr>
                    </thead>
                    <tbody>
                      {page.items.map((incident) => (
                        <IncidentRow key={incident.id} incident={incident} />
                      ))}
                    </tbody>
                  </table>
                </div>
                <Pagination
                  info={page}
                  onPage={(next) => {
                    params.update({ page: String(next) }, { keepPage: true });
                  }}
                />
              </>
            )
          }
        </QueryView>
      </section>
    </div>
  );
}

function IncidentRow({ incident }: { incident: Incident }) {
  const first = incident.first_degraded_endpoint;
  return (
    <tr>
      <td>
        <SeverityMark severity={incident.severity} />
      </td>
      <td>
        <Link to={`/incidents/${incident.id}`} className="strong-link">
          {incident.title}
        </Link>
        <p className="muted small row">
          #{incident.number} on {incident.service_name}
          {incident.has_report && (
            <span className="tag">
              <FileText size={11} aria-hidden /> Report
            </span>
          )}
        </p>
      </td>
      <td>
        {first ? (
          <EndpointName method={first.method} route={first.route} />
        ) : (
          <span className="muted">None</span>
        )}
      </td>
      <td className="right">{incident.detection_count}</td>
      <td>
        <IncidentStateTag state={incident.state} />
      </td>
      <td>
        <Moment at={incident.started_at} />
      </td>
      <td className="right nowrap">
        {formatDuration(
          between(incident.started_at, incident.closed_at ?? incident.last_activity_at),
        )}
      </td>
    </tr>
  );
}
