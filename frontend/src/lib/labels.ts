import type {
  Baseline,
  DetectionStatus,
  Detector,
  DetectorType,
  Environment,
  IncidentState,
  Role,
  Severity,
} from '../api/types';

export const SEVERITIES: Severity[] = ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW'];
export const STATUSES: DetectionStatus[] = ['OPEN', 'ACKNOWLEDGED', 'RESOLVED', 'FALSE_POSITIVE'];
export const INCIDENT_STATES: IncidentState[] = ['ACTIVE', 'CLOSED', 'DISMISSED'];
export const ENVIRONMENTS: Environment[] = ['production', 'staging', 'development'];
export const ROLES: Role[] = ['ADMIN', 'ANALYST', 'VIEWER'];

export const severityLabel: Record<Severity, string> = {
  LOW: 'Low',
  MEDIUM: 'Medium',
  HIGH: 'High',
  CRITICAL: 'Critical',
};

export const statusLabel: Record<DetectionStatus, string> = {
  OPEN: 'Open',
  ACKNOWLEDGED: 'Acknowledged',
  FALSE_POSITIVE: 'False positive',
  RESOLVED: 'Resolved',
};

export const incidentStateLabel: Record<IncidentState, string> = {
  ACTIVE: 'Active',
  CLOSED: 'Closed',
  DISMISSED: 'Dismissed',
};

export const environmentLabel: Record<Environment, string> = {
  production: 'Production',
  staging: 'Staging',
  development: 'Development',
};

export const roleLabel: Record<Role, string> = {
  ADMIN: 'Admin',
  ANALYST: 'Analyst',
  VIEWER: 'Viewer',
};

export const roleDescription: Record<Role, string> = {
  ADMIN: 'Everything, including services, keys and users',
  ANALYST: 'Triage, endpoint flags, thresholds and reports',
  VIEWER: 'Read only',
};

export const baselineLabel: Record<Baseline, string> = {
  HOUR_OF_WEEK: 'this hour of the week',
  HOUR_OF_DAY: 'this hour of the day',
  ALL: 'the whole history',
};

interface DetectorText {
  label: string;
  watches: string;
  threshold: string;
}

export const detectorText: Record<DetectorType, DetectorText> = {
  TRAFFIC_SPIKE: {
    label: 'Traffic spike',
    watches: 'Far more requests than usual',
    threshold: 'Distance from the usual level',
  },
  TRAFFIC_DROP: {
    label: 'Traffic drop',
    watches: 'Far fewer requests than usual',
    threshold: 'Distance from the usual level',
  },
  ERROR_SPIKE: {
    label: 'Error spike',
    watches: 'An endpoint fails more often than usual',
    threshold: 'Distance from the usual level',
  },
  LATENCY_DRIFT: {
    label: 'Latency drift',
    watches: 'An endpoint answers more slowly than usual',
    threshold: 'Distance from the usual level',
  },
  AUTH_FAILURE_BURST: {
    label: 'Failed sign in burst',
    watches: 'One client or IP fails to authenticate many times',
    threshold: 'Failures in 5 minutes',
  },
  DESTRUCTIVE_BURST: {
    label: 'Destructive burst',
    watches: 'One client deletes or writes far more than usual',
    threshold: 'Deletes in 5 minutes',
  },
  CROSS_TENANT_ACCESS: {
    label: 'Cross tenant access',
    watches: 'One client reads records of many owners',
    threshold: 'Owners in 15 minutes',
  },
  ENUMERATION: {
    label: 'Identifier enumeration',
    watches: 'One client walks through record identifiers',
    threshold: 'Records on one route in 5 minutes',
  },
  UNAUTHENTICATED_SUCCESS: {
    label: 'Unauthenticated success',
    watches: 'A protected endpoint answers without credentials',
    threshold: 'Answers in 15 minutes',
  },
  NEW_ENDPOINT: {
    label: 'New endpoint',
    watches: 'A route appears that was not seen while learning',
    threshold: 'Requests in 15 minutes',
  },
  QUIET_ENDPOINT: {
    label: 'Reawakened endpoint',
    watches: 'A route is called again after a long silence',
    threshold: 'Days without traffic',
  },
  BEHAVIOURAL_OUTLIER: {
    label: 'Behavioural outlier',
    watches: 'The mix of requests of one client is unusual as a whole',
    threshold: 'Model score',
  },
};

export const DETECTORS = Object.keys(detectorText) as DetectorType[];

export const detectorStateLabel: Record<Detector['state'], string> = {
  ACTIVE: 'Watching',
  INSUFFICIENT_DATA: 'Needs more data',
  NOT_CONFIGURED: 'Not configured',
};

/** Turns the name of a metric into words. The unit is left out, because the value shows it. */
export function metricLabel(metric: string): string {
  return metric
    .replace(/^ratio_(\dxx)$/, '$1 responses')
    .replace(/_ms$/, '')
    .replace(/_(\d+)m$/, ' in $1 min')
    .replaceAll('_', ' ');
}
