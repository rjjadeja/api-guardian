import { delay, http, HttpResponse } from 'msw';
import { expect, it, vi } from 'vitest';
import { server } from '../mocks/server';
import { createWorld } from '../mocks/world';
import { signIn } from '../test/render';
import { api, unwrap } from './client';
import { API_BASE, session } from './session';

const REFRESH = `${API_BASE}/auth/refresh`;
const SERVICES = `${API_BASE}/services`;
const world = createWorld();
const page = { page: 1, page_size: 20, total: 0, items: [] };
const auth = (token: string) => ({
  access_token: token,
  token_type: 'Bearer',
  expires_in: 900,
  refresh_token: `${token}-refresh`,
  user: world.users[0],
  tenant: world.tenant,
});
const load = () => unwrap(api.GET('/services', {}));

it('renews a refused token once for parallel requests and repeats them', async () => {
  signIn(world, 'ANALYST');
  let renewals = 0;
  server.use(
    http.post(REFRESH, async () => {
      renewals += 1;
      await delay(20);
      return HttpResponse.json(auth('fresh'));
    }),
    http.get(SERVICES, ({ request }) =>
      request.headers.get('Authorization') === 'Bearer fresh'
        ? HttpResponse.json(page)
        : new HttpResponse(null, { status: 401 }),
    ),
  );
  await Promise.all([load(), load(), load()]);
  expect(renewals).toBe(1);
  expect(session.refreshToken()).toBe('fresh-refresh');
});

it('signs out when the refresh token is refused', async () => {
  signIn(world, 'ANALYST');
  const refuse = () => new HttpResponse(null, { status: 401 });
  server.use(http.post(REFRESH, refuse), http.get(SERVICES, refuse));
  await expect(load()).rejects.toMatchObject({ status: 401 });
  expect(session.get()).toEqual({ status: 'signed-out', expired: true });
  expect(session.refreshToken()).toBeNull();
});

it('keeps the refresh token when the server cannot be reached', async () => {
  signIn(world, 'ANALYST');
  const token = session.refreshToken();
  server.use(http.post(REFRESH, () => HttpResponse.error()));
  await expect(session.restore()).rejects.toMatchObject({ status: 0 });
  expect(session.refreshToken()).toBe(token);
});

it('never stores the access token', () => {
  signIn(world, 'ANALYST');
  expect(JSON.stringify({ ...localStorage })).not.toContain('"mock.demo');
});

it('reports an error when an answer got lost', async () => {
  signIn(world, 'ANALYST');
  const timeout = AbortSignal.timeout.bind(AbortSignal);
  vi.spyOn(AbortSignal, 'timeout').mockImplementation(() => timeout(100));
  server.use(http.get(SERVICES, () => delay('infinite')));
  await expect(load()).rejects.toMatchObject({ status: 0 });
});
