import { useSyncExternalStore } from 'react';
import type { StreamState } from './stream';

/** Connection state of the open streams, by service. */
let states: Record<string, StreamState> = {};
const listeners = new Set<() => void>();

export function setStreamState(serviceId: string, state: StreamState | null) {
  const next = new Map(Object.entries(states));
  if (state) next.set(serviceId, state);
  else next.delete(serviceId);
  states = Object.fromEntries(next);
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function useStreamState(serviceId?: string): StreamState | undefined {
  return useSyncExternalStore(subscribe, () => (serviceId ? states[serviceId] : undefined));
}

export const useStreamLive = (serviceId?: string) => useStreamState(serviceId) === 'live';
