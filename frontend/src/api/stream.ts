import { API_BASE, session } from './session';
import { createEventParser, type ServerEvent } from './sse';

export type StreamState = 'connecting' | 'live' | 'reconnecting' | 'unavailable';

interface Options {
  serviceId: string;
  signal: AbortSignal;
  onEvent: (event: ServerEvent) => void;
  onState: (state: StreamState) => void;
  sleep?: (ms: number, signal: AbortSignal) => Promise<void>;
}

const MAX_WAIT_MS = 30_000;
/** The server sends a comment every 15 seconds. Silence for longer means a dead connection. */
const SILENCE_MS = 40_000;

export function reconnectDelay(attempt: number, random = Math.random): number {
  const limit = Math.min(MAX_WAIT_MS, 1000 * 2 ** attempt);
  return limit / 2 + (random() * limit) / 2;
}

/**
 * Keeps one event stream open until the signal aborts. It is read with `fetch`, because
 * `EventSource` cannot send headers and a token must not appear in a URL.
 */
export async function runStream(options: Options): Promise<void> {
  const { signal, onState } = options;
  const sleep = options.sleep ?? wait;
  let lastEventId: string | null = null;
  let attempt = 0;
  onState('connecting');

  while (!signal.aborted) {
    const result = await connect(options, lastEventId, (id) => {
      lastEventId = id;
    });
    if (signal.aborted) return;
    if (result.outcome === 'gone') {
      onState('unavailable');
      return;
    }
    if (result.received) attempt = 0;
    if (result.outcome === 'renew' && attempt === 0) {
      // The token has expired. The next connection fetches a new one.
      attempt = 1;
      continue;
    }
    onState('reconnecting');
    await sleep(Math.max(reconnectDelay(attempt), result.retryAfterMs), signal);
    attempt += 1;
  }
}

interface ConnectionResult {
  outcome: 'dropped' | 'renew' | 'gone';
  received: boolean;
  retryAfterMs: number;
}

async function connect(
  { serviceId, signal, onEvent, onState }: Options,
  lastEventId: string | null,
  remember: (id: string | null) => void,
): Promise<ConnectionResult> {
  const result: ConnectionResult = { outcome: 'dropped', received: false, retryAfterMs: 0 };
  const connection = new AbortController();
  const stop = () => {
    connection.abort();
  };
  signal.addEventListener('abort', stop);
  let silence: ReturnType<typeof setTimeout> | undefined;
  const heard = () => {
    clearTimeout(silence);
    silence = setTimeout(stop, SILENCE_MS);
  };

  try {
    const token = await session.accessToken();
    heard();
    const response = await fetch(`${API_BASE}/services/${serviceId}/stream`, {
      headers: {
        Accept: 'text/event-stream',
        Authorization: `Bearer ${token}`,
        ...(lastEventId ? { 'Last-Event-ID': lastEventId } : {}),
      },
      cache: 'no-store',
      signal: connection.signal,
    });
    if (response.status === 401) session.reject(token);
    if (response.status === 403 || response.status === 404) return { ...result, outcome: 'gone' };
    if (!response.ok || !response.body) {
      const seconds = Number(response.headers.get('Retry-After'));
      return { ...result, retryAfterMs: seconds > 0 ? seconds * 1000 : 0 };
    }

    onState('live');
    const parse = createEventParser((event) => {
      if (event.id) remember(event.id);
      if (event.event === 'reset') remember(null);
      if (event.event === 'bye') {
        if (event.data.includes('token_expired')) {
          session.reject(token);
          result.outcome = 'renew';
        }
        return;
      }
      onEvent(event);
    });
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      heard();
      result.received = true;
      parse(decoder.decode(value, { stream: true }));
    }
  } catch {
    // Every failure is handled in the same way: wait and connect again.
  } finally {
    clearTimeout(silence);
    signal.removeEventListener('abort', stop);
  }
  return result;
}

function wait(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const done = () => {
      clearTimeout(timer);
      signal.removeEventListener('abort', done);
      resolve();
    };
    const timer = setTimeout(done, ms);
    signal.addEventListener('abort', done);
  });
}
