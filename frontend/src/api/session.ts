import { errorFromResponse, networkError } from './problem';
import type { AuthSession, Tenant, User } from './types';

export const API_URL = (import.meta.env.VITE_API_URL ?? 'http://localhost:8083').replace(
  /\/+$/,
  '',
);
export const API_BASE = `${API_URL}/api/v1`;

const REFRESH_KEY = 'api-guardian.refresh-token';
/** Renew a little early, so that a token does not expire on its way to the server. */
const EXPIRY_MARGIN_MS = 15_000;

export type SessionState =
  | { status: 'restoring' }
  | { status: 'signed-out'; expired: boolean }
  | { status: 'signed-in'; user: User; tenant: Tenant };

let state: SessionState = { status: 'restoring' };
let access: { token: string; expiresAt: number } | null = null;
let refreshing: Promise<string> | null = null;
const listeners = new Set<() => void>();

function setState(next: SessionState) {
  state = next;
  for (const listener of listeners) listener();
}

export const session = {
  get: () => state,

  subscribe(listener: () => void) {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  },

  /** The access token stays in memory. Only the refresh token is stored. */
  start(auth: AuthSession) {
    access = { token: auth.access_token, expiresAt: Date.now() + auth.expires_in * 1000 };
    localStorage.setItem(REFRESH_KEY, auth.refresh_token);
    setState({ status: 'signed-in', user: auth.user, tenant: auth.tenant });
  },

  updateTenant(tenant: Tenant) {
    if (state.status === 'signed-in') setState({ ...state, tenant });
  },

  end(expired = false) {
    access = null;
    localStorage.removeItem(REFRESH_KEY);
    setState({ status: 'signed-out', expired });
  },

  /** Show the sign in screen without forgetting the refresh token. */
  pause() {
    setState({ status: 'signed-out', expired: false });
  },

  refreshToken: () => localStorage.getItem(REFRESH_KEY),

  async restore() {
    if (!session.refreshToken()) {
      setState({ status: 'signed-out', expired: false });
      return;
    }
    await refresh();
  },

  /** Forget a token that the server refused, unless it was replaced in the meantime. */
  reject(token: string) {
    if (access?.token === token) access = null;
  },

  async accessToken(): Promise<string> {
    if (access && access.expiresAt - EXPIRY_MARGIN_MS > Date.now()) return access.token;
    return refresh();
  },
};

/** One refresh at a time. Parallel requests wait for the same new token. */
function refresh(): Promise<string> {
  refreshing ??= requestRefresh().finally(() => {
    refreshing = null;
  });
  return refreshing;
}

/** An answer can get lost on the way. The limit leaves time for a sleeping server to start. */
export const ANSWER_LIMIT_MS = 90_000;

async function requestRefresh(): Promise<string> {
  const token = session.refreshToken();
  if (!token) {
    session.end(true);
    throw errorFromResponse(new Response(null, { status: 401 }), null);
  }
  let response: Response;
  try {
    response = await fetch(`${API_BASE}/auth/refresh`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: token }),
      signal: AbortSignal.timeout(ANSWER_LIMIT_MS),
    });
  } catch {
    throw networkError();
  }
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    if (response.status === 401 || response.status === 422) session.end(true);
    throw errorFromResponse(response, body);
  }
  const auth = body as AuthSession;
  // Signed out while the request was running.
  if (!session.refreshToken()) throw errorFromResponse(new Response(null, { status: 401 }), null);
  session.start(auth);
  return auth.access_token;
}
