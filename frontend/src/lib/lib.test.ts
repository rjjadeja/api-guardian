import { describe, expect, it } from 'vitest';
import type { Scenario } from '../api/types';
import { incidentOfRun, matchLabel } from '../features/simulator/SimulatorPage';
import { buildRun, createWorld } from '../mocks/world';
import { formatExpected, formatMs, formatNumber, formatRatio, formatValue } from './format';
import { metricLabel } from './labels';
import { can, nextStatuses } from './permissions';

describe('format', () => {
  it('uses the unit of the value', () => {
    expect(formatValue(0.583, 'ratio')).toBe('58%');
    expect(formatValue(1840, 'ms')).toBe('1.84 s');
    expect(formatValue(1, 'days')).toBe('1 day');
    expect(formatValue(1.187, 'score')).toBe('1.19');
    expect(formatValue(12_345, 'requests')).toBe('12,345');
  });
  it('does not turn a small or missing value into zero', () => {
    expect(formatRatio(0.0004)).toBe('<0.1%');
    expect(formatRatio(0)).toBe('0%');
    expect([formatNumber(null), formatMs(null), formatRatio(null)]).toEqual(['–', '–', '–']);
  });
  it('describes a range that is open on one side', () => {
    expect(formatExpected(null, 5, 'count')).toBe('up to 5');
    expect(formatExpected(5, null, 'count')).toBe('at least 5');
    expect(formatExpected(null, null, 'count')).toBeNull();
  });
});

it('turns the name of a metric into words', () => {
  expect(['requests_5m', 'p95_ms', 'ratio_5xx'].map(metricLabel)).toEqual([
    'requests in 5 min',
    'p95',
    '5xx responses',
  ]);
});

describe('permissions', () => {
  it('lets analysts review and only admins administer', () => {
    expect([can('VIEWER', 'triage'), can('ANALYST', 'triage'), can('ADMIN', 'triage')]).toEqual([
      false,
      true,
      true,
    ]);
    expect([can('ANALYST', 'administer'), can('ADMIN', 'administer')]).toEqual([false, true]);
  });
  it('offers only the changes of status that the API accepts', () => {
    expect(nextStatuses('FALSE_POSITIVE')).toEqual(['OPEN']);
    expect(nextStatuses('RESOLVED')).not.toContain('ACKNOWLEDGED');
  });
});

describe('matching a scenario label', () => {
  const { detections } = createWorld();
  const label = (name: Scenario['name']) => {
    const [first] = buildRun(1, name, 'COMPLETED', '', '').expected;
    if (!first) throw new Error('missing label');
    return first;
  };
  it('needs the type, the variant and the subject', () => {
    const expected = label('bulk_deletion');
    expect(matchLabel(expected, detections)?.type).toBe('DESTRUCTIVE_BURST');
    expect(matchLabel({ ...expected, subject: 'someone else' }, detections)).toBeUndefined();
    expect(matchLabel({ ...expected, variant: '' }, detections)).toBeUndefined();
  });
  it('links the incident of this run and not one of an earlier run', () => {
    const run = (name: Scenario['name']) => buildRun(1, name, 'RUNNING', '', '');
    const deletion = matchLabel(label('bulk_deletion'), detections);
    if (!deletion) throw new Error('missing detection');
    const left = [{ ...deletion, incident_id: 'earlier' }];
    expect(incidentOfRun(run('bulk_deletion'), left)).toBe('earlier');
    expect(incidentOfRun(run('slow_dependency_outage'), left)).toBeUndefined();
  });
});
