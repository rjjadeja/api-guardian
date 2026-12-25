import { setupWorker } from 'msw/browser';
import { createHandlers } from './handlers';

export function startMocks() {
  return setupWorker(...createHandlers()).start({ onUnhandledFrame: 'bypass', quiet: true });
}
