import type { Severity } from '../api/types';

export interface Toast {
  id: number;
  title: string;
  detail?: string;
  severity?: Severity;
  href?: string;
}

let toasts: Toast[] = [];
let nextId = 1;
const listeners = new Set<() => void>();
const LIFETIME_MS = 8000;
const MAXIMUM = 3;

function publish(next: Toast[]) {
  toasts = next;
  for (const listener of listeners) listener();
}

export const toastStore = {
  get: () => toasts,
  subscribe(listener: () => void) {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  },
  dismiss(id: number) {
    publish(toasts.filter((toast) => toast.id !== id));
  },
};

export function showToast(toast: Omit<Toast, 'id'>) {
  const id = nextId++;
  publish([...toasts, { ...toast, id }].slice(-MAXIMUM));
  setTimeout(() => {
    toastStore.dismiss(id);
  }, LIFETIME_MS);
}
