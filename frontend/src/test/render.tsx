import { QueryClientProvider } from '@tanstack/react-query';
import { render } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { AppRoutes, createQueryClient } from '../App';
import { session } from '../api/session';
import type { Role } from '../api/types';
import { createHandlers } from '../mocks/handlers';
import { server } from '../mocks/server';
import { createWorld, type World } from '../mocks/world';

const EMAIL: Record<Role, string> = {
  ADMIN: 'admin@example.com',
  ANALYST: 'demo@example.com',
  VIEWER: 'viewer@example.com',
};

export function signIn(world: World, role: Role) {
  const user = world.users.find((item) => item.email === EMAIL[role]);
  if (!user) throw new Error(`The mock data has no ${role}`);
  session.start({
    access_token: `mock.${user.email}`,
    token_type: 'Bearer',
    expires_in: 900,
    refresh_token: `mock-refresh-token.${user.email}`,
    user,
    tenant: world.tenant,
  });
}

/** Renders the real routes at a path, as a signed in user of a fresh mock workspace. */
export function renderApp(path: string, role: Role = 'ANALYST', world = createWorld()) {
  server.use(...createHandlers(world));
  signIn(world, role);
  const client = createQueryClient();
  const view = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...view, client, world };
}
