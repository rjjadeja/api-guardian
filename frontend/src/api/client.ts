import createClient from 'openapi-fetch';
import { ApiError, errorFromResponse, networkError } from './problem';
import type { paths } from './schema';
import { API_BASE, session } from './session';

const PUBLIC = /\/auth\/(login|signup|refresh|logout)$/;

/** Adds the access token and repeats the call once with a new token after a 401. */
export async function authorizedFetch(request: Request): Promise<Response> {
  if (PUBLIC.test(new URL(request.url).pathname)) return fetch(request);
  const retry = request.clone();
  const token = await session.accessToken();
  request.headers.set('Authorization', `Bearer ${token}`);
  const response = await fetch(request);
  if (response.status !== 401) return response;
  session.reject(token);
  retry.headers.set('Authorization', `Bearer ${await session.accessToken()}`);
  return fetch(retry);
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
