import type { Detection, IncidentDetail } from '../../api/types';

export interface CascadeBar {
  detection: Detection;
  /** Positions on the axis, from 0 to 1. */
  left: number;
  width: number;
  detectedAt: number;
  continuing: boolean;
}

export interface CascadeLane {
  key: string;
  label: string;
  bars: CascadeBar[];
  /** Minutes after the first lane. */
  delayMinutes: number;
  firstToDegrade: boolean;
}

export interface CascadeMarker {
  id: string;
  at: number;
  position: number;
  title: string;
}

export interface Cascade {
  from: number;
  to: number;
  lanes: CascadeLane[];
  markers: CascadeMarker[];
}

const MINUTE = 60_000;

/** One lane per subject, ordered by the moment its first pattern began. */
export function buildCascade(incident: IncidentDetail, now = Date.now()): Cascade | null {
  const { detections, timeline, first_degraded_endpoint: first } = incident;
  if (detections.length === 0) return null;

  const endOf = (detection: Detection) =>
    detection.ended_at
      ? Date.parse(detection.ended_at)
      : incident.state === 'ACTIVE'
        ? now
        : Date.parse(detection.last_window_end);
  const changes = timeline.filter((entry) => entry.kind === 'TRAFFIC_CHANGE');
  const starts = [
    ...detections.map((detection) => Date.parse(detection.onset_at)),
    ...changes.map((entry) => Date.parse(entry.at)),
  ];
  const ends = [
    ...detections.map(endOf),
    ...detections.map((detection) => Date.parse(detection.detected_at)),
  ];
  const earliest = Math.min(...starts);
  const latest = Math.max(...ends, earliest + 5 * MINUTE);
  const margin = Math.max(MINUTE, (latest - earliest) * 0.04);
  const from = earliest - margin;
  const to = latest + (incident.state === 'ACTIVE' ? 0 : margin);
  const place = (at: number) => Math.min(1, Math.max(0, (at - from) / (to - from)));

  const groups = new Map<string, Detection[]>();
  for (const detection of detections) {
    const key = `${detection.subject.kind}:${detection.subject.key}`;
    groups.set(key, [...(groups.get(key) ?? []), detection]);
  }
  const lanes = [...groups].map(([key, items]) => {
    const onset = Math.min(...items.map((item) => Date.parse(item.onset_at)));
    const subject = items[0]?.subject;
    return {
      key,
      label: subject?.label ?? key,
      onset,
      firstToDegrade:
        first !== null && subject?.kind === 'ENDPOINT' && subject.endpoint_id === first.endpoint_id,
      bars: items
        .map((detection) => {
          const left = place(Date.parse(detection.onset_at));
          return {
            detection,
            left,
            width: Math.max(0, place(endOf(detection)) - left),
            detectedAt: place(Date.parse(detection.detected_at)),
            continuing: detection.ended_at === null && incident.state === 'ACTIVE',
          };
        })
        .sort((a, b) => a.left - b.left),
    };
  });
  lanes.sort((a, b) => a.onset - b.onset || Number(b.firstToDegrade) - Number(a.firstToDegrade));
  const start = lanes[0]?.onset ?? from;
  return {
    from,
    to,
    lanes: lanes.map(({ onset, ...lane }) => ({
      ...lane,
      delayMinutes: Math.round((onset - start) / MINUTE),
    })),
    markers: changes.map((entry) => ({
      id: entry.id,
      at: Date.parse(entry.at),
      position: place(Date.parse(entry.at)),
      title: entry.title,
    })),
  };
}
