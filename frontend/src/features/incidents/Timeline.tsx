import {
  ArrowRight,
  CheckCheck,
  Flag,
  Radar,
  TrendingUp,
  Undo2,
  type LucideIcon,
} from 'lucide-react';
import type { TimelineEntry } from '../../api/types';
import { formatTime, formatUtc } from '../../lib/time';
import { SeverityMark } from '../../ui/Marks';

const ICONS: Record<TimelineEntry['kind'], LucideIcon> = {
  TRAFFIC_CHANGE: TrendingUp,
  FIRST_DEGRADATION: Flag,
  DEGRADATION: ArrowRight,
  DETECTION: Radar,
  RECOVERY: Undo2,
  CLOSED: CheckCheck,
};

interface Props {
  entries: TimelineEntry[];
  highlighted: string | null;
  onHighlight: (detectionId: string | null) => void;
  onOpen: (detectionId: string) => void;
}

export function Timeline({ entries, highlighted, onHighlight, onOpen }: Props) {
  const start = entries[0] ? Date.parse(entries[0].at) : 0;
  return (
    <ol className="timeline">
      {entries.map((entry) => {
        const Icon = ICONS[entry.kind];
        const minutes = Math.round((Date.parse(entry.at) - start) / 60_000);
        const { detection_id: detectionId } = entry;
        const classes = [
          'timeline__entry',
          entry.kind === 'FIRST_DEGRADATION' && 'timeline__entry--first',
          detectionId && detectionId === highlighted && 'timeline__entry--lit',
        ];
        return (
          <li
            key={entry.id}
            className={classes.filter(Boolean).join(' ')}
            onMouseEnter={() => {
              onHighlight(detectionId);
            }}
            onMouseLeave={() => {
              onHighlight(null);
            }}
          >
            <div className="timeline__time">
              <time dateTime={entry.at} title={formatUtc(entry.at)}>
                {formatTime(entry.at)}
              </time>
              <span className="muted">{minutes === 0 ? 'start' : `+${minutes} min`}</span>
            </div>
            <span className="timeline__icon">
              <Icon size={13} aria-hidden />
            </span>
            <div className="timeline__text">
              {entry.kind === 'FIRST_DEGRADATION' && (
                <p className="timeline__flag">First to degrade</p>
              )}
              <h3>{entry.title}</h3>
              {entry.detail && <p className="muted small">{entry.detail}</p>}
              <div className="row small">
                {entry.severity && <SeverityMark severity={entry.severity} />}
                {detectionId && (
                  <button
                    type="button"
                    className="link-button"
                    aria-label={`Show evidence for ${entry.title}`}
                    onClick={() => {
                      onOpen(detectionId);
                    }}
                  >
                    Show evidence
                  </button>
                )}
              </div>
            </div>
          </li>
        );
      })}
    </ol>
  );
}
