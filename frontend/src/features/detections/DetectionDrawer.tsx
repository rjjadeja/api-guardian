import { lazy, Suspense } from 'react';
import { Link } from 'react-router';
import { useDetection } from '../../api/queries';
import type { DetectionDetail } from '../../api/types';
import { formatExpected, formatNumber, formatValue } from '../../lib/format';
import { baselineLabel, detectorText } from '../../lib/labels';
import { between, formatDuration } from '../../lib/time';
import { useQueryParams } from '../../lib/useQueryParams';
import { Dialog } from '../../ui/Dialog';
import { Moment, SeverityMark, StatusTag, SubjectLabel } from '../../ui/Marks';
import { RangeBar } from '../../ui/RangeBar';
import { QueryView, Skeleton } from '../../ui/States';
import { EvidenceRows } from './EvidenceRows';
import { TriageForm } from './TriageForm';

const EvidenceChart = lazy(() =>
  import('../../charts/EvidenceChart').then((module) => ({ default: module.EvidenceChart })),
);

/** Shows the detection named in the address, on whichever screen that is. */
export function DetectionDrawer() {
  const params = useQueryParams();
  const id = params.text('detection');
  if (!id) return null;
  return (
    <DrawerContent
      key={id}
      id={id}
      onClose={() => {
        params.update({ detection: null }, { keepPage: true });
      }}
    />
  );
}

function DrawerContent({ id, onClose }: { id: string; onClose: () => void }) {
  const detection = useDetection(id);
  const type = detection.data?.type;
  return (
    <Dialog
      variant="drawer"
      title={type ? detectorText[type].label : 'Detection'}
      onClose={onClose}
    >
      <QueryView query={detection}>{(data) => <DetectionView detection={data} />}</QueryView>
    </Dialog>
  );
}

function DetectionView({ detection }: { detection: DetectionDetail }) {
  const { unit } = detection;
  const expected = formatExpected(detection.expected_low, detection.expected_high, unit);
  const latest = detection.evidence.findLast((item) => item.rows.length > 0);
  return (
    <div className="stack">
      <div className="stack-s">
        <div className="row">
          <SeverityMark severity={detection.severity} />
          <StatusTag status={detection.status} />
          <span className="muted small">{detection.ended_at ? 'Ended' : 'Still continuing'}</span>
        </div>
        <p className="lead">{detection.title}</p>
        <p>
          <SubjectLabel label={detection.subject.label} />{' '}
          <span className="muted">on {detection.service_name}</span>
        </p>
      </div>

      <div className="observed">
        <div>
          <p className="muted small">Observed</p>
          <p className="observed__value">{formatValue(detection.observed_value, unit)}</p>
        </div>
        <div>
          <p className="muted small">Usual</p>
          <p className="observed__usual">{expected ?? 'No baseline'}</p>
        </div>
        <RangeBar
          observed={detection.observed_value}
          low={detection.expected_low}
          high={detection.expected_high}
          unit={unit}
        />
      </div>

      {detection.evidence.length > 1 && (
        <Suspense fallback={<Skeleton height={190} />}>
          <EvidenceChart evidence={detection.evidence} unit={unit} />
        </Suspense>
      )}

      <dl className="facts">
        <dt>Why it was flagged</dt>
        <dd>
          {detectorText[detection.type].watches}
          {detection.score !== null &&
            `. Score ${formatNumber(detection.score)}, threshold ${formatNumber(detection.threshold_value)}`}
          {detection.score === null && `. Threshold ${formatNumber(detection.threshold_value)}`}
        </dd>
        {detection.baseline_scope && (
          <>
            <dt>Compared with</dt>
            <dd>The usual level for {baselineLabel[detection.baseline_scope]}</dd>
          </>
        )}
        <dt>Started</dt>
        <dd>
          <Moment at={detection.onset_at} />, detected{' '}
          {formatDuration(between(detection.onset_at, detection.detected_at))} later
        </dd>
        <dt>Last seen</dt>
        <dd>
          <Moment at={detection.last_window_end} />
        </dd>
        {detection.incident_id && (
          <>
            <dt>Incident</dt>
            <dd>
              <Link to={`/incidents/${detection.incident_id}`}>Open the timeline</Link>
            </dd>
          </>
        )}
        {detection.triaged_at && (
          <>
            <dt>Reviewed</dt>
            <dd>
              {detection.triaged_by ?? 'Deleted user'}, <Moment at={detection.triaged_at} />
              {detection.triage_note && <p className="quote">{detection.triage_note}</p>}
            </dd>
          </>
        )}
        {detection.resolution_reason === 'LATE_DATA' && (
          <>
            <dt>Resolved</dt>
            <dd>Late data arrived and explained the pattern</dd>
          </>
        )}
      </dl>

      <TriageForm detection={detection} />
      {latest && <EvidenceRows evidence={latest} />}
    </div>
  );
}
