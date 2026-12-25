import createClient from 'openapi-fetch';
import { ApiError, errorFromResponse, networkError } from './problem';
import type { paths } from './schema';
import { ANSWER_LIMIT_MS, API_BASE, session } from './session';

const PUBLIC = /\/auth\/(login|signup|refresh|logout)$/;

function send(request: Request): Promise<Response> {
  const limit = AbortSignal.timeout(ANSWER_LIMIT_MS);
  return fetch(request, { signal: AbortSignal.any([request.signal, limit]) });
}

/** Adds the access token and repeats the call once with a new token after a 401. */
export async function authorizedFetch(request: Request): Promise<Response> {
  if (PUBLIC.test(new URL(request.url).pathname)) return send(request);
  const retry = request.clone();
  const token = await session.accessToken();
  request.headers.set('Authorization', `Bearer ${token}`);
  const response = await send(request);
  if (response.status !== 401) return response;
  session.reject(token);
  retry.headers.set('Authorization', `Bearer ${await session.accessToken()}`);
  return send(retry);
}

export const api = createClient<paths>({ baseUrl: API_BASE, fetch: authorizedFetch });

type Result<T> = { data?: T; error?: unknown; response: Response };

/** Gives the data of a call or throws an `ApiError`. */
export async function unwrap<T>(call: Promise<Result<T>>): Promise<T> {
  let result: Result<T>;
  try {
    result = await call;
  } catch (error) {
    if (error instanceof ApiError || (error instanceof Error && error.name === 'AbortError')) {
      throw error;
    }
    throw networkError();
  }
  if (!result.response.ok) throw errorFromResponse(result.response, result.error);
  return result.data as T;
}
