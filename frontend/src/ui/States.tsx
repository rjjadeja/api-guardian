import { CircleAlert, Inbox, Lock, type LucideIcon } from 'lucide-react';
import type { ReactNode } from 'react';
import { ApiError, messageOf } from '../api/problem';
import { Button } from './Button';

interface StateProps {
  icon?: LucideIcon;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}

export function EmptyState({ icon: Icon = Inbox, title, children, action }: StateProps) {
  return (
    <div className="state">
      <Icon size={24} strokeWidth={1.6} aria-hidden />
      <h2>{title}</h2>
      {children && <p>{children}</p>}
      {action && <div className="state__actions">{action}</div>}
    </div>
  );
}

export function PermissionState({ children }: { children: ReactNode }) {
  return (
    <EmptyState icon={Lock} title="You do not have access to this">
      {children}
    </EmptyState>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  if (error instanceof ApiError && error.status === 403) {
    return <PermissionState>{error.message}</PermissionState>;
  }
  if (error instanceof ApiError && error.status === 404) {
    return (
      <EmptyState title="Not found">
        It may have been deleted, or it belongs to another workspace.
      </EmptyState>
    );
  }
  return (
    <div role="alert">
      <EmptyState
        icon={CircleAlert}
        title="This could not be loaded"
        action={onRetry && <Button onClick={onRetry}>Try again</Button>}
      >
        {messageOf(error)}
      </EmptyState>
    </div>
  );
}

export function Skeleton({ height = 16, width = '100%' }: { height?: number; width?: string }) {
  return <div className="skeleton" style={{ height, width }} />;
}

export function LoadingRows({ rows = 5 }: { rows?: number }) {
  return (
    <div className="panel__body stack" role="status" aria-label="Loading">
      {Array.from({ length: rows }, (_, index) => (
        <Skeleton key={index} height={18} width={`${92 - (index % 3) * 14}%`} />
      ))}
    </div>
  );
}

interface NoticeProps {
  tone?: 'plain' | 'error' | 'good';
  icon: LucideIcon;
  children: ReactNode;
}

export function Notice({ tone = 'plain', icon: Icon, children }: NoticeProps) {
  return (
    <div className={`notice notice--${tone}`} role={tone === 'error' ? 'alert' : undefined}>
      <Icon size={17} aria-hidden />
      <div>{children}</div>
    </div>
  );
}

export function ErrorNotice({ error }: { error: unknown }) {
  return (
    <Notice tone="error" icon={CircleAlert}>
      {messageOf(error)}
    </Notice>
  );
}

interface QueryLike<T> {
  data: T | undefined;
  error: unknown;
  isPending: boolean;
  refetch: () => unknown;
}

/** Loading, error and data of one query. Data that is already there stays while it reloads. */
export function QueryView<T>(props: {
  query: QueryLike<T>;
  loading?: ReactNode;
  children: (data: T) => ReactNode;
}) {
  const { query, loading = <LoadingRows /> } = props;
  if (query.data !== undefined) return props.children(query.data);
  if (query.isPending) return loading;
  return <ErrorState error={query.error} onRetry={() => void query.refetch()} />;
}
