import { useState } from 'react';
import { Link, useParams } from 'react-router';
import { useIncident } from '../../api/queries';
import type { IncidentDetail } from '../../api/types';
import { useServiceStream } from '../../api/useServiceStream';
import { formatExpected, formatValue, plural } from '../../lib/format';
import { detectorText } from '../../lib/labels';
import { between, formatDuration } from '../../lib/time';
import { useQueryParams } from '../../lib/useQueryParams';
import {
  EndpointName,
  IncidentStateTag,
  Moment,
  SeverityMark,
  StatusTag,
  SubjectLabel,
} from '../../ui/Marks';
import { Panel } from '../../ui/Panel';
import { QueryView, Skeleton } from '../../ui/States';
import { DetectionDrawer } from '../detections/DetectionDrawer';
import { LiveIndicator } from '../services/ServiceLayout';
import { CascadeChart } from './CascadeChart';
import { ReportPanel } from './ReportPanel';
import { Timeline } from './Timeline';

export function IncidentPage() {
  const { incidentId = '' } = useParams();
  const incident = useIncident(incidentId);
  // A finished incident never becomes active again, so there is nothing to follow.
  useServiceStream(incident.data?.state === 'ACTIVE' ? incident.data.service_id : undefined);
  return (
    <div className="page">
      <QueryView
        query={incident}
        loading={
          <div className="stack" role="status" aria-label="Loading">
            <Skeleton height={60} />
            <Skeleton height={260} />
            <Skeleton height={300} />
          </div>
        }
      >
        {(data) => <IncidentView incident={data} />}
      </QueryView>
      <DetectionDrawer />
    </div>
  );
}

function IncidentView({ incident }: { incident: IncidentDetail }) {
  const params = useQueryParams();
  const [highlighted, setHighlighted] = useState<string | null>(null);
  const open = (id: string) => {
    params.update({ detection: id }, { keepPage: true });
  };
  const shared = { highlighted, onHighlight: setHighlighted, onOpen: open };

  return (
    <>
      <IncidentHeader incident={incident} />
      <Panel
        title="How it spread"
        aside={
          <ul className="legend">
            <li>
              <span className="legend__detected" />
              Moment of detection
            </li>
          </ul>
        }
      >
        <CascadeChart incident={incident} {...shared} />
      </Panel>
      <div className="incident-grid">
        <Panel title="Timeline">
          <Timeline entries={incident.timeline} {...shared} />
        </Panel>
        <ReportPanel incident={incident} />
      </div>
      <IncidentDetections incident={incident} onOpen={open} />
    </>
  );
}

function IncidentHeader({ incident }: { incident: IncidentDetail }) {
  const first = incident.first_degraded_endpoint;
  const end = incident.closed_at ?? incident.last_activity_at;
  return (
    <div className="incident-head">
      <nav aria-label="Breadcrumb" className="small">
        <Link to="/incidents">Incidents</Link>
      </nav>
      <div className="row spread">
        <h1>
          <span className="muted">#{incident.number}</span> {incident.title}
        </h1>
        <LiveIndicator serviceId={incident.service_id} />
      </div>
      <dl className="incident-facts">
        <div>
          <dt>Severity</dt>
          <dd>
            <SeverityMark severity={incident.severity} />
          </dd>
        </div>
        <div>
          <dt>State</dt>
          <dd>
            <IncidentStateTag state={incident.state} />
          </dd>
        </div>
        {first && (
          <div>
            <dt>First to degrade</dt>
            <dd>
              <EndpointName method={first.method} route={first.route} />
            </dd>
          </div>
        )}
        <div>
          <dt>Started</dt>
          <dd>
            <Moment at={incident.started_at} />
          </dd>
        </div>
        <div>
          <dt>{incident.state === 'ACTIVE' ? 'Active for' : 'Duration'}</dt>
          <dd>{formatDuration(between(incident.started_at, end))}</dd>
        </div>
        <div>
          <dt>Service</dt>
          <dd>
            <Link to={`/services/${incident.service_id}`}>{incident.service_name}</Link>
          </dd>
        </div>
      </dl>
    </div>
  );
}

interface DetectionsProps {
  incident: IncidentDetail;
  onOpen: (id: string) => void;
}

function IncidentDetections({ incident, onOpen }: DetectionsProps) {
  const { detections, detection_count: total } = incident;
  return (
    <Panel
      title={plural(total, 'detection')}
      aside={
        <Link className="small" to={`/detections?incident=${incident.id}`}>
          Open in the list
        </Link>
      }
      flush
    >
      <div className="table-wrap">
        <table className="table table--rows">
          <thead>
            <tr>
              <th>Severity</th>
              <th>Detection</th>
              <th>Subject</th>
              <th className="right">Observed</th>
              <th className="right">Usual</th>
              <th>Status</th>
              <th>Started</th>
            </tr>
          </thead>
          <tbody>
            {detections.map((detection) => (
              <tr key={detection.id}>
                <td>
                  <SeverityMark severity={detection.severity} />
                </td>
                <td>
                  <button
                    type="button"
                    className="link-button strong-link"
                    onClick={() => {
                      onOpen(detection.id);
                    }}
                  >
                    {detectorText[detection.type].label}
                    {detection.variant && ` (${detection.variant})`}
                  </button>
                </td>
                <td>
                  <SubjectLabel label={detection.subject.label} />
                </td>
                <td className="right nowrap">
                  {formatValue(detection.observed_value, detection.unit)}
                </td>
                <td className="right muted nowrap">
                  {formatExpected(
                    detection.expected_low,
                    detection.expected_high,
                    detection.unit,
                  ) ?? 'no baseline'}
                </td>
                <td>
                  <StatusTag status={detection.status} />
                </td>
                <td>
                  <Moment at={detection.onset_at} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
