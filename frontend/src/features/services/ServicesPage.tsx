import { Plus, ServerOff } from 'lucide-react';
import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router';
import { ApiError } from '../../api/problem';
import { useCreateService, useServices } from '../../api/queries';
import type { Environment, Service } from '../../api/types';
import { formatMs, formatNumber, formatRatio, NONE } from '../../lib/format';
import { environmentLabel, ENVIRONMENTS } from '../../lib/labels';
import { formatAgo } from '../../lib/time';
import { useQueryParams } from '../../lib/useQueryParams';
import { Button } from '../../ui/Button';
import { Dialog } from '../../ui/Dialog';
import { SelectField, TextField } from '../../ui/Field';
import { Pagination } from '../../ui/Pagination';
import { EmptyState, ErrorNotice, QueryView } from '../../ui/States';
import { useCan } from '../auth/useSession';
import { ActiveIncidentPreview } from '../incidents/ActiveIncidentPreview';
import { PageHeader } from '../layout/PageHeader';
import { HealthTag } from './HealthScore';
import { TrafficSparkline } from './TrafficSparkline';

export function ServicesPage() {
  const params = useQueryParams();
  const services = useServices(params.positive('page') ?? 1);
  const mayCreate = useCan('administer');
  const [creating, setCreating] = useState(false);
  const create = mayCreate && (
    <Button
      variant="primary"
      onClick={() => {
        setCreating(true);
      }}
    >
      <Plus size={15} aria-hidden />
      Add service
    </Button>
  );

  return (
    <div className="page">
      <PageHeader
        title="Services"
        description="Health of the last five complete minutes"
        actions={create}
      />
      <ActiveIncidentPreview />
      <section className="panel" aria-label="Services">
        <QueryView query={services}>
          {(page) =>
            page.items.length === 0 ? (
              <EmptyState icon={ServerOff} title="No services yet" action={create}>
                A service is one API that you want to watch.{' '}
                {mayCreate
                  ? 'Add it here, then connect it with a few lines of code.'
                  : 'An administrator of this workspace can add one.'}
              </EmptyState>
            ) : (
              <>
                <div className="table-wrap">
                  <table className="table table--rows">
                    <thead>
                      <tr>
                        <th>Service</th>
                        <th>Health</th>
                        <th className="right">Score</th>
                        <th className="right">Requests per min</th>
                        <th>Last hour</th>
                        <th className="right">Server errors</th>
                        <th className="right">p95 latency</th>
                        <th>Needs attention</th>
                        <th>Last event</th>
                      </tr>
                    </thead>
                    <tbody>
                      {page.items.map((service) => (
                        <ServiceRow key={service.id} service={service} />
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
      {creating && (
        <CreateServiceDialog
          onClose={() => {
            setCreating(false);
          }}
        />
      )}
    </div>
  );
}

function ServiceRow({ service }: { service: Service }) {
  const { health } = service;
  const waiting = health.state === 'WAITING_FOR_DATA';
  return (
    <tr>
      <td>
        <Link to={`/services/${service.id}`} className="strong-link">
          {service.name}
        </Link>
        <p className="muted small">{environmentLabel[service.environment]}</p>
      </td>
      <td>
        <span className="row">
          <HealthTag summary={health} />
          {!waiting && !service.learning.complete && <span className="tag">Learning</span>}
        </span>
      </td>
      <td className="right score-cell">{health.score ?? NONE}</td>
      <td className="right">{waiting ? NONE : formatNumber(health.requests_per_minute)}</td>
      <td>{waiting ? NONE : <TrafficSparkline service={service} />}</td>
      <td className="right">{formatRatio(health.error_ratio)}</td>
      <td className="right">{formatMs(health.p95_ms)}</td>
      <td>
        {waiting ? (
          <Link to={`/services/${service.id}/setup`}>Connect it</Link>
        ) : service.active_incident_id ? (
          <Link to={`/incidents/${service.active_incident_id}`}>Active incident</Link>
        ) : service.open_detections > 0 ? (
          <Link to={`/detections?service=${service.id}&status=OPEN`}>
            {service.open_detections} open
          </Link>
        ) : (
          <span className="muted">Nothing open</span>
        )}
      </td>
      <td className="muted nowrap">
        {service.last_event_at ? formatAgo(service.last_event_at) : 'Never'}
      </td>
    </tr>
  );
}

function CreateServiceDialog({ onClose }: { onClose: () => void }) {
  const create = useCreateService();
  const navigate = useNavigate();
  const fields = create.error instanceof ApiError ? create.error.fields : {};
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    create.mutate(
      {
        name: String(form.get('name')).trim(),
        environment: form.get('environment') as Environment,
      },
      { onSuccess: (service) => void navigate(`/services/${service.id}/setup`) },
    );
  };
  return (
    <Dialog title="Add a service" onClose={onClose}>
      <form className="form" onSubmit={submit}>
        {create.error && Object.keys(fields).length === 0 && <ErrorNotice error={create.error} />}
        <TextField
          label="Name"
          name="name"
          required
          maxLength={100}
          error={fields.name}
          hint="For example the name of the API or its repository"
        />
        <SelectField label="Environment" name="environment" defaultValue="production">
          {ENVIRONMENTS.map((value) => (
            <option key={value} value={value}>
              {environmentLabel[value]}
            </option>
          ))}
        </SelectField>
        <div className="dialog__foot">
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" variant="primary" busy={create.isPending}>
            Add service
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
