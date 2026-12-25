import type { Detection } from '../../api/types';
import { formatValue } from '../../lib/format';
import { detectorText } from '../../lib/labels';
import { useQueryParams } from '../../lib/useQueryParams';
import { Moment, SeverityIcon, StatusTag, SubjectLabel } from '../../ui/Marks';
import { severityLabel } from '../../lib/labels';

/** Compact entry of a list. Opens the drawer of the detection. */
export function DetectionItem({ detection }: { detection: Detection }) {
  const params = useQueryParams();
  return (
    <li>
      <button
        type="button"
        onClick={() => {
          params.update({ detection: detection.id }, { keepPage: true });
        }}
      >
        <SeverityIcon severity={detection.severity} />
        <span className="detection-list__text">
          <span className="row spread">
            <strong>
              {detectorText[detection.type].label}
              <span className="sr-only">, {severityLabel[detection.severity]}</span>
            </strong>
            <span className="muted small">
              <Moment at={detection.detected_at} />
            </span>
          </span>
          <SubjectLabel label={detection.subject.label} />
          <span className="row spread small muted">
            <span>{formatValue(detection.observed_value, detection.unit)} observed</span>
            {detection.status !== 'OPEN' && <StatusTag status={detection.status} />}
          </span>
        </span>
      </button>
    </li>
  );
}
