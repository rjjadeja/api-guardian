import { X } from 'lucide-react';
import { useSyncExternalStore } from 'react';
import { Link } from 'react-router';
import { Button } from './Button';
import { SeverityIcon } from './Marks';
import { toastStore } from './toast';

export function Toasts() {
  const toasts = useSyncExternalStore(toastStore.subscribe, toastStore.get);
  return (
    <div className="toasts" role="status" aria-live="polite">
      {toasts.map((toast) => (
        <div key={toast.id} className="toast">
          {toast.severity && <SeverityIcon severity={toast.severity} size={16} />}
          <div>
            <strong>{toast.title}</strong>
            {toast.detail && <p className="muted small">{toast.detail}</p>}
            {toast.href && (
              <Link
                to={toast.href}
                className="small"
                onClick={() => {
                  toastStore.dismiss(toast.id);
                }}
              >
                Show details
              </Link>
            )}
          </div>
          <Button
            variant="quiet"
            small
            aria-label="Dismiss"
            onClick={() => {
              toastStore.dismiss(toast.id);
            }}
          >
            <X size={14} aria-hidden />
          </Button>
        </div>
      ))}
    </div>
  );
}
