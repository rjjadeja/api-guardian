import type { Problem } from './types';

/** Any failed call. `status` is 0 when no answer arrived. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly fields: Record<string, string>;
  readonly retryAfter: number | null;

  constructor(problem: Partial<Problem> & { status: number }, retryAfter: number | null = null) {
    super(problem.detail ?? problem.title ?? 'Something went wrong. Try again in a moment.');
    this.name = 'ApiError';
    this.status = problem.status;
    this.code = problem.code ?? 'unknown';
    this.fields = Object.fromEntries((problem.errors ?? []).map((e) => [e.field, e.message]));
    this.retryAfter = retryAfter;
  }
}

export function networkError(): ApiError {
  return new ApiError({
    status: 0,
    detail: 'The server did not answer. Check your connection and try again.',
  });
}

function isProblem(value: unknown): value is Partial<Problem> {
  return typeof value === 'object' && value !== null && 'code' in value;
}

export function errorFromResponse(response: Response, body: unknown): ApiError {
  const seconds = Number(response.headers.get('Retry-After'));
  const retryAfter = seconds > 0 ? seconds : null;
  const problem = isProblem(body) ? body : {};
  const wait = response.status === 429 && retryAfter ? ` Try again in ${retryAfter} seconds.` : '';
  const error = new ApiError({ ...problem, status: response.status }, retryAfter);
  if (wait) error.message += wait;
  return error;
}

export function messageOf(error: unknown): string {
  return error instanceof ApiError ? error.message : 'Something went wrong. Try again in a moment.';
}
