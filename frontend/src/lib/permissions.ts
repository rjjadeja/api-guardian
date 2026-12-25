import type { DetectionStatus, Role } from '../api/types';

/** `triage` covers detections, endpoint flags, thresholds, reports and the simulator. */
export type Permission = 'triage' | 'administer';

export function can(role: Role, permission: Permission): boolean {
  return role === 'ADMIN' || (role === 'ANALYST' && permission === 'triage');
}

const TRANSITIONS: Record<DetectionStatus, DetectionStatus[]> = {
  OPEN: ['ACKNOWLEDGED', 'RESOLVED', 'FALSE_POSITIVE'],
  ACKNOWLEDGED: ['RESOLVED', 'FALSE_POSITIVE', 'OPEN'],
  RESOLVED: ['OPEN', 'FALSE_POSITIVE'],
  FALSE_POSITIVE: ['OPEN'],
};

export const nextStatuses = (status: DetectionStatus) => TRANSITIONS[status];
