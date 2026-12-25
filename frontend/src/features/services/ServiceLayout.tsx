import { Radio, WifiOff } from 'lucide-react';
import { Link, NavLink, Outlet, useOutletContext, useParams } from 'react-router';
import { useStreamState } from '../../api/liveness';
import { useService } from '../../api/queries';
import type { Service } from '../../api/types';
import { useServiceStream } from '../../api/useServiceStream';
import { environmentLabel } from '../../lib/labels';
import { QueryView, Skeleton } from '../../ui/States';
import { HealthTag } from './HealthScore';

const TABS = [
  { to: '', label: 'Health' },
  { to: '/endpoints', label: 'Endpoints' },
  { to: '/recommendations', label: 'Rate limits' },
  { to: '/setup', label: 'Setup' },
  { to: '/settings', label: 'Detectors' },
];

/** Header, tabs and live updates shared by all screens of one service. */
export function ServiceLayout() {
  const { serviceId = '' } = useParams();
  const service = useService(serviceId);
  useServiceStream(service.data ? serviceId : undefined);

  return (
    <div className="page">
      <QueryView
        query={service}
        loading={
          <div className="stack" role="status" aria-label="Loading">
            <Skeleton height={28} width="260px" />
            <Skeleton height={36} />
            <Skeleton height={260} />
          </div>
        }
      >
        {(data) => (
          <>
            <div className="service-head">
              <nav aria-label="Breadcrumb" className="small">
                <Link to="/services">Services</Link>
              </nav>
              <div className="row spread">
                <div className="row">
                  <h1>{data.name}</h1>
                  <span className="tag">{environmentLabel[data.environment]}</span>
                  <HealthTag summary={data.health} />
                </div>
                <LiveIndicator serviceId={data.id} />
              </div>
              <nav className="tabs" aria-label="Service">
                {TABS.map((tab) => (
                  <NavLink key={tab.to} to={`/services/${data.id}${tab.to}`} end>
                    {tab.label}
                  </NavLink>
                ))}
              </nav>
            </div>
            <Outlet context={data} />
          </>
        )}
      </QueryView>
    </div>
  );
}

export const useCurrentService = () => useOutletContext<Service>();

export function LiveIndicator({ serviceId }: { serviceId?: string }) {
  const state = useStreamState(serviceId);
  if (!state) return null;
  const text = {
    connecting: 'Connecting',
    live: 'Live',
    reconnecting: 'Reconnecting, data may be a few seconds old',
    unavailable: 'Live updates are not available',
  }[state];
  const Icon = state === 'live' || state === 'connecting' ? Radio : WifiOff;
  return (
    <span className={`live live--${state}`} role="status">
      <Icon size={14} aria-hidden />
      {text}
    </span>
  );
}
