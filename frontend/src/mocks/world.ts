/*
 * An in-memory stand-in for the API, for development without a backend and for tests. All of its
 * data is made up and is shown in a workspace that is marked as demo data.
 */
import type {
  Detection,
  DetectionDetail,
  Detector,
  DetectorType,
  Endpoint,
  Evidence,
  Incident,
  IncidentDetail,
  IngestKey,
  Learning,
  MetricPoint,
  Recommendation,
  Report,
  Role,
  Scenario,
  ScenarioRun,
  Service,
  ServiceHealth,
  Severity,
  Tenant,
  TimelineEntry,
  User,
} from '../api/types';

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

export const uuid = (kind: number, index: number) =>
  `${String(kind).padStart(8, '0')}-0000-4000-8000-${String(index).padStart(12, '0')}`;

/** Repeatable noise between -1 and 1. */
function noise(seed: number): number {
  const value = Math.sin(seed * 12.9898) * 43758.5453;
  return (value - Math.floor(value)) * 2 - 1;
}

const ROUTES: [Endpoint['method'], string, number, number][] = [
  ['GET', '/invoices/{id}', 41, 62],
  ['GET', '/invoices', 28, 88],
  ['GET', '/customers/{id}', 24, 54],
  ['POST', '/auth/login', 13, 121],
  ['GET', '/customers', 11, 79],
  ['POST', '/payments', 9, 148],
  ['POST', '/invoices', 7, 96],
  ['GET', '/payments/{id}', 6, 58],
  ['GET', '/health', 4, 3],
  ['PUT', '/invoices/{id}', 3, 91],
  ['GET', '/reports/summary', 2, 310],
  ['DELETE', '/invoices/{id}', 1, 66],
  ['GET', '/internal/export', 0.4, 420],
  ['GET', '/v1/invoices', 0, 95],
];

const DETECTOR_DEFAULTS: [DetectorType, number, number, number, Detector['unit']][] = [
  ['TRAFFIC_SPIKE', 6, 3, 18, 'z'],
  ['TRAFFIC_DROP', 5, 2.5, 15, 'z'],
  ['ERROR_SPIKE', 6, 3, 18, 'z'],
  ['LATENCY_DRIFT', 5, 2.5, 15, 'z'],
  ['AUTH_FAILURE_BURST', 30, 15, 90, 'count'],
  ['DESTRUCTIVE_BURST', 20, 10, 60, 'count'],
  ['CROSS_TENANT_ACCESS', 10, 5, 30, 'count'],
  ['ENUMERATION', 60, 30, 180, 'count'],
  ['UNAUTHENTICATED_SUCCESS', 5, 2.5, 15, 'count'],
  ['NEW_ENDPOINT', 3, 1, 50, 'requests'],
  ['QUIET_ENDPOINT', 7, 1, 10, 'days'],
  ['BEHAVIOURAL_OUTLIER', 1.15, 1, 1.4, 'score'],
];

const SCENARIOS: Scenario[] = [
  ['normal', 'Normal traffic', 'Nothing unusual happens.', 10, []],
  [
    'marketing_spike',
    'Marketing campaign',
    'Four to seven times the traffic with healthy responses.',
    10,
    ['TRAFFIC_SPIKE'],
  ],
  [
    'credential_stuffing',
    'Credential stuffing',
    'Three addresses try many logins that fail.',
    6,
    ['AUTH_FAILURE_BURST'],
  ],
  [
    'bulk_deletion',
    'Bulk deletion',
    'One regular client starts to delete invoices.',
    6,
    ['DESTRUCTIVE_BURST'],
  ],
  [
    'cross_tenant_walk',
    'Cross tenant walk',
    'One client reads the records of many owners.',
    8,
    ['CROSS_TENANT_ACCESS'],
  ],
  [
    'id_enumeration',
    'Identifier enumeration',
    'One client requests consecutive identifiers.',
    6,
    ['ENUMERATION'],
  ],
  [
    'slow_dependency_outage',
    'Slow dependency',
    'One endpoint slows down, three follow, then all four fail.',
    12,
    ['LATENCY_DRIFT', 'ERROR_SPIKE'],
  ],
  [
    'bad_deploy_5xx',
    'Faulty release',
    'One endpoint starts to answer with server errors.',
    6,
    ['ERROR_SPIKE'],
  ],
  [
    'exposed_endpoint',
    'Exposed endpoint',
    'A protected endpoint answers without credentials.',
    8,
    ['UNAUTHENTICATED_SUCCESS'],
  ],
  ['traffic_loss', 'Traffic loss', 'Most requests stop arriving.', 8, ['TRAFFIC_DROP']],
  [
    'shadow_endpoint',
    'Unknown route',
    'A route appears that was never seen before.',
    6,
    ['NEW_ENDPOINT'],
  ],
  [
    'dormant_endpoint',
    'Dormant route',
    'A route that was silent for days is called again.',
    5,
    ['QUIET_ENDPOINT'],
  ],
  [
    'odd_client_mix',
    'Unusual client',
    'One client changes how it uses the API.',
    8,
    ['BEHAVIOURAL_OUTLIER'],
  ],
].map(([name, title, description, duration_minutes, expected_types]) => ({
  name,
  title,
  description,
  duration_minutes,
  expected_types,
})) as Scenario[];

export interface World {
  tenant: Tenant;
  users: User[];
  services: Service[];
  endpoints: Endpoint[];
  detections: DetectionDetail[];
  incidents: IncidentDetail[];
  detectors: Detector[];
  keys: Record<string, IngestKey[]>;
  recommendations: Recommendation[];
  scenarios: Scenario[];
  runs: ScenarioRun[];
}

export const SERVICE_ID = uuid(1, 1);
export const LEARNING_SERVICE_ID = uuid(1, 2);
export const NEW_SERVICE_ID = uuid(1, 3);
export const INCIDENT_ID = uuid(3, 1);

/** How long ago the outage in the mock data began. */
const OUTAGE_MINUTES = 24;

export function createWorld(now = Date.now()): World {
  const minute = Math.floor(now / MINUTE) * MINUTE;
  const ago = (minutes: number) => new Date(minute - minutes * MINUTE).toISOString();
  const learned: Learning = {
    complete: true,
    completed_at: ago(12 * 1440),
    first_event_at: ago(13 * 1440),
    estimated_completion_at: null,
    requests_seen: 1000,
    requests_needed: 1000,
  };

  const endpoints = ROUTES.map(([method, route, rate, latency], index): Endpoint => {
    const quiet = route === '/v1/invoices';
    const exported = route === '/internal/export';
    const open = route === '/health' || route === '/auth/login';
    return {
      id: index + 1,
      service_id: SERVICE_ID,
      method,
      route,
      first_seen_at: exported ? ago(1.4 * 1440) : ago(13 * 1440),
      last_seen_at: quiet ? ago(9 * 1440) : ago(Math.ceil(rate < 1 ? 7 : 1)),
      is_new: exported,
      is_quiet: quiet,
      is_exposed: exported,
      is_sensitive: method === 'DELETE' || route === '/payments',
      is_documented: !exported && !quiet,
      is_public: open,
      auth_expectation: open ? 'OPEN' : exported ? 'UNKNOWN' : 'REQUIRED',
      unauth_success_seen: open || exported,
      last_unauth_success_at: open || exported ? ago(exported ? 7 : 1) : null,
      requests_24h: Math.round(rate * 1440 * 0.92),
      error_ratio_24h: quiet ? null : 0.004 + Math.abs(noise(index)) * 0.006,
      p95_ms_24h: quiet ? null : latency * 2.1,
    };
  });
  const endpointId = (method: string, route: string) =>
    endpoints.find((item) => item.method === method && item.route === route)?.id ?? 0;

  const detections: DetectionDetail[] = [];
  interface Draft {
    type: DetectorType;
    variant?: Detection['variant'];
    severity: Severity;
    subject: [Detection['subject']['kind'], string, string?];
    onset: number;
    detected: number;
    ended?: number;
    observed: number;
    usual?: [number, number];
    unit: Detection['unit'];
    metric: string;
    score?: number;
    threshold: number;
    incident?: string;
    status?: Detection['status'];
    rows?: Record<string, unknown>[];
  }
  const add = (draft: Draft) => {
    const [kind, key, method] = draft.subject;
    const label = method ? `${method} ${key}` : key || 'Whole service';
    const last = draft.ended ?? 1;
    const evidence: Evidence[] = [];
    for (
      let at = draft.detected;
      at >= last;
      at -= Math.max(1, Math.floor((draft.detected - last) / 14))
    ) {
      const share = Math.min(1, 0.62 + (draft.detected - at) * 0.08);
      evidence.push({
        window_end: ago(at),
        observed: draft.observed * share,
        expected_low: draft.usual?.[0] ?? null,
        expected_high: draft.usual?.[1] ?? null,
        score: draft.score ?? null,
        rows: draft.rows ?? [],
      });
    }
    const window = draft.unit === 'count' ? 15 : 5;
    detections.push({
      id: uuid(2, detections.length + 1),
      service_id: SERVICE_ID,
      service_name: 'Invoicing API',
      incident_id: draft.incident ?? null,
      type: draft.type,
      variant: draft.variant ?? '',
      subject: {
        kind,
        key: method ? `${method} ${key}` : key,
        endpoint_id: method ? endpointId(method, key) : null,
        label,
      },
      severity: draft.severity,
      status: draft.status ?? 'OPEN',
      resolution_reason: draft.status === 'RESOLVED' ? 'USER' : null,
      title: `${TITLES[draft.type]} on ${label} flagged for review`,
      metric: draft.metric,
      unit: draft.unit,
      observed_value: draft.observed,
      expected_low: draft.usual?.[0] ?? null,
      expected_high: draft.usual?.[1] ?? null,
      score: draft.score ?? null,
      threshold_value: draft.threshold,
      baseline_scope: draft.usual ? 'HOUR_OF_WEEK' : null,
      window_minutes: window,
      onset_at: ago(draft.onset),
      detected_at: ago(draft.detected),
      last_window_end: ago(last),
      ended_at: draft.ended === undefined ? null : ago(draft.ended),
      triaged_by: draft.status ? 'Demo analyst' : null,
      triaged_at: draft.status ? ago(Math.max(1, last - 20)) : null,
      triage_note:
        draft.status === 'RESOLVED' ? 'Index was missing after the migration. Added again.' : null,
      evidence,
    });
  };

  const rollup = (route: string, base: number) =>
    [4, 3, 2, 1].map((back) => ({
      minute: ago(back),
      requests: Math.round(base + noise(back + base) * 4),
      errors_5xx: Math.round(base * 0.44 + noise(back) * 3),
      p95_ms: Math.round(1700 + noise(back * 3) * 160),
      endpoint: route,
    }));
  const first = INCIDENT_ID;
  const latency = (
    route: string,
    method: string,
    onset: number,
    observed: number,
    usual: [number, number],
    severity: Severity,
  ) => {
    add({
      type: 'LATENCY_DRIFT',
      severity,
      subject: ['ENDPOINT', route, method],
      onset,
      detected: onset - 4,
      observed,
      usual,
      unit: 'ms',
      metric: 'p95_ms',
      score: 9.4 + onset / 10,
      threshold: 5,
      incident: first,
      rows: rollup(`${method} ${route}`, 24),
    });
  };
  const errors = (
    route: string,
    method: string,
    onset: number,
    observed: number,
    severity: Severity,
  ) => {
    add({
      type: 'ERROR_SPIKE',
      variant: '5xx',
      severity,
      subject: ['ENDPOINT', route, method],
      onset,
      detected: onset - 2,
      observed,
      usual: [0, 0.012],
      unit: 'ratio',
      metric: 'ratio_5xx',
      score: 21.7,
      threshold: 6,
      incident: first,
      rows: rollup(`${method} ${route}`, 24),
    });
  };
  latency('/customers/{id}', 'GET', OUTAGE_MINUTES, 1840, [84, 146], 'HIGH');
  latency('/invoices/{id}', 'GET', OUTAGE_MINUTES - 3, 1420, [96, 171], 'HIGH');
  latency('/payments', 'POST', OUTAGE_MINUTES - 4, 1610, [230, 390], 'HIGH');
  latency('/invoices', 'GET', OUTAGE_MINUTES - 5, 980, [140, 238], 'MEDIUM');
  errors('/customers/{id}', 'GET', OUTAGE_MINUTES - 11, 0.58, 'CRITICAL');
  errors('/invoices/{id}', 'GET', OUTAGE_MINUTES - 12, 0.41, 'HIGH');
  errors('/payments', 'POST', OUTAGE_MINUTES - 13, 0.52, 'CRITICAL');
  errors('/invoices', 'GET', OUTAGE_MINUTES - 13, 0.24, 'HIGH');
  add({
    type: 'DESTRUCTIVE_BURST',
    variant: 'delete',
    severity: 'CRITICAL',
    subject: ['CLIENT', '9f2c4b7a1d3e5f60'],
    onset: 341,
    detected: 338,
    ended: 331,
    observed: 184,
    usual: [0, 4],
    unit: 'requests',
    metric: 'deletes_5m',
    score: 38.2,
    threshold: 20,
    incident: uuid(3, 2),
    status: 'ACKNOWLEDGED',
    rows: [
      { endpoint: 'DELETE /invoices/{id}', deletes: 184, succeeded: 181, sensitive: true },
      { endpoint: 'GET /invoices', deletes: 0, succeeded: 12, sensitive: false },
    ],
  });
  add({
    type: 'NEW_ENDPOINT',
    severity: 'MEDIUM',
    subject: ['ENDPOINT', '/internal/export', 'GET'],
    onset: 2016,
    detected: 2009,
    ended: 1980,
    observed: 9,
    unit: 'requests',
    metric: 'requests_15m',
    threshold: 3,
    incident: uuid(3, 3),
    rows: [{ endpoint: 'GET /internal/export', requests: 9, unauthenticated_2xx: 9 }],
  });
  add({
    type: 'AUTH_FAILURE_BURST',
    severity: 'HIGH',
    subject: ['IP', '203.0.113.24'],
    onset: 1561,
    detected: 1558,
    ended: 1542,
    observed: 412,
    usual: [0, 3],
    unit: 'requests',
    metric: 'auth_failures_5m',
    threshold: 30,
    incident: uuid(3, 4),
    status: 'RESOLVED',
    rows: [{ ip: '203.0.113.24', requests: 425, failures: 412, endpoint: 'POST /auth/login' }],
  });
  add({
    type: 'BEHAVIOURAL_OUTLIER',
    severity: 'LOW',
    subject: ['CLIENT', '4be1a09c77d2f310'],
    onset: 2890,
    detected: 2885,
    ended: 2870,
    observed: 1.19,
    unit: 'score',
    metric: 'outlier_score',
    score: 1.19,
    threshold: 1.15,
    status: 'FALSE_POSITIVE',
    rows: [
      { feature: 'distinct_endpoints', value: 2.4, usual: 1.1 },
      { feature: 'write_ratio', value: 0.46, usual: 0.08 },
      { feature: 'error_ratio', value: 0.12, usual: 0.02 },
    ],
  });
  add({
    type: 'TRAFFIC_SPIKE',
    severity: 'LOW',
    subject: ['SERVICE', ''],
    onset: 4320,
    detected: 4314,
    ended: 4270,
    observed: 2610,
    usual: [560, 840],
    unit: 'requests',
    metric: 'requests_5m',
    score: 11.2,
    threshold: 6,
    status: 'RESOLVED',
    rows: [{ window: 'last 5 minutes', requests: 2610, median: 702 }],
  });

  const incidents = buildIncidents(detections, endpoints, ago);
  const healthy: Service['health'] = {
    state: 'OK',
    score: 47,
    label: 'UNHEALTHY',
    requests_per_minute: 149.4,
    error_ratio: 0.062,
    p95_ms: 1360,
  };
  const service = (index: number, name: string, change: Partial<Service>): Service => ({
    id: uuid(1, index),
    name,
    environment: 'production',
    public_ref: 'k3v9x2m7q4ab',
    created_at: ago(13 * 1440),
    first_event_at: ago(13 * 1440),
    last_event_at: new Date(now - 4000).toISOString(),
    learning: learned,
    health: healthy,
    open_detections: 0,
    active_incident_id: null,
    ...change,
  });

  return {
    tenant: { id: uuid(9, 1), name: 'Demo workspace', is_demo: true, created_at: ago(13 * 1440) },
    users: [
      user(1, 'Demo analyst', 'demo@example.com', 'ANALYST', ago(2)),
      user(2, 'Demo admin', 'admin@example.com', 'ADMIN', ago(130)),
      user(3, 'Demo viewer', 'viewer@example.com', 'VIEWER', null),
    ],
    services: [
      service(1, 'Invoicing API', { open_detections: 9, active_incident_id: INCIDENT_ID }),
      service(2, 'Partner gateway', {
        environment: 'staging',
        first_event_at: ago(610),
        learning: {
          complete: false,
          completed_at: null,
          first_event_at: ago(610),
          estimated_completion_at: ago(-830),
          requests_seen: 640,
          requests_needed: 1000,
        },
        health: {
          state: 'OK',
          score: 98,
          label: 'HEALTHY',
          requests_per_minute: 1.4,
          error_ratio: 0,
          p95_ms: 131,
        },
      }),
      service(3, 'Reporting API', {
        environment: 'development',
        first_event_at: null,
        last_event_at: null,
        learning: {
          complete: false,
          completed_at: null,
          first_event_at: null,
          estimated_completion_at: null,
          requests_seen: 0,
          requests_needed: 1000,
        },
        health: {
          state: 'WAITING_FOR_DATA',
          score: null,
          label: null,
          requests_per_minute: 0,
          error_ratio: null,
          p95_ms: null,
        },
      }),
    ],
    endpoints,
    detections,
    incidents,
    detectors: DETECTOR_DEFAULTS.map(([type, value, minimum, maximum, unit]) => ({
      type,
      state: type === 'CROSS_TENANT_ACCESS' ? 'NOT_CONFIGURED' : 'ACTIVE',
      unit,
      default_value: value,
      manual_value: type === 'AUTH_FAILURE_BURST' ? 40 : null,
      effective_value:
        type === 'AUTH_FAILURE_BURST' ? 40 : type === 'BEHAVIOURAL_OUTLIER' ? 1.21 : value,
      minimum,
      maximum,
      false_positive_count: type === 'BEHAVIOURAL_OUTLIER' ? 1 : 0,
    })),
    keys: {
      [SERVICE_ID]: [
        ingestKey(1, 'Production cluster', ago(9 * 1440), new Date(now - 4000).toISOString(), null),
        ingestKey(2, 'First key', ago(13 * 1440), ago(9 * 1440), ago(9 * 1440 - 30)),
      ],
    },
    recommendations: buildRecommendations(endpoints, ago),
    scenarios: SCENARIOS,
    runs: [
      buildRun(
        1,
        'slow_dependency_outage',
        'COMPLETED',
        ago(OUTAGE_MINUTES),
        ago(OUTAGE_MINUTES - 12),
      ),
      buildRun(2, 'bulk_deletion', 'COMPLETED', ago(341), ago(335)),
    ],
  };
}

const TITLES: Record<DetectorType, string> = {
  TRAFFIC_SPIKE: 'More traffic than usual',
  TRAFFIC_DROP: 'Less traffic than usual',
  ERROR_SPIKE: 'More server errors than usual',
  LATENCY_DRIFT: 'Slower responses than usual',
  AUTH_FAILURE_BURST: 'Many failed sign in attempts',
  DESTRUCTIVE_BURST: 'Unusually many deletions',
  CROSS_TENANT_ACCESS: 'Access to many owners',
  ENUMERATION: 'Many consecutive identifiers',
  UNAUTHENTICATED_SUCCESS: 'Answers without credentials',
  NEW_ENDPOINT: 'New endpoint',
  QUIET_ENDPOINT: 'Traffic after a long silence',
  BEHAVIOURAL_OUTLIER: 'Unusual mix of requests',
};

function user(
  index: number,
  display_name: string,
  email: string,
  role: Role,
  last_login_at: string | null,
): User {
  return {
    id: uuid(8, index),
    display_name,
    email,
    role,
    is_active: true,
    created_at: new Date(Date.now() - 13 * DAY).toISOString(),
    last_login_at,
  };
}

export function ingestKey(
  index: number,
  name: string,
  created_at: string,
  last_used_at: string | null,
  revoked_at: string | null,
): IngestKey {
  return {
    id: uuid(7, index),
    name,
    display_prefix: 'agk_k3v9x2m7q4ab_Xy7p',
    created_at,
    last_used_at,
    revoked_at,
  };
}

export function buildRun(
  index: number,
  scenario: Scenario['name'],
  state: ScenarioRun['state'],
  started_at: string,
  ends_at: string,
): ScenarioRun {
  const labels: Record<string, ScenarioRun['expected']> = {
    slow_dependency_outage: [
      ['GET', '/customers/{id}'],
      ['GET', '/invoices/{id}'],
      ['POST', '/payments'],
      ['GET', '/invoices'],
    ].flatMap(([method, route]) =>
      (['LATENCY_DRIFT', 'ERROR_SPIKE'] as const).map((type) => ({
        type,
        variant: type === 'ERROR_SPIKE' ? '5xx' : '',
        subject_kind: 'ENDPOINT' as const,
        subject: `${method} ${route}`,
      })),
    ),
  };
  const types = SCENARIOS.find((item) => item.name === scenario)?.expected_types ?? [];
  return {
    id: uuid(6, index),
    scenario,
    seed: 4711 + index,
    service_id: SERVICE_ID,
    state,
    started_at,
    ends_at,
    expected:
      labels[scenario] ??
      types.map((type) => ({
        type,
        variant: type === 'DESTRUCTIVE_BURST' ? 'delete' : type === 'ERROR_SPIKE' ? '5xx' : '',
        subject_kind: 'CLIENT' as const,
        subject: '9f2c4b7a1d3e5f60',
      })),
  };
}

function buildIncidents(
  detections: DetectionDetail[],
  endpoints: Endpoint[],
  ago: (minutes: number) => string,
): IncidentDetail[] {
  const of = (id: string) =>
    detections
      .filter((item) => item.incident_id === id)
      .sort((a, b) => a.onset_at.localeCompare(b.onset_at));
  const customers = endpoints.find((item) => item.route === '/customers/{id}');
  const outage = of(INCIDENT_ID);
  const at = (minutes: number) => ago(OUTAGE_MINUTES - minutes);
  const entry = (
    index: number,
    minutes: number,
    kind: TimelineEntry['kind'],
    title: string,
    detail: string,
    detection?: Detection,
  ): TimelineEntry => ({
    id: `t${index}`,
    at: at(minutes),
    kind,
    title,
    detail,
    detection_id: detection?.id ?? null,
    endpoint_id: detection?.subject.endpoint_id ?? null,
    severity: detection?.severity ?? null,
  });
  const timeline = [
    entry(
      0,
      -4,
      'TRAFFIC_CHANGE',
      'Traffic rose to 1.7 times the usual level',
      '1,190 requests in 5 minutes, usually 560 to 840.',
    ),
    entry(
      1,
      0,
      'FIRST_DEGRADATION',
      'GET /customers/{id} became slow',
      'p95 rose from 112 ms to 1.84 s.',
      outage[0],
    ),
    entry(
      2,
      3,
      'DEGRADATION',
      'GET /invoices/{id} followed after 3 min',
      'p95 rose from 131 ms to 1.42 s.',
      outage[1],
    ),
    entry(
      3,
      4,
      'DEGRADATION',
      'POST /payments followed after 4 min',
      'p95 rose from 305 ms to 1.61 s.',
      outage[2],
    ),
    entry(
      4,
      5,
      'DEGRADATION',
      'GET /invoices followed after 5 min',
      'p95 rose from 184 ms to 0.98 s.',
      outage[3],
    ),
    entry(
      5,
      11,
      'DETECTION',
      'Server errors on GET /customers/{id} flagged for review',
      '58% of requests failed.',
      outage[4],
    ),
    entry(
      6,
      12,
      'DETECTION',
      'Server errors on GET /invoices/{id} flagged for review',
      '41% of requests failed.',
      outage[5],
    ),
    entry(
      7,
      13,
      'DETECTION',
      'Server errors on POST /payments flagged for review',
      '52% of requests failed.',
      outage[6],
    ),
    entry(
      8,
      13,
      'DETECTION',
      'Server errors on GET /invoices flagged for review',
      '24% of requests failed.',
      outage[7],
    ),
  ];

  const summary = (
    index: number,
    change: Partial<Incident> &
      Pick<Incident, 'title' | 'severity' | 'started_at' | 'last_activity_at'>,
  ): Incident => {
    const id = uuid(3, index);
    return {
      id,
      number: 18 - index,
      service_id: SERVICE_ID,
      service_name: 'Invoicing API',
      state: 'CLOSED',
      closed_at: change.last_activity_at,
      detection_count: Math.max(1, of(id).length),
      first_degraded_endpoint: null,
      has_report: false,
      ...change,
    };
  };
  const single = (incident: Incident): IncidentDetail => {
    const items = of(incident.id);
    return {
      ...incident,
      detections: items,
      report: null,
      timeline: [
        ...items.map((item, index) => ({
          id: `d${index}`,
          at: item.onset_at,
          kind: 'DETECTION' as const,
          title: item.title,
          detail: 'No notable change in traffic came before.',
          detection_id: item.id,
          endpoint_id: item.subject.endpoint_id,
          severity: item.severity,
        })),
        {
          id: 'closed',
          at: incident.closed_at ?? incident.last_activity_at,
          kind: 'CLOSED' as const,
          title: 'Incident closed',
          detail: 'No activity for 15 minutes.',
          detection_id: null,
          endpoint_id: null,
          severity: null,
        },
      ],
    };
  };

  return [
    {
      ...summary(1, {
        title: 'Slower responses on GET /customers/{id} flagged for review and 7 more',
        severity: 'CRITICAL',
        started_at: at(0),
        last_activity_at: ago(1),
        state: 'ACTIVE',
        closed_at: null,
        has_report: true,
        first_degraded_endpoint: customers
          ? { endpoint_id: customers.id, method: customers.method, route: customers.route }
          : null,
      }),
      timeline,
      detections: outage,
      report: buildReport(outage, at),
    },
    single(
      summary(2, {
        title: 'Unusually many deletions by client 9f2c4b7a1d3e5f60 flagged for review',
        severity: 'CRITICAL',
        started_at: ago(341),
        last_activity_at: ago(331),
        closed_at: ago(316),
      }),
    ),
    single(
      summary(3, {
        title: 'New endpoint GET /internal/export flagged for review',
        severity: 'MEDIUM',
        started_at: ago(2016),
        last_activity_at: ago(1980),
        closed_at: ago(1965),
      }),
    ),
    single(
      summary(4, {
        title: 'Many failed sign in attempts from 203.0.113.24 flagged for review',
        severity: 'HIGH',
        started_at: ago(1561),
        last_activity_at: ago(1542),
        closed_at: ago(1527),
      }),
    ),
  ].sort((a, b) => b.started_at.localeCompare(a.started_at));
}

export function buildReport(detections: Detection[], at: (minutes: number) => string): Report {
  const evidence: Report['evidence'] = [
    {
      id: 'E1',
      at: at(-4),
      kind: 'TRAFFIC_CHANGE',
      subject: 'Whole service',
      metric: 'requests_5m',
      observed: 1190,
      expected_low: 560,
      expected_high: 840,
      unit: 'requests',
      text: 'Requests of the service in 5 minutes',
    },
    ...detections.map((item, index) => ({
      id: `E${index + 2}`,
      at: item.onset_at,
      kind: item.type,
      subject: item.subject.label,
      metric: item.metric,
      observed: item.observed_value,
      expected_low: item.expected_low,
      expected_high: item.expected_high,
      unit: item.unit,
      text: item.title,
    })),
  ];
  return {
    id: uuid(5, 1),
    incident_id: INCIDENT_ID,
    source: 'TEMPLATE',
    fallback_reason: 'NOT_CONFIGURED',
    provider: null,
    model: null,
    generated_at: at(18),
    outdated: false,
    evidence,
    content: {
      summary:
        'GET /customers/{id} became slow first. Three other endpoints followed within 5 minutes, and all four then answered with server errors. This order points to a shared dependency behind the first endpoint.',
      what_happened: [
        {
          text: 'Traffic rose to 1.7 times the usual level 4 minutes before the first endpoint slowed down.',
          evidence_ids: ['E1'],
        },
        {
          text: 'GET /customers/{id} was the first endpoint to degrade.',
          evidence_ids: ['E2'],
        },
        {
          text: 'GET /invoices/{id} and POST /payments followed after 3 and 4 minutes.',
          evidence_ids: ['E3', 'E4'],
        },
      ],
      evidence_shows: [
        {
          text: 'Slow responses came before the errors on every affected endpoint.',
          evidence_ids: ['E2', 'E6'],
        },
      ],
      likely_causes: [
        {
          rank: 1,
          cause: 'A dependency of GET /customers/{id} became slow and callers were affected',
          reasoning: 'Latency rose there first, and the other endpoints followed with a delay.',
          confidence: 'MEDIUM',
          evidence_ids: ['E2', 'E3'],
        },
        {
          rank: 2,
          cause: 'Load above the usual level exhausted capacity',
          reasoning: 'Traffic was higher than usual before the first endpoint slowed down.',
          confidence: 'MEDIUM',
          evidence_ids: ['E1'],
        },
      ],
      next_checks: [
        'Check the response time of the database and services that GET /customers/{id} calls.',
        'Compare the start of the slowdown with recent releases and configuration changes.',
        'Look at connection pools and timeouts of the callers.',
      ],
    },
  };
}

function buildRecommendations(
  endpoints: Endpoint[],
  ago: (minutes: number) => string,
): Recommendation[] {
  const make = (
    index: number,
    subject: Recommendation['subject'],
    p50: number,
    p995: number,
    max: number,
    samples: number,
    affected: number,
  ): Recommendation => {
    const raw = Math.ceil(p995 * 1.5);
    const limit = Math.max(10, Math.ceil(raw / (raw <= 100 ? 10 : 50)) * (raw <= 100 ? 10 : 50));
    return {
      id: uuid(4, index),
      subject,
      limit_per_minute: limit,
      burst: Math.max(5, Math.ceil(limit / 4)),
      p50_per_minute: p50,
      p995_per_minute: p995,
      max_per_minute: max,
      headroom: 1.5,
      client_minutes: samples,
      distinct_clients: subject.kind === 'CLIENT' ? 1 : 24,
      days_covered: samples > 5000 ? 13 : 4,
      affected_client_minutes: affected,
      confidence: samples > 5000 ? 'HIGH' : 'MEDIUM',
      explanation: `99.5% of client minutes had at most ${p995} requests. With 50% headroom the limit is ${limit} per minute.`,
      explanation_source: 'TEMPLATE',
      computed_at: ago(300),
    };
  };
  const forEndpoint = (
    index: number,
    id: number,
    ...figures: [number, number, number, number, number]
  ) => {
    const item = endpoints[id - 1];
    const label = item ? `${item.method} ${item.route}` : '';
    return make(index, { kind: 'ENDPOINT', key: label, endpoint_id: id, label }, ...figures);
  };
  const forClient = (
    index: number,
    key: string,
    ...figures: [number, number, number, number, number]
  ) => make(index, { kind: 'CLIENT', key, endpoint_id: null, label: key }, ...figures);
  return [
    forEndpoint(1, 1, 6, 96, 212, 68210, 41),
    forEndpoint(2, 2, 4, 42, 58, 51877, 0),
    forEndpoint(3, 3, 3, 38, 71, 42140, 6),
    forEndpoint(4, 4, 1, 9, 131, 21960, 38),
    forEndpoint(5, 6, 1, 12, 17, 12780, 0),
    forEndpoint(6, 12, 1, 6, 62, 1420, 4),
    forClient(7, '9f2c4b7a1d3e5f60', 9, 64, 88, 16220, 0),
    forClient(8, '4be1a09c77d2f310', 7, 31, 45, 9140, 0),
  ];
}

/** Traffic for any period. Without `calm` it has the outage of the main service near the end. */
export function buildPoints(
  from: number,
  to: number,
  stepSeconds: number,
  now: number,
  share = 1,
  calm = false,
): MetricPoint[] {
  const step = stepSeconds * 1000;
  const onset = Math.floor(now / MINUTE) * MINUTE - OUTAGE_MINUTES * MINUTE;
  const points: MetricPoint[] = [];
  for (let at = Math.floor(from / step) * step; at < to; at += step) {
    const minutes = stepSeconds / 60;
    const dayShare = ((at / HOUR) % 24) / 24;
    const wave = 1 + 0.32 * Math.sin((dayShare - 0.3) * 2 * Math.PI);
    const since = calm ? -Infinity : (at - onset) / MINUTE;
    const slow = Math.min(1, Math.max(0, since / 5));
    const failing = Math.min(1, Math.max(0, (since - 9) / 4));
    const surge = since > -5 && since < 14 ? 1.45 : 1;
    const wobble = noise(at / step) * (stepSeconds > 300 ? 0.03 : 0.075);
    const requests = Math.round(148 * share * minutes * wave * surge * (1 + wobble));
    const count5xx = Math.round(requests * (0.004 + failing * 0.31 * (1 + wobble)));
    const count4xx = Math.round(requests * (0.021 + noise(at / step + 7) * 0.008));
    // One gap of the platform itself, seven hours ago.
    const covered = Math.abs(at - (now - 7 * HOUR)) > 14 * MINUTE || stepSeconds > 900;
    const p50 = 58 * (1 + wobble) * (1 + slow * 2.1);
    points.push({
      ts: new Date(at).toISOString(),
      covered,
      request_count: covered ? requests : 0,
      count_2xx: covered ? requests - count5xx - count4xx : 0,
      count_3xx: 0,
      count_4xx: covered ? count4xx : 0,
      count_5xx: covered ? count5xx : 0,
      auth_failure_count: covered ? Math.round(count4xx / 3) : 0,
      p50_ms: covered ? p50 : null,
      p95_ms: covered ? 168 * (1 + wobble * 1.6) * (1 + slow * 6.8) : null,
      p99_ms: covered ? 342 * (1 + wobble * 2.4) * (1 + slow * 6.1) : null,
    });
  }
  return points;
}

export function buildHealth(service: Service, now = Date.now()): ServiceHealth {
  const end = Math.floor(now / MINUTE) * MINUTE;
  const main = service.id === SERVICE_ID;
  const affected: Record<string, [number, number]> = {
    'GET /customers/{id}': [0.58, 14],
    'GET /invoices/{id}': [0.41, 9],
    'POST /payments': [0.52, 5],
    'GET /invoices': [0.24, 5],
  };
  return {
    service_id: service.id,
    window_start: new Date(end - 5 * MINUTE).toISOString(),
    window_end: new Date(end).toISOString(),
    summary: service.health,
    latency: main
      ? { p50_ms: 181, p95_ms: 1360, p99_ms: 2440 }
      : { p50_ms: 44, p95_ms: service.health.p95_ms, p99_ms: 190 },
    penalties: main
      ? { errors: 11, latency: 22, incident: 20 }
      : { errors: 0, latency: 2, incident: 0 },
    learning: service.learning,
    endpoints: main
      ? ROUTES.filter(([, , rate]) => rate >= 1).map(([method, route, rate, base], index) => {
          const [ratio, factor] = affected[`${method} ${route}`] ?? [0, 1];
          return {
            endpoint_id: index + 1,
            method,
            route,
            requests_per_minute: rate,
            error_ratio: ratio,
            latency: {
              p50_ms: base * Math.max(1, factor * 0.55),
              p95_ms: base * 2.1 * Math.max(1, factor),
              p99_ms: base * 3.4 * Math.max(1, factor * 1.1),
            },
          };
        })
      : [],
  };
}
