import { useDetections, useServices, type DetectionFilters } from '../../api/queries';
import type { Detection } from '../../api/types';
import { useServiceStream } from '../../api/useServiceStream';
import { formatExpected, formatValue } from '../../lib/format';
import {
  DETECTORS,
  detectorText,
  SEVERITIES,
  severityLabel,
  STATUSES,
  statusLabel,
} from '../../lib/labels';
import { useQueryParams } from '../../lib/useQueryParams';
import { Button } from '../../ui/Button';
import { FilterSelect } from '../../ui/Field';
import { Moment, SeverityMark, StatusTag, SubjectLabel } from '../../ui/Marks';
import { Pagination } from '../../ui/Pagination';
import { EmptyState, QueryView } from '../../ui/States';
import { PageHeader } from '../layout/PageHeader';
import { LiveIndicator } from '../services/ServiceLayout';
import { DetectionDrawer } from './DetectionDrawer';

const PERIODS = { '1': 'Last hour', '24': 'Last 24 hours', '168': 'Last 7 days' };

export function DetectionsPage() {
  const params = useQueryParams();
  const services = useServices(1, 100).data?.items ?? [];
  const serviceId = params.text('service') || undefined;
  // One stream per service is allowed. Without a filter the list still updates by polling.
  const streamed = serviceId ?? (services.length === 1 ? services[0]?.id : undefined);
  useServiceStream(streamed);

  const filters: DetectionFilters = {
    page: params.positive('page') ?? 1,
    serviceId,
    type: params.oneOf('type', DETECTORS),
    severity: params.oneOf('severity', SEVERITIES),
    status: params.oneOf('status', STATUSES),
    endpointId: params.positive('endpoint'),
    incidentId: params.text('incident') || undefined,
    hours: params.positive('hours'),
  };
  const names = ['service', 'type', 'severity', 'status', 'endpoint', 'incident', 'hours'];
  const filtered = names.some((name) => params.text(name) !== '');
  const detections = useDetections(filters);
  const clear = () => {
    params.update(Object.fromEntries(names.map((name) => [name, null])));
  };

  return (
    <div className="page">
      <PageHeader
        title="Detections"
        description="Patterns that differ from what is usual, flagged for review"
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
          label="Type"
          value={filters.type ?? ''}
          onChange={(event) => {
            params.update({ type: event.target.value });
          }}
        >
          <option value="">Any type</option>
          {DETECTORS.map((type) => (
            <option key={type} value={type}>
              {detectorText[type].label}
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
        <FilterSelect
          label="Status"
          value={filters.status ?? ''}
          onChange={(event) => {
            params.update({ status: event.target.value });
          }}
        >
          <option value="">Any status</option>
          {STATUSES.map((status) => (
            <option key={status} value={status}>
              {statusLabel[status]}
            </option>
          ))}
        </FilterSelect>
        <FilterSelect
          label="Period"
          value={params.text('hours')}
          onChange={(event) => {
            params.update({ hours: event.target.value });
          }}
        >
          <option value="">Any time</option>
          {Object.entries(PERIODS).map(([hours, label]) => (
            <option key={hours} value={hours}>
              {label}
            </option>
          ))}
        </FilterSelect>
        {filters.incidentId && <span className="tag">One incident</span>}
        {filters.endpointId && <span className="tag">One endpoint</span>}
        {filtered && (
          <Button variant="quiet" small onClick={clear}>
            Clear filters
          </Button>
        )}
      </div>
      <section className="panel" aria-label="Detections">
        <QueryView query={detections}>
          {(page) =>
            page.items.length === 0 ? (
              filtered ? (
                <EmptyState title="No detection matches">Change or clear the filters.</EmptyState>
              ) : (
                <EmptyState title="Nothing flagged for review">
                  Detections appear here as soon as a service behaves differently from its usual
                  pattern. A new service learns for about a day first.
                </EmptyState>
              )
            ) : (
              <>
                <div className={`table-wrap ${detections.isPlaceholderData ? 'stale' : ''}`}>
                  <table className="table table--rows">
                    <thead>
                      <tr>
                        <th>Severity</th>
                        <th>Detection</th>
                        <th>Subject</th>
                        <th className="right">Observed</th>
                        <th className="right">Usual</th>
                        <th>Status</th>
                        <th>Detected</th>
                      </tr>
                    </thead>
                    <tbody>
                      {page.items.map((detection) => (
                        <DetectionRow
                          key={detection.id}
                          detection={detection}
                          onOpen={() => {
                            params.update({ detection: detection.id }, { keepPage: true });
                          }}
                        />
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
      <DetectionDrawer />
    </div>
  );
}

function DetectionRow({ detection, onOpen }: { detection: Detection; onOpen: () => void }) {
  return (
    <tr>
      <td>
        <SeverityMark severity={detection.severity} />
      </td>
      <td>
        <button type="button" className="link-button strong-link" onClick={onOpen}>
          {detectorText[detection.type].label}
          {detection.variant && ` (${detection.variant})`}
        </button>
        <p className="muted small">{detection.service_name}</p>
      </td>
      <td>
        <SubjectLabel label={detection.subject.label} />
      </td>
      <td className="right nowrap">{formatValue(detection.observed_value, detection.unit)}</td>
      <td className="right muted nowrap">
        {formatExpected(detection.expected_low, detection.expected_high, detection.unit) ??
          'no baseline'}
      </td>
      <td>
        <StatusTag status={detection.status} />
      </td>
      <td>
        <Moment at={detection.detected_at} />
        <p className="muted small">{detection.ended_at ? 'Ended' : 'Continuing'}</p>
      </td>
    </tr>
  );
}
