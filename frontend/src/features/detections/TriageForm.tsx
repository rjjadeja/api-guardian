import { Check } from 'lucide-react';
import { useId, useState } from 'react';
import { useTriage } from '../../api/queries';
import type { DetectionDetail, DetectionStatus, Detector } from '../../api/types';
import { formatNumber, plural } from '../../lib/format';
import { detectorText } from '../../lib/labels';
import { nextStatuses } from '../../lib/permissions';
import { Button } from '../../ui/Button';
import { ErrorNotice, Notice } from '../../ui/States';
import { useCan } from '../auth/useSession';

const ACTIONS: Record<DetectionStatus, string> = {
  ACKNOWLEDGED: 'Acknowledge',
  RESOLVED: 'Resolve',
  FALSE_POSITIVE: 'False positive',
  OPEN: 'Reopen',
};

export function TriageForm({ detection }: { detection: DetectionDetail }) {
  const mayTriage = useCan('triage');
  const triage = useTriage(detection.id);
  const [note, setNote] = useState(detection.triage_note ?? '');
  const id = useId();

  if (!mayTriage) {
    return <p className="muted small">Analysts and admins can review detections.</p>;
  }
  const send = (status: DetectionStatus) => {
    triage.mutate({ status, note: note.trim() || null });
  };
  return (
    <section className="stack-s triage">
      <div className="field">
        <label htmlFor={id}>Note</label>
        <textarea
          id={id}
          className="input"
          maxLength={1000}
          value={note}
          placeholder="What did you find?"
          onChange={(event) => {
            setNote(event.target.value);
          }}
        />
      </div>
      <div className="row">
        {nextStatuses(detection.status).map((status, index) => (
          <Button
            key={status}
            variant={index === 0 ? 'primary' : 'default'}
            disabled={triage.isPending}
            onClick={() => {
              send(status);
            }}
          >
            {ACTIONS[status]}
          </Button>
        ))}
        {note.trim() !== (detection.triage_note ?? '') && (
          <Button
            variant="quiet"
            disabled={triage.isPending}
            onClick={() => {
              send(detection.status);
            }}
          >
            Save note only
          </Button>
        )}
      </div>
      {detection.status !== 'FALSE_POSITIVE' && (
        <p className="muted small">
          A false positive makes this detector less sensitive for {detection.service_name}, within
          fixed limits.
        </p>
      )}
      {triage.error && <ErrorNotice error={triage.error} />}
      <div aria-live="polite">
        {triage.data && <ThresholdResult detector={triage.data.detector} />}
      </div>
    </section>
  );
}

function ThresholdResult({ detector }: { detector: Detector }) {
  return (
    <Notice tone="good" icon={Check}>
      Saved. The threshold of “{detectorText[detector.type].label}” on this service is now{' '}
      <strong className="num">{formatNumber(detector.effective_value)}</strong> (default{' '}
      {formatNumber(detector.default_value)}
      {detector.false_positive_count > 0 &&
        `, raised by ${plural(detector.false_positive_count, 'false positive')}`}
      ).
    </Notice>
  );
}
