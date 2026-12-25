import { useState } from 'react';
import { Link, useNavigate } from 'react-router';
import { useIncident, useIncidents } from '../../api/queries';
import { between, formatDuration } from '../../lib/time';
import { SeverityMark } from '../../ui/Marks';
import { CascadeChart } from './CascadeChart';

/** The newest active incident of the workspace. Shows nothing when all is quiet. */
export function ActiveIncidentPreview() {
  const newest = useIncidents({ page: 1, state: 'ACTIVE' }).data?.items[0];
  return newest ? <Preview id={newest.id} /> : null;
}

function Preview({ id }: { id: string }) {
  const incident = useIncident(id).data;
  const navigate = useNavigate();
  const [highlighted, setHighlighted] = useState<string | null>(null);
  if (incident?.state !== 'ACTIVE') return null;
  const path = `/incidents/${id}`;
  return (
    <section className="panel spread-preview" aria-label="Active incident">
      <div className="panel__head spread-preview__head">
        <div>
          <h2>
            <Link to={path} className="strong-link">
              {incident.title}
            </Link>
          </h2>
          <p className="muted small">
            Active for {formatDuration(between(incident.started_at, incident.last_activity_at))} on{' '}
            {incident.service_name}
          </p>
        </div>
        <div className="row">
          <SeverityMark severity={incident.severity} />
          <Link to={path} className="button">
            Open the incident
          </Link>
        </div>
      </div>
      <div className="panel__body">
        <CascadeChart
          incident={incident}
          highlighted={highlighted}
          onHighlight={setHighlighted}
          onOpen={(detectionId) => void navigate(`${path}?detection=${detectionId}`)}
        />
      </div>
    </section>
  );
}
