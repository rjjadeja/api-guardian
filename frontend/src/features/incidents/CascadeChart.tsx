import type { CSSProperties } from 'react';
import type { IncidentDetail } from '../../api/types';
import { timeTicks } from '../../charts/ticks';
import { detectorText, severityLabel } from '../../lib/labels';
import { formatTime } from '../../lib/time';
import { SeverityIcon, SubjectLabel } from '../../ui/Marks';
import { buildCascade, type CascadeBar } from './cascade';

interface Props {
  incident: IncidentDetail;
  /** Detection under the pointer or focus, shared with the timeline. */
  highlighted: string | null;
  onHighlight: (detectionId: string | null) => void;
  onOpen: (detectionId: string) => void;
}

const percent = (value: number) => `${value * 100}%`;

/** How the problem spread: one lane per subject on a common time axis. */
export function CascadeChart({ incident, highlighted, onHighlight, onOpen }: Props) {
  const cascade = buildCascade(incident);
  if (!cascade) return null;
  const { from, to, lanes, markers } = cascade;
  const ticks = timeTicks(from, to, 8);
  const position = (at: number) => percent((at - from) / (to - from));

  return (
    <div className="cascade">
      <div className="cascade__grid" aria-hidden>
        {ticks.map((at) => (
          <span key={at} style={{ left: position(at) }}>
            <i>{formatTime(at)}</i>
          </span>
        ))}
        {markers.map((marker) => (
          <span
            key={marker.id}
            className="cascade__marker"
            style={{ left: percent(marker.position) }}
          >
            <b>{marker.title}</b>
          </span>
        ))}
      </div>
      <ol className="cascade__lanes">
        {lanes.map((lane) => (
          <li
            key={lane.key}
            className={lane.firstToDegrade ? 'cascade__lane cascade__lane--first' : 'cascade__lane'}
          >
            <div className="cascade__label">
              <SubjectLabel label={lane.label} />
              <span className="small">
                {lane.firstToDegrade ? (
                  <strong className="cascade__first">First to degrade</strong>
                ) : (
                  <span className="muted">
                    {lane.delayMinutes === 0 ? 'From the start' : `+${lane.delayMinutes} min`}
                  </span>
                )}
              </span>
            </div>
            <div className="cascade__track" style={{ height: lane.bars.length * 24 + 12 }}>
              {lane.bars.map((bar, row) => (
                <Bar
                  key={bar.detection.id}
                  bar={bar}
                  row={row}
                  dimmed={highlighted !== null && highlighted !== bar.detection.id}
                  onHighlight={onHighlight}
                  onOpen={onOpen}
                />
              ))}
            </div>
          </li>
        ))}
      </ol>
    </div>
  );
}

interface BarProps {
  bar: CascadeBar;
  row: number;
  dimmed: boolean;
  onHighlight: (detectionId: string | null) => void;
  onOpen: (detectionId: string) => void;
}

function Bar({ bar, row, dimmed, onHighlight, onOpen }: BarProps) {
  const { detection, left, width, detectedAt, continuing } = bar;
  const { label } = detectorText[detection.type];
  const name = detection.variant ? `${label} (${detection.variant})` : label;
  const severity = detection.severity.toLowerCase();
  // The label may run past the end of a short bar, so it is never cut off. It moves behind the
  // mark of the detection when there is no room before it, and to the left near the end.
  const delay = width > 0 ? Math.min(1, (detectedAt - left) / width) : 0;
  const place = detectedAt > 0.85 ? 'end' : detectedAt - left < 0.12 ? 'after' : 'before';
  return (
    <button
      type="button"
      className={`bar bar--${severity} ${dimmed ? 'bar--dimmed' : ''} ${continuing ? 'bar--open' : ''}`}
      style={{ left: percent(left), width: `max(${percent(width)}, 8px)`, top: row * 24 + 6 }}
      aria-label={`${name}, ${severityLabel[detection.severity]}, from ${formatTime(detection.onset_at)}, detected ${formatTime(detection.detected_at)}. Show details`}
      onMouseEnter={() => {
        onHighlight(detection.id);
      }}
      onMouseLeave={() => {
        onHighlight(null);
      }}
      onFocus={() => {
        onHighlight(detection.id);
      }}
      onBlur={() => {
        onHighlight(null);
      }}
      onClick={() => {
        onOpen(detection.id);
      }}
    >
      <span
        style={{ '--delay': percent(delay) } as CSSProperties}
        className={`bar__label bar__label--${place}`}
      >
        <SeverityIcon severity={detection.severity} size={11} />
        {name}
      </span>
      {width > 0 && (
        <span
          className="bar__detected"
          title={`Detected ${formatTime(detection.detected_at)}`}
          style={{ left: percent(delay) }}
        />
      )}
    </button>
  );
}
