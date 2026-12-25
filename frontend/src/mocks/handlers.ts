import { http, HttpResponse, type HttpHandler } from 'msw';
import { API_BASE, API_URL } from '../api/session';
import type { AuthSession, DetectionStatus, Problem, Role, Service, User } from '../api/types';
import { can, nextStatuses, type Permission } from '../lib/permissions';
import {
  buildHealth,
  buildPoints,
  buildRun,
  createWorld,
  ingestKey,
  LEARNING_SERVICE_ID,
  SERVICE_ID,
  uuid,
  type World,
} from './world';

/** Made up, and never valid anywhere. */
export const MOCK_KEY = 'agk_k3v9x2m7q4ab_Xy7pQ2mZ8vR4tN6wB1cD3fG5hJ7kL9sA0eU2iO4yT6r';

const url = (path: string) => `${API_BASE}${path}`;

export function problem(status: number, code: Problem['code'], detail: string, field?: string) {
  const body: Problem = {
    type: `https://api-guardian.dev/problems/${code}`,
    title: code,
    status,
    code,
    detail,
    ...(field ? { errors: [{ field, message: detail }] } : {}),
  };
  return HttpResponse.json(body, {
    status,
    headers: { 'Content-Type': 'application/problem+json' },
  });
}

const notFound = () => problem(404, 'not-found', 'Not found.');

function paginate<T>(items: T[], request: Request) {
  const query = new URL(request.url).searchParams;
  const page = Number(query.get('page') ?? 1);
  const size = Number(query.get('page_size') ?? 20);
  return {
    page,
    page_size: size,
    total: items.length,
    items: items.slice((page - 1) * size, page * size),
  };
}

const TOKEN = /^Bearer mock\.(.+)$/;

function authSession(world: World, user: User): AuthSession {
  return {
    access_token: `mock.${user.email}`,
    token_type: 'Bearer',
    expires_in: 900,
    refresh_token: `mock-refresh-token.${user.email}`,
    user,
    tenant: world.tenant,
  };
}

/** Handlers for every operation of the contract that the interface uses. */
export function createHandlers(world: World = createWorld()): HttpHandler[] {
  const userOf = (request: Request) => {
    const email = TOKEN.exec(request.headers.get('Authorization') ?? '')?.[1];
    return world.users.find((user) => user.email === email && user.is_active);
  };
  /** Answers 401 or 403 when the caller may not do this, and nothing when they may. */
  const refuse = (request: Request, permission?: Permission) => {
    const user = userOf(request);
    if (!user) return problem(401, 'invalid-token', 'The access token is not valid.');
    if (permission && !can(user.role, permission)) {
      return problem(403, 'forbidden', 'Your role does not allow this.');
    }
    return undefined;
  };
  const service = (id: unknown) => world.services.find((item) => item.id === id);

  return [
    http.get(`${API_URL}/health`, () =>
      HttpResponse.json({
        status: 'ok',
        version: '1.0.0',
        database: 'up',
        redis: 'up',
        queue_length: 0,
        last_worker_tick_at: new Date().toISOString(),
      }),
    ),

    http.post(url('/auth/login'), async ({ request }) => {
      const { email } = (await request.json()) as { email: string };
      const user = world.users.find((item) => item.email === email.toLowerCase());
      if (!user) {
        return problem(401, 'invalid-credentials', 'The email address or password is not correct.');
      }
      return HttpResponse.json(authSession(world, user));
    }),
    http.post(url('/auth/signup'), async ({ request }) => {
      const body = (await request.json()) as {
        email: string;
        display_name: string;
        tenant_name: string;
      };
      if (world.users.some((user) => user.email === body.email.toLowerCase())) {
        return problem(409, 'conflict', 'This email address is already in use.');
      }
      const user = newUser(world, body.email, body.display_name, 'ADMIN');
      world.users = [user];
      world.services = [];
      world.detections = [];
      world.incidents = [];
      world.tenant = { ...world.tenant, name: body.tenant_name, is_demo: false };
      return HttpResponse.json(authSession(world, user), { status: 201 });
    }),
    http.post(url('/auth/refresh'), async ({ request }) => {
      const { refresh_token } = (await request.json()) as { refresh_token: string };
      const user = world.users.find((item) => refresh_token === `mock-refresh-token.${item.email}`);
      if (!user) return problem(401, 'invalid-token', 'The session has ended.');
      return HttpResponse.json(authSession(world, user));
    }),
    http.post(url('/auth/logout'), () => new HttpResponse(null, { status: 204 })),

    http.patch(url('/tenant'), async ({ request }) => {
      const refused = refuse(request, 'administer');
      if (refused) return refused;
      world.tenant = { ...world.tenant, ...((await request.json()) as { name: string }) };
      return HttpResponse.json(world.tenant);
    }),
    http.get(
      url('/users'),
      ({ request }) =>
        refuse(request, 'administer') ?? HttpResponse.json(paginate(world.users, request)),
    ),
    http.post(url('/users'), async ({ request }) => {
      const refused = refuse(request, 'administer');
      if (refused) return refused;
      const body = (await request.json()) as { email: string; display_name: string; role: Role };
      const user = newUser(world, body.email, body.display_name, body.role);
      world.users.push(user);
      return HttpResponse.json(user, { status: 201 });
    }),
    http.patch(url('/users/:id'), async ({ request, params }) => {
      const refused = refuse(request, 'administer');
      if (refused) return refused;
      const user = world.users.find((item) => item.id === params.id);
      if (!user) return notFound();
      const change = (await request.json()) as Partial<User>;
      const admins = world.users.filter((item) => item.role === 'ADMIN' && item.is_active);
      const loses = (change.role && change.role !== 'ADMIN') || change.is_active === false;
      if (loses && admins.length === 1 && admins[0] === user) {
        return problem(409, 'last-admin', 'A workspace needs at least one active admin.');
      }
      Object.assign(user, change);
      return HttpResponse.json(user);
    }),
    http.delete(url('/users/:id'), ({ request, params }) => {
      const refused = refuse(request, 'administer');
      if (refused) return refused;
      world.users = world.users.filter((item) => item.id !== params.id);
      return new HttpResponse(null, { status: 204 });
    }),

    http.get(
      url('/services'),
      ({ request }) => refuse(request) ?? HttpResponse.json(paginate(world.services, request)),
    ),
    http.post(url('/services'), async ({ request }) => {
      const refused = refuse(request, 'administer');
      if (refused) return refused;
      const body = (await request.json()) as Pick<Service, 'name' | 'environment'>;
      if (world.services.some((item) => item.name === body.name)) {
        return problem(409, 'conflict', 'A service with this name exists already.');
      }
      const created = newService(world, body);
      world.services.push(created);
      return HttpResponse.json(created, { status: 201 });
    }),
    http.get(url('/services/:id'), ({ request, params }) => {
      const refused = refuse(request);
      if (refused) return refused;
      const found = service(params.id);
      return found ? HttpResponse.json(found) : notFound();
    }),
    http.patch(url('/services/:id'), async ({ request, params }) => {
      const refused = refuse(request, 'administer');
      if (refused) return refused;
      const found = service(params.id);
      if (!found) return notFound();
      Object.assign(found, await request.json());
      return HttpResponse.json(found);
    }),
    http.delete(url('/services/:id'), ({ request, params }) => {
      const refused = refuse(request, 'administer');
      if (refused) return refused;
      world.services = world.services.filter((item) => item.id !== params.id);
      return new HttpResponse(null, { status: 204 });
    }),

    http.get(
      url('/services/:id/keys'),
      ({ request, params }) =>
        refuse(request) ??
        HttpResponse.json(paginate(world.keys[String(params.id)] ?? [], request)),
    ),
    http.post(url('/services/:id/keys'), async ({ request, params }) => {
      const refused = refuse(request, 'administer');
      if (refused) return refused;
      const { name } = (await request.json()) as { name: string };
      const list = (world.keys[String(params.id)] ??= []);
      const created = ingestKey(list.length + 10, name, new Date().toISOString(), null, null);
      list.unshift(created);
      return HttpResponse.json({ ...created, key: MOCK_KEY }, { status: 201 });
    }),
    http.delete(url('/services/:id/keys/:key'), ({ request, params }) => {
      const refused = refuse(request, 'administer');
      if (refused) return refused;
      const found = world.keys[String(params.id)]?.find((item) => item.id === params.key);
      if (found) found.revoked_at = new Date().toISOString();
      return new HttpResponse(null, { status: 204 });
    }),

    http.get(url('/services/:id/health'), ({ request, params }) => {
      const refused = refuse(request);
      if (refused) return refused;
      const found = service(params.id);
      return found ? HttpResponse.json(buildHealth(found)) : notFound();
    }),
    http.get(url('/services/:id/metrics'), ({ request, params }) => {
      const refused = refuse(request);
      if (refused) return refused;
      const query = new URL(request.url).searchParams;
      const now = Date.now();
      const from = Date.parse(query.get('from') ?? '') || now - 3_600_000;
      const step = Number(query.get('step') ?? 60);
      const endpoint = Number(query.get('endpoint')) || null;
      const share = endpoint ? 0.2 : params.id === LEARNING_SERVICE_ID ? 0.01 : 1;
      return HttpResponse.json({
        service_id: params.id,
        endpoint_id: endpoint,
        from: new Date(from).toISOString(),
        to: new Date(now).toISOString(),
        step,
        points: service(params.id)?.first_event_at
          ? buildPoints(from, now, step, now, share, params.id !== SERVICE_ID)
          : [],
      });
    }),
    http.get(url('/services/:id/stream'), ({ request }) => refuse(request) ?? mockStream(request)),

    http.get(url('/services/:id/endpoints'), ({ request, params }) => {
      const refused = refuse(request);
      if (refused) return refused;
      const query = new URL(request.url).searchParams;
      const flag = query.get('flag');
      const items = world.endpoints.filter(
        (item) =>
          item.service_id === params.id &&
          item.route.toLowerCase().includes((query.get('q') ?? '').toLowerCase()) &&
          (!query.get('method') || item.method === query.get('method')) &&
          (!flag ||
            {
              exposed: item.is_exposed,
              new: item.is_new,
              quiet: item.is_quiet,
              sensitive: item.is_sensitive,
              undocumented: !item.is_documented,
            }[flag]),
      );
      if (query.get('sort') === '-requests_24h') {
        items.sort((a, b) => b.requests_24h - a.requests_24h);
      } else if (query.get('sort') === '-last_seen_at') {
        items.sort((a, b) => b.last_seen_at.localeCompare(a.last_seen_at));
      } else {
        items.sort((a, b) => a.route.localeCompare(b.route));
      }
      return HttpResponse.json(paginate(items, request));
    }),
    http.patch(url('/endpoints/:id'), async ({ request, params }) => {
      const refused = refuse(request, 'triage');
      if (refused) return refused;
      const found = world.endpoints.find((item) => item.id === Number(params.id));
      if (!found) return notFound();
      Object.assign(found, await request.json());
      if (found.is_public) found.is_exposed = false;
      return HttpResponse.json(found);
    }),

    http.get(url('/detections'), ({ request }) => {
      const refused = refuse(request);
      if (refused) return refused;
      const query = new URL(request.url).searchParams;
      const matches = (name: string, value: string) =>
        !query.has(name) || query.getAll(name).includes(value);
      const from = query.get('from');
      const items = world.detections
        .filter(
          (item) =>
            matches('service_id', item.service_id) &&
            matches('type', item.type) &&
            matches('severity', item.severity) &&
            matches('status', item.status) &&
            matches('incident_id', item.incident_id ?? '') &&
            matches('endpoint_id', String(item.subject.endpoint_id)) &&
            (!from || item.detected_at >= from),
        )
        .sort((a, b) => b.detected_at.localeCompare(a.detected_at));
      return HttpResponse.json(paginate(items, request));
    }),
    http.get(url('/detections/:id'), ({ request, params }) => {
      const refused = refuse(request);
      if (refused) return refused;
      const found = world.detections.find((item) => item.id === params.id);
      return found ? HttpResponse.json(found) : notFound();
    }),
    http.patch(url('/detections/:id'), async ({ request, params }) => {
      const refused = refuse(request, 'triage');
      if (refused) return refused;
      const found = world.detections.find((item) => item.id === params.id);
      if (!found) return notFound();
      const body = (await request.json()) as { status: DetectionStatus; note?: string | null };
      if (body.status !== found.status && !nextStatuses(found.status).includes(body.status)) {
        return problem(409, 'invalid-transition', 'This change of status is not possible.');
      }
      Object.assign(found, {
        status: body.status,
        triage_note: body.note ?? null,
        triaged_by: userOf(request)?.display_name ?? null,
        triaged_at: new Date().toISOString(),
      });
      const detector = world.detectors.find((item) => item.type === found.type);
      if (detector) {
        detector.false_positive_count = world.detections.filter(
          (item) => item.type === found.type && item.status === 'FALSE_POSITIVE',
        ).length;
        const step = found.type === 'BEHAVIOURAL_OUTLIER' ? 1.05 : 1.25;
        const base = detector.manual_value ?? detector.default_value;
        detector.effective_value = Math.min(
          detector.maximum,
          base * step ** detector.false_positive_count,
        );
      }
      return HttpResponse.json({ detection: found, detector });
    }),
    http.get(
      url('/services/:id/detectors'),
      ({ request }) => refuse(request) ?? HttpResponse.json({ items: world.detectors }),
    ),
    http.patch(url('/services/:id/detectors/:type'), async ({ request, params }) => {
      const refused = refuse(request, 'triage');
      if (refused) return refused;
      const found = world.detectors.find((item) => item.type === params.type);
      if (!found) return notFound();
      const { manual_value: value } = (await request.json()) as { manual_value: number | null };
      if (value !== null && (value < found.minimum || value > found.maximum)) {
        return problem(422, 'validation-error', 'must be within the limits', 'manual_value');
      }
      found.manual_value = value;
      found.effective_value = value ?? found.default_value;
      found.false_positive_count = 0;
      return HttpResponse.json(found);
    }),

    http.get(url('/incidents'), ({ request }) => {
      const refused = refuse(request);
      if (refused) return refused;
      const query = new URL(request.url).searchParams;
      const matches = (name: string, value: string) =>
        !query.has(name) || query.getAll(name).includes(value);
      const items = world.incidents.filter(
        (item) =>
          matches('service_id', item.service_id) &&
          matches('state', item.state) &&
          matches('severity', item.severity),
      );
      return HttpResponse.json(paginate(items, request));
    }),
    http.get(url('/incidents/:id'), ({ request, params }) => {
      const refused = refuse(request);
      if (refused) return refused;
      const found = world.incidents.find((item) => item.id === params.id);
      return found ? HttpResponse.json(found) : notFound();
    }),
    http.post(url('/incidents/:id/report'), ({ request, params }) => {
      const refused = refuse(request, 'triage');
      if (refused) return refused;
      const found = world.incidents.find((item) => item.id === params.id);
      const template = world.incidents.find((item) => item.report)?.report;
      if (!found || !template) return notFound();
      found.report = {
        ...template,
        incident_id: found.id,
        generated_at: new Date().toISOString(),
        outdated: false,
      };
      found.has_report = true;
      return HttpResponse.json(found.report);
    }),

    http.get(url('/services/:id/recommendations'), ({ request, params }) => {
      const refused = refuse(request);
      if (refused) return refused;
      const kind = new URL(request.url).searchParams.get('subject_kind');
      const main = params.id === SERVICE_ID;
      const items = main ? world.recommendations.filter((item) => item.subject.kind === kind) : [];
      const small = world.endpoints.filter((item) => item.requests_24h < 1000);
      return HttpResponse.json({
        ...paginate(items, request),
        insufficient_data: main
          ? small.map(({ id, method, route }) => ({ endpoint_id: id, method, route }))
          : [],
      });
    }),

    http.get(url('/simulator/scenarios'), ({ request }) => {
      if (!world.tenant.is_demo) return problem(403, 'demo-only', 'Only in the demo workspace.');
      return refuse(request) ?? HttpResponse.json({ items: world.scenarios });
    }),
    http.get(
      url('/simulator/runs'),
      ({ request }) => refuse(request) ?? HttpResponse.json(paginate(world.runs, request)),
    ),
    http.post(url('/simulator/scenarios/:name/run'), ({ request, params }) => {
      const refused = refuse(request, 'triage');
      if (refused) return refused;
      if (world.runs.some((run) => run.state === 'RUNNING')) {
        return problem(409, 'scenario-running', 'Another scenario is still running.');
      }
      const scenario = world.scenarios.find((item) => item.name === params.name);
      if (!scenario) return notFound();
      const now = Date.now();
      const run = buildRun(
        world.runs.length + 1,
        scenario.name,
        'RUNNING',
        new Date(now).toISOString(),
        new Date(now + scenario.duration_minutes * 60_000).toISOString(),
      );
      world.runs.unshift(run);
      return HttpResponse.json(run, { status: 202 });
    }),
    http.delete(url('/simulator/runs/:id'), ({ request, params }) => {
      const refused = refuse(request, 'triage');
      if (refused) return refused;
      const found = world.runs.find((run) => run.id === params.id);
      if (!found) return notFound();
      if (found.state === 'RUNNING') found.state = 'CANCELLED';
      return new HttpResponse(null, { status: 204 });
    }),
  ];
}

function newUser(world: World, email: string, display_name: string, role: Role): User {
  return {
    id: uuid(8, world.users.length + 1),
    email: email.toLowerCase(),
    display_name,
    role,
    is_active: true,
    created_at: new Date().toISOString(),
    last_login_at: null,
  };
}

function newService(world: World, body: Pick<Service, 'name' | 'environment'>): Service {
  return {
    ...body,
    id: uuid(1, world.services.length + 10),
    public_ref: 'n8w2s5r1v7c3',
    created_at: new Date().toISOString(),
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
    open_detections: 0,
    active_incident_id: null,
  };
}

/** A stream that reports the running minute every five seconds. */
function mockStream(request: Request) {
  const encoder = new TextEncoder();
  let timer: ReturnType<typeof setInterval> | undefined;
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      const stop = () => {
        clearInterval(timer);
      };
      const send = () => {
        const now = Date.now();
        const point = buildPoints(now, now + 1, 60, now)[0];
        if (!point) return;
        const data = {
          minute: point.ts,
          request_count: Math.round(point.request_count * ((now % 60_000) / 60_000)),
          error_count: Math.round(point.count_5xx * ((now % 60_000) / 60_000)),
          count_4xx: Math.round(point.count_4xx * ((now % 60_000) / 60_000)),
          p50_ms: point.p50_ms,
          p95_ms: point.p95_ms,
          p99_ms: point.p99_ms,
        };
        controller.enqueue(
          encoder.encode(`id: ${now}-0\nevent: metrics\ndata: ${JSON.stringify(data)}\n\n`),
        );
      };
      controller.enqueue(encoder.encode('retry: 3000\n\n: ping\n\n'));
      timer = setInterval(send, 5000);
      request.signal.addEventListener('abort', stop);
    },
    cancel() {
      clearInterval(timer);
    },
  });
  return new HttpResponse(stream, { headers: { 'Content-Type': 'text/event-stream' } });
}
