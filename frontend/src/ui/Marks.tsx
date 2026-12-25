import type { DetectionStatus, IncidentState, Severity } from '../api/types';
import { incidentStateLabel, severityLabel, statusLabel } from '../lib/labels';
import { formatMoment, formatUtc } from '../lib/time';

/** One shape per level, so severity can be told apart without colour. */
export function SeverityIcon({ severity, size = 13 }: { severity: Severity; size?: number }) {
  const fill = `var(--${severity.toLowerCase()})`;
  return (
    <svg width={size} height={size} viewBox="0 0 14 14" aria-hidden>
      {severity === 'LOW' && (
        <circle cx="7" cy="7" r="4.6" fill="none" stroke={fill} strokeWidth="2" />
      )}
      {severity === 'MEDIUM' && <path d="M7 1 13 7 7 13 1 7Z" fill={fill} />}
      {severity === 'HIGH' && <path d="M7 1.2 13.4 12.6H.6Z" fill={fill} />}
      {severity === 'CRITICAL' && (
        <>
          <path d="M4.2.6h5.6l3.6 3.6v5.6l-3.6 3.6H4.2L.6 9.8V4.2Z" fill={fill} />
          <path d="M7 3.4v4.4M7 9.4v1.4" stroke="#fff" strokeWidth="1.8" />
        </>
      )}
    </svg>
  );
}

export function SeverityMark({ severity }: { severity: Severity }) {
  return (
    <span className="severity">
      <SeverityIcon severity={severity} />
      {severityLabel[severity]}
    </span>
  );
}

export function StatusTag({ status }: { status: DetectionStatus }) {
  return (
    <span className={status === 'OPEN' ? 'tag tag--accent' : 'tag'}>{statusLabel[status]}</span>
  );
}

export function IncidentStateTag({ state }: { state: IncidentState }) {
  return (
    <span className={state === 'ACTIVE' ? 'tag tag--critical' : 'tag'}>
      {incidentStateLabel[state]}
    </span>
  );
}

export function Moment({ at }: { at: string }) {
  return (
    <time className="nowrap num" dateTime={at} title={formatUtc(at)}>
      {formatMoment(at)}
    </time>
  );
}

export function EndpointName({ method, route }: { method: string; route: string }) {
  return (
    <span>
      <span className="method">{method}</span>{' '}
      <span className="route">{route === '__unmatched__' ? 'Unmatched requests' : route}</span>
    </span>
  );
}

/** A subject label such as "GET /invoices/{id}", or the name of a client or address. */
export function SubjectLabel({ label }: { label: string }) {
  const match = /^([A-Z]+) (\/.*|__\w+__)$/.exec(label);
  if (!match?.[1] || !match[2]) return <span className="route">{label}</span>;
  return <EndpointName method={match[1]} route={match[2]} />;
}
