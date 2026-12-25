import { useState } from 'react';
import { useNavigate } from 'react-router';
import { ApiError } from '../../api/problem';
import {
  useDeleteService,
  useDetectors,
  useUpdateDetector,
  useUpdateService,
} from '../../api/queries';
import type { Detector, Environment, Service } from '../../api/types';
import { formatNumber, plural } from '../../lib/format';
import { detectorStateLabel, detectorText, environmentLabel, ENVIRONMENTS } from '../../lib/labels';
import { Button } from '../../ui/Button';
import { Dialog } from '../../ui/Dialog';
import { SelectField, TextField } from '../../ui/Field';
import { Panel } from '../../ui/Panel';
import { ErrorNotice, QueryView } from '../../ui/States';
import { useCan } from '../auth/useSession';
import { useCurrentService } from '../services/ServiceLayout';

export function DetectorsPage() {
  const service = useCurrentService();
  const detectors = useDetectors(service.id);
  const mayEdit = useCan('triage');
  const mayAdminister = useCan('administer');
  const [editing, setEditing] = useState<Detector | null>(null);

  return (
    <div className="stack">
      <Panel
        title="Detectors"
        aside={
          <span className="muted small">
            A higher threshold means fewer detections for this service
          </span>
        }
        flush
      >
        <QueryView query={detectors}>
          {({ items }) => (
            <div className="table-wrap">
              <table className="table table--rows">
                <thead>
                  <tr>
                    <th>Detector</th>
                    <th>State</th>
                    <th>Threshold</th>
                    <th className="right">In effect</th>
                    <th>Source</th>
                    <th>
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((detector) => (
                    <DetectorRow
                      key={detector.type}
                      detector={detector}
                      onEdit={
                        mayEdit
                          ? () => {
                              setEditing(detector);
                            }
                          : undefined
                      }
                    />
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </QueryView>
      </Panel>
      {mayAdminister && <ServiceSettings key={service.id} service={service} />}
      {editing && (
        <ThresholdDialog
          serviceId={service.id}
          detector={editing}
          onClose={() => {
            setEditing(null);
          }}
        />
      )}
    </div>
  );
}

const STATE_HELP: Partial<Record<Detector['state'], string>> = {
  INSUFFICIENT_DATA: 'Starts on its own once there is enough history',
  NOT_CONFIGURED: 'The SDK does not send the data this needs, such as the owner of a resource',
};

export function thresholdSource(detector: Detector): string {
  const feedback =
    detector.false_positive_count > 0
      ? `raised by ${plural(detector.false_positive_count, 'false positive')}`
      : '';
  if (detector.manual_value !== null) return feedback ? `Set by hand, ${feedback}` : 'Set by hand';
  return feedback ? `Default, ${feedback}` : 'Default';
}

function DetectorRow({ detector, onEdit }: { detector: Detector; onEdit?: () => void }) {
  const text = detectorText[detector.type];
  const { minimum, maximum, default_value: standard, effective_value: effective } = detector;
  const place = (value: number) => `${((value - minimum) / (maximum - minimum)) * 100}%`;
  return (
    <tr>
      <td>
        <strong>{text.label}</strong>
        <p className="muted small">{text.watches}</p>
      </td>
      <td title={STATE_HELP[detector.state]}>
        <span className={detector.state === 'ACTIVE' ? 'tag tag--good' : 'tag'}>
          {detectorStateLabel[detector.state]}
        </span>
      </td>
      <td className="threshold-cell">
        <p className="muted small">{text.threshold}</p>
        <div
          className="threshold"
          role="img"
          aria-label={`${formatNumber(effective)} between ${formatNumber(minimum)} and ${formatNumber(maximum)}, default ${formatNumber(standard)}`}
        >
          <i style={{ left: place(standard) }} />
          <b style={{ left: place(effective) }} />
        </div>
      </td>
      <td className="right">
        <strong>{formatNumber(effective)}</strong>
      </td>
      <td className="small muted">{thresholdSource(detector)}</td>
      <td className="right">
        {onEdit && (
          <Button small aria-label={`Change the threshold of ${text.label}`} onClick={onEdit}>
            Change
          </Button>
        )}
      </td>
    </tr>
  );
}

interface ThresholdProps {
  serviceId: string;
  detector: Detector;
  onClose: () => void;
}

export function ThresholdDialog({ serviceId, detector, onClose }: ThresholdProps) {
  const update = useUpdateDetector(serviceId);
  const text = detectorText[detector.type];
  const [value, setValue] = useState(String(detector.manual_value ?? detector.effective_value));
  const number = Number(value);
  const { minimum, maximum } = detector;
  const outside = value.trim() === '' || !(number >= minimum && number <= maximum);
  const limits = `Between ${formatNumber(minimum)} and ${formatNumber(maximum)}. The default is ${formatNumber(detector.default_value)}.`;
  const save = (manualValue: number | null) => {
    update.mutate({ type: detector.type, manualValue }, { onSuccess: onClose });
  };
  const fields = update.error instanceof ApiError ? update.error.fields : {};

  return (
    <Dialog title={text.label} onClose={onClose}>
      <form
        className="form"
        onSubmit={(event) => {
          event.preventDefault();
          if (!outside) save(number);
        }}
      >
        {update.error && !fields.manual_value && <ErrorNotice error={update.error} />}
        <TextField
          label={text.threshold}
          type="number"
          step="any"
          value={value}
          hint={limits}
          error={fields.manual_value ?? (outside ? limits : undefined)}
          onChange={(event) => {
            setValue(event.target.value);
          }}
        />
        {detector.false_positive_count > 0 && (
          <p className="muted small">
            A value set by hand also resets the effect of earlier false positives.
          </p>
        )}
        <div className="dialog__foot">
          {detector.manual_value !== null && (
            <Button
              disabled={update.isPending}
              onClick={() => {
                save(null);
              }}
            >
              Use the default
            </Button>
          )}
          <Button
            type="submit"
            variant="primary"
            busy={update.isPending}
            disabled={outside || update.isPending}
          >
            Save
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function ServiceSettings({ service }: { service: Service }) {
  const update = useUpdateService(service.id);
  const [deleting, setDeleting] = useState(false);
  const fields = update.error instanceof ApiError ? update.error.fields : {};
  return (
    <Panel title="Service">
      <form
        className="inline-form"
        onSubmit={(event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          update.mutate({
            name: String(form.get('name')).trim(),
            environment: form.get('environment') as Environment,
          });
        }}
      >
        <TextField
          label="Name"
          name="name"
          required
          maxLength={100}
          defaultValue={service.name}
          error={fields.name}
        />
        <SelectField label="Environment" name="environment" defaultValue={service.environment}>
          {ENVIRONMENTS.map((value) => (
            <option key={value} value={value}>
              {environmentLabel[value]}
            </option>
          ))}
        </SelectField>
        <Button type="submit" busy={update.isPending}>
          Save
        </Button>
        <Button
          variant="danger"
          onClick={() => {
            setDeleting(true);
          }}
        >
          Delete service
        </Button>
      </form>
      {update.error && !fields.name && <ErrorNotice error={update.error} />}
      <p className="muted small" role="status">
        {update.isSuccess && 'Saved'}
      </p>
      {deleting && (
        <DeleteServiceDialog
          service={service}
          onClose={() => {
            setDeleting(false);
          }}
        />
      )}
    </Panel>
  );
}

function DeleteServiceDialog({ service, onClose }: { service: Service; onClose: () => void }) {
  const remove = useDeleteService(service.id);
  const navigate = useNavigate();
  const [name, setName] = useState('');
  return (
    <Dialog title={`Delete ${service.name}?`} onClose={onClose}>
      <form
        className="form"
        onSubmit={(event) => {
          event.preventDefault();
          remove.mutate(undefined, { onSuccess: () => void navigate('/services') });
        }}
      >
        {remove.error && <ErrorNotice error={remove.error} />}
        <p>
          Its keys, metrics, detections and incidents are deleted as well. This cannot be undone.
        </p>
        <TextField
          label={`Type ${service.name} to confirm`}
          value={name}
          autoComplete="off"
          onChange={(event) => {
            setName(event.target.value);
          }}
        />
        <div className="dialog__foot">
          <Button onClick={onClose}>Cancel</Button>
          <Button
            type="submit"
            variant="danger"
            busy={remove.isPending}
            disabled={name !== service.name || remove.isPending}
          >
            Delete service
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
