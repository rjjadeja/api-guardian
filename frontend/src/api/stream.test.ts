import { http, HttpResponse } from 'msw';
import { beforeEach, expect, it, vi } from 'vitest';
import { server } from '../mocks/server';
import { createWorld } from '../mocks/world';
import { signIn } from '../test/render';
import { API_BASE } from './session';
import type { ServerEvent } from './sse';
import { reconnectDelay, runStream, type StreamState } from './stream';

const URL_PATTERN = `${API_BASE}/services/:id/stream`;
type Reply = (request: Request) => Response;
const events = (text: string) => () =>
  new HttpResponse(text, { headers: { 'Content-Type': 'text/event-stream' } });

beforeEach(() => {
  signIn(createWorld(), 'ANALYST');
});

/** Answers each connection with the next reply and stops after the last one. */
async function connect(replies: Reply[]) {
  const controller = new AbortController();
  const requests: Request[] = [];
  const seen: ServerEvent[] = [];
  const states: StreamState[] = [];
  const waits: number[] = [];
  server.use(
    http.get(URL_PATTERN, ({ request }) => {
      requests.push(request);
      const reply = replies[requests.length - 1];
      if (reply) return reply(request) as HttpResponse<null>;
      controller.abort();
      return HttpResponse.error();
    }),
  );
  await runStream({
    serviceId: 'a',
    signal: controller.signal,
    onEvent: (event) => seen.push(event),
    onState: (state) => states.push(state),
    sleep: (ms) => {
      waits.push(ms);
      return Promise.resolve();
    },
  });
  return { requests, seen, states, waits };
}

it('connects again after a drop and continues after the last event', async () => {
  const { requests, seen, states } = await connect([
    events('id: 5-0\nevent: metrics\ndata: {}\n\n'),
    events('id: 6-0\nevent: metrics\ndata: {}\n\n'),
  ]);
  expect(seen.map((event) => event.id)).toEqual(['5-0', '6-0']);
  expect(requests.map((request) => request.headers.get('Last-Event-ID'))).toEqual([
    null,
    '5-0',
    '6-0',
  ]);
  expect(states.slice(0, 4)).toEqual(['connecting', 'live', 'reconnecting', 'live']);
});

it('sends the token in a header and never in the address', async () => {
  const { requests } = await connect([events(': ping\n\n')]);
  expect(requests[0]?.headers.get('Authorization')).toBe('Bearer mock.demo@example.com');
  expect(requests[0]?.url).toBe(`${API_BASE}/services/a/stream`);
});

it('starts from now after a reset', async () => {
  const { requests } = await connect([
    events('id: 5-0\nevent: metrics\ndata: {}\n\nevent: reset\ndata: {}\n\n'),
  ]);
  expect(requests[1]?.headers.get('Last-Event-ID')).toBeNull();
});

it('renews an expired token without a pause', async () => {
  const { waits, requests } = await connect([
    events('event: bye\ndata: {"reason":"token_expired"}\n\n'),
  ]);
  expect(requests).toHaveLength(2);
  expect(waits).toEqual([]);
});

it('waits as long as the server asks', async () => {
  const { waits } = await connect([
    () => new HttpResponse(null, { status: 503, headers: { 'Retry-After': '20' } }),
  ]);
  expect(waits[0]).toBe(20_000);
});

it('gives up when the service is gone', async () => {
  const { states, requests } = await connect([() => new HttpResponse(null, { status: 404 })]);
  expect(states.at(-1)).toBe('unavailable');
  expect(requests).toHaveLength(1);
});

it('waits longer after every failure, up to 30 seconds', () => {
  const highest = vi.fn(() => 1);
  expect([0, 1, 2, 3, 9].map((attempt) => reconnectDelay(attempt, highest))).toEqual([
    1000, 2000, 4000, 8000, 30_000,
  ]);
  expect(reconnectDelay(9, () => 0)).toBe(15_000);
});
